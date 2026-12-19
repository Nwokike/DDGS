"""Media downloader - streams video/image bytes with ``primp`` (no new deps).

Uses ``primp``'s async client with browser impersonation so it can fetch from
sites that otherwise block automated requests (the same approach used to pull
from animepahe-style hosts). Falls back gracefully when a URL is not actually a
media file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import urllib.parse

import mp4mux
import primp

from services.net_clients import primp_kwargs

logger = logging.getLogger(__name__)

DEFAULT_IMPERSONATE = "chrome_153"
_CHUNK = 1 << 16  # 64 KiB


class NotMediaError(Exception):
    """Raised when a download attempt returned a non-media (e.g. HTML) response."""


class DownloadCancelled(Exception):
    """Raised when the user cancels an in-progress download."""


def sanitize_filename(name: str, ext: str) -> str:
    """Build a safe file name from a title + extension.

    Stdlib only (Android parity): strip characters illegal on
    Windows/Android filesystems, keep unicode intact.
    """
    if not name:
        name = "download"
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip().strip(".")
    if not name:
        name = "download"
    # Drop an existing trailing extension (e.g. "My Clip.mp4") so we don't
    # end up with "My Clip.mp4.mp4".
    if "." in name:
        head, _, tail = name.rpartition(".")
        if 1 <= len(tail) <= 5 and tail.isalnum():
            name = head
    if not ext.startswith("."):
        ext = "." + ext
    return f"{name}{ext}"


def ext_from_url(url: str, default: str = "bin") -> str:
    """Extract a file extension from a URL path, or return ``default``."""
    try:
        path = urllib.parse.urlparse(url).path
    except (ValueError, TypeError, OSError, RuntimeError, ConnectionError, ImportError):
        path = ""
    last = path.rsplit("/", 1)[-1]
    if "." in last:
        ext = last.rsplit(".", 1)[-1].lower()
        if 1 <= len(ext) <= 5 and ext.isalnum():
            return ext
    return default


_EXT_BY_CTYPE = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/svg+xml": "svg",
    "image/bmp": "bmp",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "application/pdf": "pdf",
}


def ext_from_content_type(content_type: str | None) -> str | None:
    """Extension implied by a response Content-Type, or ``None`` when unknown.

    The URL path lies: image hosts routinely serve WebP bytes from a ``.jpg``
    URL, so the saved file must be named for what it IS, not what the URL says.
    """
    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    return _EXT_BY_CTYPE.get(mime)


def _unique_dest(path: str) -> str:
    """Pick ``path`` or the first free ``name (n).ext`` beside it."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 1
    while True:
        candidate = f"{root} ({n}){ext}"
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _move_no_clobber(src: str, dst: str) -> str:
    """Move ``src`` to a free name derived from ``dst`` without overwriting.

    Uses an exclusive hard link so a concurrent download cannot be clobbered
    between the uniqueness check and the move; falls back to ``os.replace``
    when hard links are unavailable. Returns the final path (``src`` if the
    move failed, with a warning).
    """
    while True:
        dst = _unique_dest(dst)
        try:
            os.link(src, dst)
        except FileExistsError:
            continue
        except OSError:
            try:
                os.replace(src, dst)
                return dst
            except OSError as exc:
                logger.warning("Could not rename %s to %s: %s", src, dst, exc)
                return src
        else:
            try:
                os.unlink(src)
            except OSError:
                pass
            return dst


_YT_RANGE_CHUNK = 8 << 20  # 8 MiB bounded ranges for googlevideo streams


def _is_googlevideo_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except (ValueError, TypeError):
        return False
    return host == "googlevideo.com" or host.endswith(".googlevideo.com")


def _googlevideo_size(url: str) -> int | None:
    try:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        return _safe_int((query.get("clen") or [None])[0])
    except (ValueError, TypeError):
        return None


def _parse_content_range(value: str | None) -> tuple[int, int, int | None] | None:
    """Parse ``bytes start-end/total`` into ints, or return None."""
    if not value:
        return None
    text = value.strip()
    if not text.lower().startswith("bytes "):
        return None
    span, _, total_part = text[6:].partition("/")
    if "-" not in span:
        return None
    start_text, end_text = span.split("-", 1)
    start = _safe_int(start_text.strip())
    end = _safe_int(end_text.strip())
    if start is None or end is None:
        return None
    total = _safe_int(total_part.strip()) if total_part else None
    return start, end, total


async def _close_response(response) -> None:
    try:
        await response.aclose()
    except Exception:
        pass


async def _download_ranged_stream(
    client: primp.AsyncClient,
    url: str,
    dest: str,
    *,
    headers: dict,
    expect_media: bool,
    chunk_size: int,
    cancel_event: asyncio.Event | None,
    on_progress,
) -> tuple[int, str]:
    """Download a googlevideo stream with bounded Range chunks.

    YouTube's rqh=1 CDN URLs reject plain GETs and unbounded ranges with
    HTTP 403. The CDN accepts bounded byte ranges, so fetch the stream in
    fixed 8 MiB windows (clamped to the known clen or Content-Range total),
    retrying a rejected or short chunk before giving up.
    """
    total = _googlevideo_size(url)
    written = 0
    sniffed = None
    real_dest = dest
    ctype_checked = False
    completed = False

    try:
        f = await asyncio.to_thread(open, dest, "wb")
        try:
            while total is None or written < total:
                start = written
                if total is not None:
                    end = min(start + _YT_RANGE_CHUNK - 1, total - 1)
                else:
                    end = start + _YT_RANGE_CHUNK - 1
                range_header = f"bytes={start}-{end}"
                chunk_ok = False
                finished = False

                # A freshly issued googlevideo URL can briefly 403 while
                # the CDN propagates it; retry a couple of times, then
                # download_video_stream refreshes the signed URLs.
                for attempt in range(3):
                    req_headers = dict(headers)
                    req_headers["Range"] = range_header
                    response = None
                    try:
                        response = await client.get(
                            url,
                            headers=req_headers,
                            stream=True,
                            follow_redirects=True,
                        )
                        status = response.status_code
                        if status not in (200, 206):
                            if status in (403, 429) and attempt < 2:
                                await _close_response(response)
                                await asyncio.sleep(0.3 * (attempt + 1))
                                continue
                            if status == 416 and start > 0:
                                # Range past EOF with an unknown total.
                                cr = response.headers.get("content-range") or ""
                                cr_total = _safe_int(cr.rsplit("/", 1)[-1])
                                await _close_response(response)
                                if cr_total is not None and start >= cr_total:
                                    total = cr_total
                                    finished = True
                                    chunk_ok = True
                                    break
                            response.raise_for_status()

                        if not ctype_checked:
                            ctype = (
                                response.headers.get("content-type") or ""
                            ).lower()
                            if expect_media and ctype.startswith("text/html"):
                                await _close_response(response)
                                raise NotMediaError(
                                    "Response is not a media file "
                                    f"(content-type: {ctype or 'unknown'})"
                                )
                            sniffed = ext_from_content_type(ctype)
                            if sniffed:
                                base_dest, current_suffix = os.path.splitext(dest)
                                current_ext = current_suffix.lstrip(".").lower()
                                if sniffed != current_ext:
                                    real_dest = _unique_dest(
                                        f"{base_dest}.{sniffed}"
                                    )
                            ctype_checked = True

                        expected = None
                        if status == 200:
                            if start != 0:
                                raise RuntimeError(
                                    "the media server ignored the range request"
                                )
                            content_length = _safe_int(
                                response.headers.get("content-length")
                            )
                            if content_length:
                                total = content_length
                            expected = total
                        else:
                            parsed_range = _parse_content_range(
                                response.headers.get("content-range")
                            )
                            if parsed_range:
                                cr_start, cr_end, cr_total = parsed_range
                                if cr_start != start:
                                    raise RuntimeError(
                                        "the media server returned a different range"
                                    )
                                if cr_total is not None:
                                    total = cr_total
                                expected = cr_end - start + 1
                            elif total is not None:
                                expected = end - start + 1

                        chunk_written = 0
                        try:
                            async for piece in response.aiter_bytes(chunk_size):
                                if not piece:
                                    continue
                                if (
                                    cancel_event is not None
                                    and cancel_event.is_set()
                                ):
                                    raise DownloadCancelled()
                                await asyncio.to_thread(f.write, piece)
                                written += len(piece)
                                chunk_written += len(piece)
                                if on_progress is not None:
                                    on_progress(written, total)
                        finally:
                            await _close_response(response)

                        if expected is not None and chunk_written < expected:
                            await asyncio.to_thread(f.seek, start)
                            await asyncio.to_thread(f.truncate)
                            written = start
                            if attempt < 2:
                                await asyncio.sleep(0.3 * (attempt + 1))
                                continue
                            raise RuntimeError("the download ended early")
                        if status == 200:
                            finished = True
                        elif expected is None and chunk_written < end - start + 1:
                            total = written
                            finished = True
                        elif total is not None and written >= total:
                            finished = True
                        chunk_ok = True
                        break
                    except DownloadCancelled:
                        raise
                    except primp.StatusError:
                        if response is not None:
                            await _close_response(response)
                        raise
                    except (primp.TimeoutError, primp.PrimpError):
                        if response is not None:
                            await _close_response(response)
                        if written > start:
                            await asyncio.to_thread(f.seek, start)
                            await asyncio.to_thread(f.truncate)
                            written = start
                        if attempt < 2:
                            await asyncio.sleep(0.3 * (attempt + 1))
                            continue
                        raise

                if not chunk_ok:
                    raise RuntimeError("could not download the requested range")
                if finished:
                    break
        finally:
            await asyncio.to_thread(f.close)
        completed = True
    except BaseException:
        if not completed:
            try:
                os.remove(dest)
            except OSError:
                pass
        raise

    if real_dest != dest:
        dest = _move_no_clobber(dest, real_dest)
    logger.info("Downloaded %d bytes to %s", written, dest)
    return written, dest


async def download_media(
    url: str,
    dest: str,
    *,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 60.0,
    referer: str | None = None,
    expect_media: bool = False,
    chunk_size: int = _CHUNK,
    cancel_event: asyncio.Event | None = None,
    on_progress=None,
) -> tuple[int, str]:
    """Stream ``url`` to ``dest`` and return ``(bytes_written, final_path)``.

    Uses ``primp`` (browser impersonation + redirects). If ``expect_media`` is
    True and the response is HTML, raises ``NotMediaError`` so the caller can
    fall back gracefully. ``on_progress(written, total)`` is called as chunks
    are written (``total`` is ``None`` when the size is unknown). If
    ``cancel_event`` is set mid-download, raises ``DownloadCancelled`` after
    removing the partial file.

    The file is renamed to match the real bytes when the Content-Type names a
    known media type that disagrees with the destination extension (image
    hosts routinely serve WebP bytes from a ``.jpg`` URL). A colliding target
    gets a `` (n)`` suffix instead of overwriting an earlier download.
    """
    headers = {}
    if referer:
        headers["Referer"] = referer

    written = 0
    # One fresh-profile retry on an anti-bot block (audit A2): the pinned
    # chrome_153 ages out of credibility while "random" tracks current
    # releases. Only the pre-flight GET can retry - once writing starts,
    # a failure is terminal (the cleanup below owns the partial file).
    profiles = [impersonate]
    if impersonate != "random":
        profiles.append("random")
    for profile in profiles:
        try:
            async with primp.AsyncClient(
                impersonate=profile,
                follow_redirects=True,
                timeout=timeout,
                connect_timeout=10.0,
                **primp_kwargs(),
            ) as client:
                if _is_googlevideo_url(url):
                    return await _download_ranged_stream(
                        client,
                        url,
                        dest,
                        headers=headers,
                        expect_media=expect_media,
                        chunk_size=chunk_size,
                        cancel_event=cancel_event,
                        on_progress=on_progress,
                    )
                r = await client.get(
                    url,
                    headers=headers or None,
                    stream=True,
                    follow_redirects=True,
                )
                r.raise_for_status()

                ctype = (r.headers.get("content-type") or "").lower()
                if expect_media and ctype.startswith("text/html"):
                    raise NotMediaError(
                        f"Response is not a media file (content-type: {ctype or 'unknown'})"
                    )
                sniffed = ext_from_content_type(ctype)
                base_dest, current_suffix = os.path.splitext(dest)
                current_ext = current_suffix.lstrip(".").lower()
                # Rename target decided now, applied after the file is closed.
                real_dest = dest
                if sniffed and sniffed != current_ext:
                    real_dest = _unique_dest(f"{base_dest}.{sniffed}")

                total = _safe_int(r.headers.get("content-length"))
                completed = False
                try:
                    f = await asyncio.to_thread(open, dest, "wb")
                    try:
                        async for chunk in r.aiter_bytes(chunk_size):
                            if not chunk:
                                continue
                            if cancel_event is not None and cancel_event.is_set():
                                raise DownloadCancelled()
                            await asyncio.to_thread(f.write, chunk)
                            written += len(chunk)
                            if on_progress is not None:
                                on_progress(written, total)
                    finally:
                        await asyncio.to_thread(f.close)
                    completed = True
                except BaseException:
                    # Every failure, not just a cancel: a network drop mid-transfer
                    # or a full disk used to leave a truncated file behind while the
                    # UI reported the download failed. Nothing half-written is worth
                    # keeping.
                    if not completed:
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    raise
            # Success: the file is fully written and closed.
            if real_dest != dest:
                dest = _move_no_clobber(dest, real_dest)
            logger.info("Downloaded %d bytes to %s", written, dest)
            return written, dest
        except primp.StatusError as exc:
            # primp errors are NOT builtins (PrimpError, not OSError), so
            # they used to escape every caller's handler: map them to plain
            # RuntimeError with honest text instead of a repr.
            code = getattr(exc, "status_code", 0)
            if code in (403, 429) and profile != profiles[-1]:
                logger.info(
                    "HTTP %d with profile %r; retrying with a fresh profile",
                    code,
                    profile,
                )
                continue
            raise RuntimeError(
                f"the server refused the download (HTTP {code})"
            ) from exc
        except primp.TimeoutError as exc:
            raise RuntimeError("the download timed out") from exc
        except primp.PrimpError as exc:
            raise RuntimeError(f"download failed: {exc}") from exc
    raise RuntimeError("the download was refused")  # profiles exhausted


def _mux_mp4(video_path: str, audio_path: str, dest: str) -> None:
    """Join one video-only and one audio-only fMP4 into ``dest`` with mp4mux."""
    try:
        mp4mux.mux([video_path, audio_path], dest)
    except Exception as exc:
        raise RuntimeError(f"could not merge video and audio: {exc}") from exc


def _stream_progress(on_progress):
    """Combined video + audio progress callbacks backed by one shared dict."""
    if on_progress is None:
        return None, None
    progress = {"video": 0, "audio": 0, "video_total": 0, "audio_total": 0}

    def _emit():
        written = progress["video"] + progress["audio"]
        if progress["video_total"] and progress["audio_total"]:
            total = progress["video_total"] + progress["audio_total"]
        elif progress["video_total"] or progress["audio_total"]:
            total = progress["video_total"] or progress["audio_total"]
        else:
            total = None
        on_progress(written, total)

    def _video_progress(w, total=None):
        progress["video"] = w
        if total:
            progress["video_total"] = total
        _emit()

    def _audio_progress(w, total=None):
        progress["audio"] = w
        if total:
            progress["audio_total"] = total
        _emit()

    return _video_progress, _audio_progress


def _temp_parts(dest: str) -> tuple[str, str]:
    folder = os.path.dirname(os.path.abspath(dest)) or "."
    vfd, video_part = tempfile.mkstemp(prefix=".ddgs-video-", suffix=".mp4", dir=folder)
    os.close(vfd)
    afd, audio_part = tempfile.mkstemp(prefix=".ddgs-audio-", suffix=".m4a", dir=folder)
    os.close(afd)
    return video_part, audio_part


async def download_video_stream(
    video_url: str,
    audio_url: str,
    dest: str,
    *,
    referer: str | None = None,
    expect_media: bool = True,
    cancel_event: asyncio.Event | None = None,
    on_progress=None,
    refresh=None,
) -> tuple[int, str]:
    """Download a video; when audio is a separate stream, fetch both and remux.

    YouTube's VISIONOS / IOS_PRODUCER clients serve video and AAC audio as
    two fragmented MP4 files. Both are streamed to temporary files beside
    ``dest`` and copied into one MP4 by mp4mux without re-encoding.

    ``refresh`` (optional async callable returning fresh ``(video_url,
    audio_url)``) is used when YouTube's CDN refuses a signed URL with 403:
    a fresh resolve usually lands on a working edge.
    """
    async def _refresh_urls(exc: RuntimeError, attempt: int) -> bool:
        nonlocal video_url, audio_url
        if attempt >= 2 or refresh is None or "HTTP 403" not in str(exc):
            return False
        try:
            fresh = await refresh()
        except Exception as refresh_exc:
            logger.warning("Could not refresh the stream URL after 403: %s", refresh_exc)
            return False
        if not fresh:
            return False
        video_url, audio_url = fresh
        logger.info("Stream URL refused (403); retrying with fresh URLs")
        return True

    for attempt in range(3):
        if not audio_url:
            try:
                return await download_media(
                    video_url,
                    dest,
                    referer=referer,
                    expect_media=expect_media,
                    cancel_event=cancel_event,
                    on_progress=on_progress,
                )
            except RuntimeError as exc:
                if await _refresh_urls(exc, attempt):
                    continue
                raise

        video_part, audio_part = await asyncio.to_thread(_temp_parts, dest)
        paths = {video_part, audio_part}
        video_progress, audio_progress = _stream_progress(on_progress)
        try:
            try:
                video_written, video_path = await download_media(
                    video_url,
                    video_part,
                    timeout=300.0,
                    referer=referer,
                    expect_media=expect_media,
                    cancel_event=cancel_event,
                    on_progress=video_progress,
                )
                paths.add(video_path)
                audio_written, audio_path = await download_media(
                    audio_url,
                    audio_part,
                    timeout=300.0,
                    referer=referer,
                    expect_media=expect_media,
                    cancel_event=cancel_event,
                    on_progress=audio_progress,
                )
                paths.add(audio_path)
                dest_existed = await asyncio.to_thread(os.path.exists, dest)
                try:
                    await asyncio.to_thread(_mux_mp4, video_path, audio_path, dest)
                except BaseException:
                    # A failed remux must not leave a partial output behind; an
                    # older file at dest was never touched, so leave it alone.
                    if not dest_existed:
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    raise
                return video_written + audio_written, dest
            except RuntimeError as exc:
                if await _refresh_urls(exc, attempt):
                    continue
                raise
        finally:
            for path in paths:
                try:
                    os.remove(path)
                except OSError:
                    pass
    raise RuntimeError("the download was refused")  # retries exhausted

def _safe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
