"""Few-result provider retry + registry-derived picker pins.

Root cause these lock in: providers answer per request - challenged pages
and 429s make a whole pass come back with a single result when only one
engine parsed. ddgs aggregates whatever parsed and has no retry, so the
app re-issues the SAME ddgs call once with every provider (a second
chance for the challenged engines), then merges deduped.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _fresh_state():
    from core.state import state

    state.search_retry_enabled = True
    state.search_retry_min = 4
    state.backend = "auto"
    state.region = "us-en"
    state.safe_search = "moderate"
    state.max_results = 20
    state.page = 1
    state.timelimit = ""
    state.proxy = ""
    state.verify_ssl = True
    state.threads = 0
    for field in (
        "search_resolution",
        "search_duration",
        "search_license",
    ):
        setattr(state, field, "")
    return state


class _FakeDDGS:
    """Scripted raw-result pages; records every backend param it gets."""

    def __init__(self, pages: list[list[dict]]):
        self.pages = pages
        self.calls: list[dict] = []

    def text(self, query, **params):
        self.calls.append(dict(params))
        index = min(len(self.calls), len(self.pages)) - 1
        return self.pages[index]

    # search() builds the whole method map eagerly; unused categories no-op.
    def images(self, query, **params):
        return []

    def videos(self, query, **params):
        return []

    def news(self, query, **params):
        return []

    def books(self, query, **params):
        return []


def _service(fake) -> object:
    from services.search_service import SearchService

    svc = SearchService.__new__(SearchService)
    svc._ddgs = fake
    svc._ddgs_config_at_build = svc._ddgs_config()
    svc._generation = 0
    return svc


def test_few_results_retry_with_every_provider_and_merge_deduped():
    _fresh_state()
    fake = _FakeDDGS(
        [
            [{"title": "One", "href": "https://a.example", "body": "x"}],
            [
                {"title": "One", "href": "https://a.example", "body": "x"},
                {"title": "Two", "href": "https://b.example", "body": "y"},
            ],
        ]
    )
    progress = asyncio.run(_service(fake).search("text", "kiri labs", ui=False))

    assert len(fake.calls) == 2, "a 1-result pass must trigger exactly one retry"
    from ddgs.engines import ENGINES

    expected = ",".join(sorted(ENGINES["text"]))
    assert fake.calls[0]["backend"] == expected, (
        "auto sends every active registry provider"
    )
    assert fake.calls[1]["backend"] == expected, (
        "the retry re-issues the same call with every usable registry provider"
    )
    urls = [r.url for r in progress.results]
    assert urls == ["https://a.example", "https://b.example"], (
        "the retry merges new results and drops the duplicate"
    )


def test_zero_results_raise_still_retries():
    """The case the owner actually hit: every engine challenged -> ddgs
    RAISES 'No results found' -> raw stays empty -> the user sees 0. The
    retry must fire on that path too, not only when a few results return."""
    _fresh_state()

    class _RaisesFirst(_FakeDDGS):
        def text(self, query, **params):
            self.calls.append(dict(params))
            if len(self.calls) == 1:
                raise RuntimeError("No results found.")
            return [
                {"title": "Recovered", "href": "https://c.example", "body": "z"}
            ]

    fake = _RaisesFirst([[]])
    progress = asyncio.run(_service(fake).search("text", "onyeka nwokike", ui=False))

    assert len(fake.calls) == 2, "a raised 0-result pass must still retry once"
    assert [r.url for r in progress.results] == ["https://c.example"], (
        "the retry recovers results the first pass never returned"
    )


def test_relative_result_urls_are_dropped_and_retry_fills_from_real_urls():
    """ddgs 9.16.1's Brave engine returns relative /go/v1 URL-cloak links;
    they cannot be launched or extracted. Dropping them must count as a
    short result set so the provider retry brings in real URLs."""
    _fresh_state()
    fake = _FakeDDGS(
        [
            [{"title": "Cloaked", "href": "/go/v1/AXAt5E9rYY3E", "body": "x"}],
            [
                {"title": "Cloaked", "href": "/go/v1/AXAt5E9rYY3E", "body": "x"},
                {"title": "Real", "href": "https://kiri.ng/", "body": "y"},
            ],
        ]
    )
    progress = asyncio.run(_service(fake).search("text", "kiri labs", ui=False))

    assert len(fake.calls) == 2, "an all-cloaked first pass must trigger the retry"
    assert [r.url for r in progress.results] == ["https://kiri.ng/"], (
        "only the absolute result URL reaches the results screen"
    )


def test_explicit_backend_outranks_the_retry():
    _fresh_state()
    from core.state import state

    state.backend = "duckduckgo"
    fake = _FakeDDGS(
        [[{"title": "One", "href": "https://a.example", "body": "x"}]]
    )
    progress = asyncio.run(_service(fake).search("text", "kiri labs", ui=False))

    assert len(fake.calls) == 1, "the user's explicit source choice is honored"
    assert fake.calls[0]["backend"] == "duckduckgo"
    assert len(progress.results) == 1


def test_explicit_backend_with_zero_results_switches_to_others():
    _fresh_state()
    from core.state import state

    state.backend = "duckduckgo"
    fake = _FakeDDGS(
        [
            [],
            [{"title": "Recovered", "href": "https://b.example", "body": "y"}],
        ]
    )
    progress = asyncio.run(_service(fake).search("text", "kiri labs", ui=False))

    assert len(fake.calls) == 2, "zero usable results must switch backends"
    assert fake.calls[0]["backend"] == "duckduckgo"
    from ddgs.engines import ENGINES

    assert fake.calls[1]["backend"] == ",".join(sorted(ENGINES["text"]))
    assert [r.url for r in progress.results] == ["https://b.example"]


def test_unavailable_category_backend_is_not_sent():
    """A source valid in another category must not be sent to this one."""
    _fresh_state()
    from core.state import state

    state.backend = "bing"  # images/news engine, not a text engine in 9.16.3
    fake = _FakeDDGS(
        [[{"title": "One", "href": "https://a.example", "body": "x"}]]
    )
    asyncio.run(_service(fake).search("text", "kiri labs", ui=False))

    from ddgs.engines import ENGINES

    assert fake.calls[0]["backend"] == ",".join(sorted(ENGINES["text"])), (
        "an invalid category choice falls back to auto, never sent verbatim"
    )


def test_books_without_engine_skips_ddgs_and_uses_openlibrary(monkeypatch):
    _fresh_state()
    from core.state import SearchResult, state

    class _BooksFake(_FakeDDGS):
        def __init__(self):
            super().__init__([])
            self.books_calls = 0

        def books(self, query, **params):
            self.books_calls += 1
            return []

    fake = _BooksFake()
    svc = _service(fake)

    async def _fallback(query):
        return [
            SearchResult(
                title="Book",
                url="https://openlibrary.org/works/OL1W",
                snippet="Author",
                search_type="books",
            )
        ], None

    monkeypatch.setattr(svc, "_openlibrary_book_fallback", _fallback)
    state.max_results = 5
    progress = asyncio.run(svc.search("books", "python", ui=False))

    assert fake.books_calls == 0, "no active books engine: skip ddgs entirely"
    assert progress.error is None
    assert [r.title for r in progress.results] == ["Book"]


def test_video_fallback_is_capped_to_max_results(monkeypatch):
    _fresh_state()
    from core.state import SearchResult, state
    from services import search_service as mod

    fake = _FakeDDGS([[]])

    async def _fallback(query):
        return [
            SearchResult(
                title=f"V{i}",
                url=f"https://youtube.com/watch?v={i}",
                snippet="",
                search_type="videos",
            )
            for i in range(10)
        ], None

    monkeypatch.setattr(mod, "_youtube_video_fallback", _fallback)
    state.max_results = 3
    progress = asyncio.run(_service(fake).search("videos", "python", ui=False))
    assert len(progress.results) == 3, "fallback output respects max_results"


def test_retry_disabled_by_setting():
    _fresh_state()
    from core.state import state

    state.search_retry_enabled = False
    fake = _FakeDDGS(
        [[{"title": "One", "href": "https://a.example", "body": "x"}]]
    )
    asyncio.run(_service(fake).search("text", "kiri labs", ui=False))
    assert len(fake.calls) == 1, "the exposed switch must be able to stop the retry"


def test_backend_picker_is_derived_from_the_ddgs_registry():
    """No hand-mirrored provider list: whatever ddgs ships is what the
    picker offers, so registry churn (google's removal in 9.16.1) can
    never leave a stale option in the UI."""
    from core.constants import backend_options

    from ddgs.engines import ENGINES

    for category in ("text", "images", "news", "videos", "books"):
        keys = [o["key"] for o in backend_options(category)]
        assert keys[0] == "auto", "auto is ddgs's native default, always first"
        assert sorted(keys[1:]) == sorted(ENGINES.get(category, {})), (
            f"{category} picker must mirror the live registry exactly"
        )


def test_reader_header_names_the_page_not_a_hardcoded_label():
    """Owner ruling: the reader header shows the page's own name (seeded
    title, then <title> from the HTML, then the URL) and carries no app
    version chip."""
    reader = (SRC / "screens" / "content_reader_screen.py").read_text(
        encoding="utf-8"
    )
    assert "Content Reader" not in reader
    assert "_build_version_chip" not in reader
    assert "def _page_title(" in reader
    assert "title: str | None = None" in reader

    from screens.content_reader_screen import _page_title

    assert (
        _page_title("<html><head><title>Kiri Labs</title></head></html>", "https://x")
        == "Kiri Labs"
    )
    assert _page_title("# Markdown only", "https://x") == "https://x"
    assert _page_title(None, "https://x") == "https://x"


def test_load_more_flag_renders_a_spinner_and_keeps_results():
    state_src = (SRC / "core" / "state.py").read_text(encoding="utf-8")
    assert "load_more_running" in state_src
    controller_src = (SRC / "app_controller.py").read_text(encoding="utf-8")
    assert "state.load_more_running = True" in controller_src
    assert "state.load_more_running = False" in controller_src
    screen_src = (SRC / "screens" / "results_screen.py").read_text(encoding="utf-8")
    assert "load_more_running" in screen_src
    assert "ProgressRing" in screen_src
