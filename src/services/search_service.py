"""DDGS engine wrapper - exposes every capability with full logging."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from core.state import SearchProgress, SearchResult, state
from core.utils import (
    classify_error,
    is_web_url,
    log_ddgs_call,
    log_error,
    log_performance,
    logger,
    sanitize_url,
)
from services.net_clients import primp_kwargs

LOG_TAG = "SearchService"

_DDGS_AVAILABLE = False
try:
    from ddgs import DDGS
    from ddgs.ddgs import DDGS as _DDGSClass
    from ddgs.exceptions import DDGSException, RatelimitException

    _DDGS_AVAILABLE = True
except ImportError as e:
    DDGS = None
    _DDGSClass = None
    DDGSException = Exception  # fallback
    RatelimitException = Exception  # fallback
    logger.error(f"[{LOG_TAG}] DDGS import failed: {e}")
    logger.error(f"[{LOG_TAG}] This is critical - primp may have crashed on import")


def _registry_providers(search_type: str) -> list[str]:
    """Every provider ddgs ships for one category (live registry read)."""
    try:
        from ddgs.engines import ENGINES

        return sorted(ENGINES.get(search_type, {}))
    except Exception:
        return []


def _usable_providers(search_type: str) -> list[str]:
    """Active providers for one category; ddgs's registry owns availability."""
    return _registry_providers(search_type)


def _primp_client_kwargs(timeout: float) -> dict[str, Any]:
    """Shared primp 2.0 settings: current browser profile (proxy/SSL prefs
    come from services.net_clients so every primp path agrees).

    Matches how ddgs itself configures primp (see ddgs/http_client.py) so the
    app's direct fallback requests get the same anti-bot treatment.
    """
    kwargs: dict[str, Any] = {
        "impersonate": "chrome_153",
        "impersonate_os": "random",
        "timeout": timeout,
    }
    kwargs.update(primp_kwargs())
    return kwargs


_MULTIPLIERS = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def _parse_view_count(text: str) -> int | None:
    """Parse YouTube's compact view labels.

    Labels are "1,234 views", "1.2M views", "12K views". Joining the digits
    of the first token, as this did, turned "1.2M views" into 12 and
    "12K views" into 12 - off by orders of magnitude, and the card showed
    the fabricated count to the user.
    """
    parts = str(text).replace(",", "").split()
    if not parts:
        return None
    head = parts[0].lower()
    multiplier = 1
    if head and head[-1] in _MULTIPLIERS:
        multiplier = _MULTIPLIERS[head[-1]]
        head = head[:-1]
    if not head:
        return None
    try:
        return round(float(head) * multiplier)
    except ValueError:
        return None


async def _youtube_video_fallback(
    query: str,
) -> tuple[list[SearchResult], str | None]:
    """Fetch video search results from YouTube InnerTube API when DDGS.videos is rate-limited."""
    try:
        import primp

        body = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": "2.20240101.00.00",
                    "hl": "en",
                    "gl": "US",
                }
            },
            "query": query,
        }
        async with primp.AsyncClient(**_primp_client_kwargs(10)) as client:
            resp = await client.post(
                "https://www.youtube.com/youtubei/v1/search", json=body
            )
        if resp.status_code != 200:
            return [], f"HTTP {resp.status_code}"
        data = resp.json()
        contents = (
            data.get("contents", {})
            .get("twoColumnSearchResultsRenderer", {})
            .get("primaryContents", {})
            .get("sectionListRenderer", {})
            .get("contents", [])
        )
        items = (
            contents[0].get("itemSectionRenderer", {}).get("contents", [])
            if contents
            else []
        )
        parsed = []
        for item in items:
            if "videoRenderer" in item:
                vr = item["videoRenderer"]
                title = vr.get("title", {}).get("runs", [{}])[0].get("text", "")
                video_id = vr.get("videoId", "")
                url = f"https://www.youtube.com/watch?v={video_id}"
                duration = vr.get("lengthText", {}).get("simpleText", "")
                views_str = vr.get("viewCountText", {}).get("simpleText", "") or ""
                views = _parse_view_count(views_str)
                publisher = vr.get("ownerText", {}).get("runs", [{}])[0].get("text", "")
                thumbnail = (
                    vr.get("thumbnail", {}).get("thumbnails", [{}])[-1].get("url", "")
                )
                if title and video_id:
                    parsed.append(
                        SearchResult(
                            title=title,
                            url=url,
                            snippet=f"{publisher} • {duration}" if publisher else title,
                            search_type="videos",
                            thumbnail=thumbnail,
                            duration=duration,
                            publisher=publisher,
                            views=views,
                        )
                    )
        return parsed, None
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        OSError,
        RuntimeError,
        ConnectionError,
        ImportError,
        TimeoutError,
    ) as ex:
        logger.warning(f"[{LOG_TAG}] YouTube video fallback error: {ex}")
        return [], str(ex)


class SearchService:
    """Wraps DDGS - every method, every parameter, all logged."""

    def __init__(self):
        self._ddgs: DDGS | None = None
        self._is_cancelled = False
        # Bumped by cancel() so an in-flight search can tell it was
        # superseded even though the flag was reset by the next start.
        self._generation = 0
        logger.info(
            f"[{LOG_TAG}] SearchService created. DDGS available: {_DDGS_AVAILABLE}"
        )

    @property
    def is_available(self) -> bool:
        return _DDGS_AVAILABLE

    def _ddgs_config(self) -> tuple:
        return (state.proxy, state.verify_ssl, state.threads)

    def _build_client(self) -> DDGS:
        """Create DDGS client with current proxy/timeout/verify settings.

        Rebuilt when the settings that built it change. The client used to
        be cached forever, so adding a proxy or toggling SSL verification
        after the first search silently had no effect and the user's new
        configuration was never used.
        """
        if self._ddgs is not None and self._ddgs_config() == getattr(
            self, "_ddgs_config_at_build", None
        ):
            return self._ddgs
        logger.debug(f"[{LOG_TAG}] Building DDGS client...")
        start = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {}
            if state.proxy:
                kwargs["proxy"] = state.proxy
            if state.verify_ssl is False:
                kwargs["verify"] = False
            kwargs["timeout"] = 15

            self._ddgs = DDGS(**kwargs)
            self._ddgs_config_at_build = self._ddgs_config()
            if state.threads > 0 and _DDGSClass is not None:
                # ddgs 9.16 root-imports a lazy proxy whose __setattr__ lands
                # on the proxy, not the class the search code reads.
                _DDGSClass.threads = state.threads

            elapsed = time.perf_counter() - start
            logger.info(
                f"[{LOG_TAG}] DDGS client built in {elapsed:.3f}s with proxy={bool(state.proxy)} verify={state.verify_ssl}"
            )
            return self._ddgs
        except Exception as e:
            elapsed = time.perf_counter() - start
            log_error(f"[{LOG_TAG}] DDGS() constructor failed in {elapsed:.3f}s", e)
            raise

    def cancel(self):
        # Bump the generation as well as setting the flag: the flag is reset
        # by the next search(), so starting search B used to clear A's
        # cancel and A kept running, then wrote its results over B's.
        self._is_cancelled = True
        self._generation += 1
        logger.info(f"[{LOG_TAG}] Cancelled")

    async def search(
        self, search_type: str, query: str, on_progress=None, *, ui: bool = True
    ) -> SearchProgress:
        """One generic search method - maps to the correct DDGS method with all params.

        ui=False (chat agent): skip global state mutations so an agent tool
        call never clobbers the results screen the user is looking at.
        """
        self._is_cancelled = False
        generation = self._generation
        progress = SearchProgress(
            query=query, search_type=search_type, total_results=0, is_running=True
        )
        if ui:
            state.search_progress = progress
        start_time = time.perf_counter()

        try:
            if not _DDGS_AVAILABLE:
                raise RuntimeError("DDGS library unavailable")

            ddgs = await asyncio.to_thread(self._build_client)

            method_map = {
                "text": ddgs.text,
                "images": ddgs.images,
                "videos": ddgs.videos,
                "news": ddgs.news,
                "books": ddgs.books,
            }
            method = method_map.get(search_type)
            if not method:
                raise ValueError(f"Unknown search type: {search_type}")

            params: dict[str, Any] = {"query": query}

            # --- EVERY DDGS SEARCH PARAMETER ---
            params["region"] = state.region or "us-en"

            safemap = {"off": "off", "moderate": "moderate", "on": "on"}
            params["safesearch"] = safemap.get(state.safe_search, "moderate")

            if state.timelimit:
                params["timelimit"] = state.timelimit

            providers = _usable_providers(search_type)
            explicit_backend = False
            if state.backend and state.backend != "auto":
                # Only send engines this category actually ships: ddgs
                # substitutes an invalid backend silently, so the user's
                # chosen source would be a lie. Registry churn between
                # releases is caught here, at the send site. A
                # comma-delimited value fans the search out over several
                # sources (plan D1) - each name is still validated.
                try:
                    from ddgs.engines import ENGINES

                    available = ENGINES.get(search_type, {})
                    verified = True
                except Exception:
                    available = {}
                    verified = False
                wanted = [b.strip() for b in state.backend.split(",") if b.strip()]
                valid = [
                    b for b in wanted if not verified or b in available
                ]
                if valid:
                    params["backend"] = ",".join(valid)
                    explicit_backend = True
                else:
                    logger.info(
                        f"[{LOG_TAG}] Stored backend {state.backend!r} is "
                        f"unavailable for {search_type}; switching to auto"
                    )
                    if providers:
                        params["backend"] = ",".join(providers)
            else:
                if providers:
                    params["backend"] = ",".join(providers)

            if state.page and state.page > 1:
                params["page"] = state.page

            # ddgs 9.16 per-category filters ("" = param omitted). Images
            # have none: ddgs's Bing engine ignores every image filter.
            if search_type == "videos":
                for field_name, param_name in (
                    ("search_resolution", "resolution"),
                    ("search_duration", "duration"),
                    ("search_license", "license_videos"),
                ):
                    if value := getattr(state, field_name):
                        params[param_name] = value

            params["max_results"] = state.max_results or 20

            logger.info(f"[{LOG_TAG}] DDGS.{search_type}({params})")
            log_ddgs_call(search_type, query, params)

            call_start = time.perf_counter()
            raw = []
            primary_err: Exception | None = None
            if not providers and not explicit_backend:
                # No active ddgs engine for this category (books in 9.16.3):
                # go straight to the app's own backend instead of calling a
                # category the library no longer has (upstream KeyError).
                logger.info(
                    f"[{LOG_TAG}] No active ddgs providers for {search_type}; "
                    "using the built-in fallback"
                )
            else:
                try:
                    raw = await asyncio.to_thread(lambda: list(method(**params)))
                    call_elapsed = time.perf_counter() - call_start
                    logger.info(
                        f"[{LOG_TAG}] DDGS.{search_type} → {len(raw)} results in {call_elapsed:.3f}s"
                    )
                    log_ddgs_call(search_type, query, params, result_count=len(raw))
                except Exception as e:
                    call_elapsed = time.perf_counter() - call_start
                    log_ddgs_call(search_type, query, params, error=e)
                    if search_type not in ("videos", "books"):
                        err_str = str(e).lower()
                        if "no results found" in err_str or "connecterror" in err_str:
                            raw = []
                        else:
                            raise
                    else:
                        # videos/books fall through to their engine fallback below;
                        # remember the primary error so we can surface a real
                        # offline/server error if the fallback also fails.
                        primary_err = e

            parsed = []
            if raw:
                for i, r in enumerate(raw):
                    item = self._parse_one(r, search_type, i)
                    progress.loaded_results = i + 1
                    if item.url:
                        parsed.append(item)
                    if on_progress and (i % 5 == 0 or i == len(raw) - 1):
                        progress.results = parsed
                        try:
                            on_progress(progress)
                        except (
                            ValueError,
                            TypeError,
                            AttributeError,
                            RuntimeError,
                        ) as ex:
                            logger.debug(f"Progress callback error: {ex}")
                    if self._is_cancelled:
                        break

            max_results = int(params.get("max_results") or 20)
            if not parsed and search_type == "videos":
                logger.info(
                    f"[{LOG_TAG}] DDGS.videos returned 0 results/rate-limited; attempting YouTube InnerTube fallback"
                )
                yt_results, yt_err = await _youtube_video_fallback(query)
                if yt_results:
                    parsed = yt_results[:max_results]
                    logger.info(
                        f"[{LOG_TAG}] YouTube InnerTube fallback → {len(parsed)} results"
                    )
                else:
                    self._surface_fallback_failure(
                        progress, search_type, primary_err, yt_err
                    )
            elif not parsed and search_type == "books":
                logger.info(
                    f"[{LOG_TAG}] No ddgs books results; attempting OpenLibrary fallback"
                )
                book_results, ol_err = await self._openlibrary_book_fallback(query)
                if book_results:
                    parsed = book_results[:max_results]
                    logger.info(
                        f"[{LOG_TAG}] OpenLibrary fallback → {len(parsed)} results"
                    )
                else:
                    self._surface_fallback_failure(
                        progress, search_type, primary_err, ol_err
                    )

            # Provider retry - runs after EVERY first-pass outcome, because
            # the worst case is the one that matters: when every engine is
            # challenged, ddgs RAISES "No results found" (raw stays empty),
            # the user sees 0 results, and only a second pass can recover.
            # Re-issue the SAME ddgs call once with every usable provider
            # (no search logic of our own - a second chance for the
            # challenged engines), then merge deduped by URL. An explicit
            # source that returned usable results is honored; only zero
            # usable results trigger the switch to the other providers.
            retry_min = getattr(state, "search_retry_min", 4) or 4
            if (
                not self._is_cancelled
                and getattr(state, "search_retry_enabled", True)
                and len(parsed) < retry_min
                and (not explicit_backend or not parsed)
            ):
                retry_providers = _usable_providers(search_type)
                if len(retry_providers) > 1:
                    retry_params = dict(params)
                    retry_params["backend"] = ",".join(retry_providers)
                    logger.info(
                        f"[{LOG_TAG}] {len(parsed)} results; "
                        "retrying once with every provider"
                    )
                    try:
                        raw2 = await asyncio.to_thread(
                            lambda: list(method(**retry_params))
                        )
                    except Exception as e:
                        log_ddgs_call(search_type, query, retry_params, error=e)
                        raw2 = []
                    if raw2:
                        seen_urls = {r.url for r in parsed if r.url}
                        added = 0
                        for i, r in enumerate(raw2):
                            item = self._parse_one(r, search_type, i)
                            if item.url and item.url not in seen_urls:
                                parsed.append(item)
                                seen_urls.add(item.url)
                                added += 1
                        if added:
                            log_ddgs_call(
                                search_type, query, retry_params, result_count=len(raw2)
                            )
                            logger.info(
                                f"[{LOG_TAG}] provider retry added {added} "
                                f"results (total {len(parsed)})"
                            )

            elapsed = time.perf_counter() - start_time
            log_performance(
                f"{search_type}_search", elapsed, query=query, results=len(parsed)
            )

            progress.total_results = len(parsed)
            progress.results = parsed
            progress.is_running = False
            # A canceled search breaks out mid-stream, so whatever `parsed`
            # holds is a truncation. Marking it here is what stops the
            # controller caching a partial list, writing it to history, and
            # showing an interstitial as if the search had completed.
            progress.is_cancelled = self._is_cancelled
            if self._is_cancelled or generation != self._generation:
                # Superseded by a newer search or an explicit cancel: the
                # parse is a truncation of a request nobody is waiting on.
                progress.error = None
                progress.is_cancelled = True
                return progress
            progress.error = None
            if ui:
                state.last_results[search_type] = parsed

        except (
            DDGSException,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OSError,
            RuntimeError,
            ConnectionError,
            ImportError,
            TimeoutError,
        ) as e:
            elapsed = time.perf_counter() - start_time
            log_error(f"[{LOG_TAG}] {search_type} search", e, query=query)
            progress.is_running = False
            progress.error = str(e)
            if "primp" in str(e).lower():
                logger.critical(
                    f"[{LOG_TAG}] PRIMP_CRASH_DETECTED in {search_type}: {e}"
                )

        return progress

    async def extract_url(
        self, url: str, fmt: str = "text_markdown", force: bool = False
    ) -> tuple[dict | None, str | None]:
        """Extract content from a URL in any format. Returns (result_dict, error_string).

        Served from the 24h page cache when possible, so reopening a result
        is instant and works with no connection. `force` skips the cache for
        an explicit user refresh.
        """
        from services.cache_service import cache_service

        safe_url = sanitize_url(url or "")
        if not safe_url or not is_web_url(safe_url):
            logger.warning(f"[{LOG_TAG}] Refusing invalid extract URL: {url!r}")
            return None, "Invalid URL. Paste a full web link."
        url = safe_url

        if not force:
            try:
                cached = await cache_service.get_page(url, fmt)
                if isinstance(cached, dict) and cached:
                    logger.info("%s Page cache hit: %s", LOG_TAG, url[:80])
                    return cached, None
            except Exception as exc:
                logger.warning("page cache read failed: %s", exc)

        logger.info(f"[{LOG_TAG}] Extracting: {url} fmt={fmt}")
        start = time.perf_counter()
        try:
            ddgs = await asyncio.to_thread(self._build_client)
            result = await asyncio.to_thread(lambda: ddgs.extract(url, fmt=fmt))
            elapsed = time.perf_counter() - start
            log_performance("extract", elapsed, url=url, fmt=fmt)
            logger.info(f"[{LOG_TAG}] Extract success: {type(result)}")
            if isinstance(result, dict) and result:
                try:
                    await cache_service.put_page(url, fmt, result)
                except Exception as exc:
                    logger.warning("page cache write failed: %s", exc)
            return result, None
        except (
            DDGSException,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OSError,
            RuntimeError,
            ConnectionError,
            ImportError,
            TimeoutError,
        ) as e:
            elapsed = time.perf_counter() - start
            log_error(f"[{LOG_TAG}] extract({url})", e)
            return None, str(e)

    @staticmethod
    def _result_url(url: str) -> str:
        """Keep only absolute http(s) result URLs.

        ddgs's Brave engine returns relative ``/go/v1/...`` URL-cloak links
        with no host; those cannot be launched or extracted and reach primp
        as relative URLs if kept. Dropping them lets the provider retry fill
        the page from the engines that return real URLs.
        """
        if not url:
            return ""
        safe = sanitize_url(str(url))
        if not safe or not is_web_url(safe):
            logger.warning(
                f"[{LOG_TAG}] Dropping non-absolute result URL: {str(url)[:80]}"
            )
            return ""
        return safe

    def _parse_one(self, raw: dict, search_type: str, index: int) -> SearchResult:
        """Parse a raw result dict into SearchResult."""
        try:
            if search_type == "images":
                return SearchResult(
                    title=raw.get("title", ""),
                    url=self._result_url(raw.get("url", "")),
                    snippet=raw.get("title", ""),
                    search_type=search_type,
                    thumbnail=raw.get("thumbnail", ""),
                    image_url=self._result_url(raw.get("image", "")),
                    width=int(raw["width"]) if raw.get("width") else None,
                    height=int(raw["height"]) if raw.get("height") else None,
                    source=raw.get("source", ""),
                    raw_data=raw,
                )
            elif search_type == "videos":
                stats = raw.get("statistics") or {}
                return SearchResult(
                    title=raw.get("title", ""),
                    url=self._result_url(raw.get("content", "")),
                    snippet=raw.get("description", ""),
                    search_type=search_type,
                    duration=raw.get("duration", ""),
                    embed_url=raw.get("embed_url", ""),
                    publisher=raw.get("publisher", ""),
                    views=int(stats["viewCount"])
                    if stats.get("viewCount") is not None
                    and str(stats["viewCount"]).isdigit()
                    else None,
                    published=raw.get("published", ""),
                    thumbnail=raw.get("images", {}).get("medium", ""),
                    source=raw.get("uploader", ""),
                    raw_data=raw,
                )
            elif search_type == "news":
                return SearchResult(
                    title=raw.get("title", ""),
                    url=self._result_url(raw.get("url", "")),
                    snippet=raw.get("body", ""),
                    search_type=search_type,
                    date=raw.get("date", ""),
                    source=raw.get("source", ""),
                    thumbnail=raw.get("image", ""),
                    raw_data=raw,
                )
            elif search_type == "books":
                return SearchResult(
                    title=raw.get("title", ""),
                    url=self._result_url(raw.get("url", "")),
                    snippet=raw.get("text", ""),
                    search_type=search_type,
                    raw_data=raw,
                )
            else:
                return SearchResult(
                    title=raw.get("title", ""),
                    url=self._result_url(raw.get("href", "")),
                    snippet=raw.get("body", ""),
                    search_type=search_type,
                    raw_data=raw,
                )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
        ) as e:
            logger.warning(f"[{LOG_TAG}] Parse fail [{index}]: {e}")
            return SearchResult(
                title="Parse Error",
                url="",
                snippet=str(e),
                search_type=search_type,
                raw_data={"error": str(e), "raw": raw},
            )

    @staticmethod
    def _surface_fallback_failure(
        progress: SearchProgress,
        search_type: str,
        primary_err: Exception | None,
        fallback_err: str | None,
    ) -> None:
        """Surface a real network/server/rate-limit error when BOTH the primary
        DDGS call and its engine fallback produced nothing.

        When both simply returned zero results (no error), this is a genuine
        "no matches" and ``progress.error`` is left unset.
        """
        err_str = str(primary_err) if primary_err is not None else ""
        if not err_str:
            err_str = fallback_err or ""
        if not err_str:
            return
        category = classify_error(err_str)
        if isinstance(primary_err, RatelimitException):
            category = "rate_limit"
        if category in ("offline", "server", "rate_limit"):
            progress.error = err_str
            if search_type == "videos" and category == "rate_limit":
                progress.is_rate_limited = True

    async def _openlibrary_book_fallback(
        self, query: str
    ) -> tuple[list[SearchResult], str | None]:
        """Fetch book search results from OpenLibrary API when DDGS.books returns 0 results or fails."""
        try:
            import primp

            async with primp.AsyncClient(**_primp_client_kwargs(10)) as client:
                resp = await client.get(
                    "https://openlibrary.org/search.json",
                    # The page is what makes "Load more" advance: without it
                    # every page returned the same first 20 books. A string,
                    # because primp only accepts string param values.
                    params={"q": query, "limit": "20", "page": str(state.page)},
                )
            if resp.status_code != 200:
                return [], f"HTTP {resp.status_code}"
            docs = resp.json().get("docs", [])
            results = []
            for doc in docs:
                title = doc.get("title", "")
                authors = ", ".join(doc.get("author_name", []))
                cover_i = doc.get("cover_i")
                thumb = (
                    f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg"
                    if cover_i
                    else ""
                )
                key = doc.get("key", "")
                url = f"https://openlibrary.org{key}" if key else ""
                first_publish_year = doc.get("first_publish_year", "")
                snippet = (
                    f"{authors} ({first_publish_year})"
                    if authors
                    else f"Published {first_publish_year}"
                    if first_publish_year
                    else title
                )
                if title:
                    results.append(
                        SearchResult(
                            title=title,
                            url=url,
                            snippet=snippet,
                            search_type="books",
                            thumbnail=thumb,
                        )
                    )
            return results, None
        except (
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            IndexError,
            OSError,
            RuntimeError,
            ConnectionError,
            ImportError,
            TimeoutError,
        ) as ex:
            logger.warning(f"[{LOG_TAG}] OpenLibrary book fallback error: {ex}")
            return [], str(ex)
