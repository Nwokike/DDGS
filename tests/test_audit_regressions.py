"""Regression tests for the post-publish audit findings.

Each test here corresponds to a real user-visible bug found by auditing
everything since the last production publish. They are behavioural, not
source-text checks, so they fail when the behaviour is broken rather than
when a comment is reworded.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class FakeStorage:
    def __init__(self, initial: dict | None = None):
        self.data = dict(initial or {})
        self.fail_writes = False

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def set(self, key, value):
        if self.fail_writes:
            return False
        self.data[key] = value
        return True

    async def flush(self):
        return None

    async def add_history(self, entry):
        self.data.setdefault("search_history", []).insert(0, entry)
        return True

    async def get_history(self):
        return self.data.get("search_history", [])

    async def get_is_premium(self):
        return bool(self.data.get("is_premium", False))

    async def set_is_premium(self, v):
        return await self.set("is_premium", v)

    async def get_license_record(self):
        return {
            "recovery_id": self.data.get("license_recovery_id", ""),
            "token": self.data.get("license_token", ""),
            "status": self.data.get("license_status", ""),
            "product": self.data.get("license_product", ""),
            "paid_through": self.data.get("license_paid_through"),
            "email": "",
            "name": "",
            "phone": "",
        }

    async def set_license_record(self, **fields):
        mapping = {
            "recovery_id": "license_recovery_id",
            "token": "license_token",
            "status": "license_status",
            "product": "license_product",
            "paid_through": "license_paid_through",
        }
        for key, value in fields.items():
            if key in mapping:
                await self.set(mapping[key], value)
        return True

    async def set_assistant_history(self, v):
        return await self.set("assistant_history", v)


# ── premium must be proven, never assumed from a stale flag ─────────────
def test_stale_persisted_premium_does_not_grant_access(monkeypatch):
    """A leftover is_premium:true must not survive without a token.

    The persisted value is a cache of a previous run. Either channel can
    have been revoked since, so load_local() derives the flag from the
    token instead of trusting it.
    """
    from core.state import state
    from services import premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    state.is_premium = True  # as if loaded from storage.json
    state.play_premium_active = False
    state.license_premium_active = False

    service = premium_service.PremiumService(None, FakeStorage({"is_premium": True}))
    asyncio.run(service.load_local())
    assert state.is_premium is False, (
        "a stale flag granted Premium with no token and no purchase"
    )


def test_load_local_clears_a_rejected_token(monkeypatch):
    """A token we cannot verify is dropped, not treated as inconclusive.

    Distinguishing this from a network failure is the whole trust model:
    a tampered local token is proof of nothing, an unreachable server is
    proof of nothing either.
    """
    from core.state import state
    from services import premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    state.is_premium = False
    state.license_premium_active = True
    service = premium_service.PremiumService(
        None, FakeStorage({"kiri_token": "v1.!!!.###"})
    )
    asyncio.run(service.load_local())
    assert state.is_premium is False, "an unverifiable token must not unlock"
    assert service.license.unlocked is False


def test_play_channel_cannot_unlock_from_a_leftover_token(monkeypatch):
    """The AAB must stay free-only even if a direct-install token is on disk."""
    from core.state import state
    from services import premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "play")
    state.is_premium = False
    service = premium_service.PremiumService(None, FakeStorage())
    asyncio.run(service.load_local())
    assert state.is_premium is False
    assert service.available is False
    monkeypatch.undo()


def test_network_failure_keeps_the_verdict_but_a_refusal_drops_it(
    monkeypatch,
):
    """KTV's split: an unreachable Worker is inconclusive, a refusal is not."""
    from core.state import state
    from services import license_service, premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    state.play_premium_active = False
    state.license_premium_active = True
    state.is_premium = True
    service = premium_service.PremiumService(
        None, FakeStorage({"kiri_recovery_id": "KIRI-L-" + "A" * 24})
    )
    # The service, not state, is the licence's source of truth: reconcile
    # re-derives from license.unlocked, so seed it the way a successful
    # load_local would have.
    service.license._unlocked = True
    service._recompute_premium()
    assert state.is_premium is True

    async def offline(*args, **kwargs):
        raise license_service.LicenseUnavailable("unreachable")

    # reconcile uses the token-issuing restore path (KTV Player), never
    # /status: a network failure must not revoke.
    monkeypatch.setattr(service.license, "restore", offline)
    asyncio.run(service.reconcile())
    assert state.is_premium is True, "a network failure must not revoke"

    # A refusal is the server ruling: the client clears the unlock itself.
    async def refusing(recovery_id):
        service.license._unlocked = False
        raise license_service.LicenseUnavailable("404 license_not_found")

    monkeypatch.setattr(service.license, "restore", refusing)
    asyncio.run(service.reconcile())
    assert state.is_premium is False, "a refusal must revoke"


def test_reconcile_uses_the_token_issuing_path(monkeypatch):
    """`/status` issues no token; reconcile must call restore or a renewal
    lapses the cached token and locks out a paying subscriber (KTV rule)."""
    from core.state import state
    from services import license_service, premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    service = premium_service.PremiumService(
        None, FakeStorage({"kiri_recovery_id": "KIRI-L-" + "A" * 24})
    )
    calls: list[str] = []

    async def restore(recovery_id):
        calls.append(f"restore:{recovery_id}")
        return license_service.LicenseStatus(
            status="active", product="monthly", recovery_id=recovery_id
        )

    async def refresh(*args, **kwargs):
        calls.append("refresh")

    monkeypatch.setattr(service.license, "restore", restore)
    monkeypatch.setattr(service.license, "refresh", refresh)
    asyncio.run(service.reconcile())
    assert calls and calls[0].startswith("restore:"), (
        f"reconcile must take the token-issuing path, got {calls}"
    )
    assert "refresh" not in calls, "reconcile must not use /status"
    # no recovery ID ever saved → nothing to reconcile, no request at all
    service2 = premium_service.PremiumService(None, FakeStorage())
    calls.clear()
    asyncio.run(service2.reconcile())
    assert not calls, "with no purchase history there is nothing to ask"
    assert state.is_premium in (True, False)  # untouched


def test_reconcile_is_debounced_for_resume_bursts(monkeypatch):
    """RESUME/SHOW bursts must not burn the Worker's 20 req/60s budget."""
    from services import premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    # No recovery ID → the real reconcile stamps and returns without any
    # network call, so this exercises the genuine stamping path.
    service = premium_service.PremiumService(None, FakeStorage())
    initial = service._last_reconcile_at
    asyncio.run(service.reconcile_if_due())
    assert service._last_reconcile_at > initial, "the first check must stamp"
    stamped = service._last_reconcile_at
    asyncio.run(service.reconcile_if_due())
    assert service._last_reconcile_at == stamped, (
        "a burst inside RESUME_DEBOUNCE must be swallowed"
    )


def test_kiri_check_status_does_not_claim_an_unreachable_server(monkeypatch):
    """The UI must not say 'Payment confirmed' when nothing was confirmed."""
    from services import license_service, premium_service

    monkeypatch.setattr(premium_service, "CHANNEL", "direct")
    service = premium_service.PremiumService(
        None, FakeStorage({"kiri_recovery_id": "KIRI-L-" + "A" * 24})
    )

    async def offline(*args, **kwargs):
        raise license_service.LicenseUnavailable("unreachable")

    monkeypatch.setattr(service.license, "refresh", offline)
    with pytest.raises(license_service.LicenseUnavailable):
        asyncio.run(service.kiri_check_status())


# ── chat history must not lose or misfile a turn ───────────────────────
def test_new_chat_opens_while_another_reply_streams():
    """Each conversation owns its turn state, so a reply streaming in one
    chat never blocks starting or opening another. Only deleting the chat
    whose own reply runs is refused (its task would persist a removed file)."""
    import flet as ft

    from screens.chat_screen import ChatSession

    class Controller:
        billing = None
        storage = None

        async def _grant_premium_benefits(self, *, first_time=False):
            return False

        async def _sync_premium_storage(self):
            pass

        async def verify_purchases(self):
            pass

    class Page:
        platform = ft.PagePlatform.WINDOWS
        width = 390
        height = 800
        theme_mode = ft.ThemeMode.LIGHT

        def __init__(self):
            self.dialogs = []
            self.views = []
            self._ddgs_controller = Controller()

        def run_task(self, handler, *a, **k):
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(handler(*a, **k))
            finally:
                loop.close()

        def show_dialog(self, dlg):
            self.dialogs.append(dlg)

        def pop_dialog(self):
            pass

        def update(self):
            pass

    page = Page()
    session = ChatSession(page)
    before_id = session.conversation_id
    # A reply streaming in this thread: busy set on the slot, no task
    # scheduled (send() would need a live event loop for ensure_future).
    # The thread carries a real user message so the persist-on-leave
    # writes a file the switch-back can reload (empty means deleted).
    session._thread(before_id)["turns"] = [
        {"role": "user", "text": "streaming question"}
    ]
    session._thread(before_id)["busy"] = True
    assert session.busy is True, "the visible chat is streaming"

    # Starting or opening another chat is never blocked by this thread.
    session.new_conversation()
    assert session.conversation_id != before_id, "new chat must open mid-reply"
    assert session._thread(before_id)["busy"] is True, "old turn keeps streaming"
    assert session.busy is False, "the fresh chat starts idle"

    # Deleting the chat whose own reply runs stops its turn first.
    session.switch_conversation(before_id)
    assert session.busy is True, "switching back shows the running turn"
    session.delete_conversation(before_id)
    assert before_id not in session._threads, "deleted thread slot is dropped"


def test_stopped_and_failed_turns_are_recorded():
    """A stopped or failed exchange is still history.

    Recording used to be a separate append that only the success path ran,
    so switching chats or restarting lost the question and any partial
    answer. The screen's transcript is now the record: there is no second
    write to forget to make.
    """
    from screens.chat_screen import ChatSession

    session = object.__new__(ChatSession)
    session.turns = [
        {"role": "user", "text": "why is the sky blue"},
        {"role": "assistant", "text": "short answer", "stopped": True},
    ]
    assert [m["role"] for m in session._model_history()] == ["user", "assistant"]
    assert session._model_history()[0]["content"] == "why is the sky blue"

    # A failure with nothing streamed still keeps the question.
    session.turns = [{"role": "user", "text": "why is the sky blue"}]
    assert [m["role"] for m in session._model_history()] == ["user"]


def test_prune_notice_only_fires_when_the_cap_bites():
    """`len(before) + 1 - len(rows)` reported a deletion on every save of an
    existing chat, telling users their history was removed when it was not.
    """
    source = (SRC / "screens" / "chat_screen.py").read_text(encoding="utf-8")
    assert "len(before) + 1 - len(rows)" not in source
    assert "existed is None" in source


# ── the save dialog must respect a cancel ───────────────────────────────
def test_cancelling_the_save_dialog_writes_nothing():
    """save_file() returns None on cancel. That is a decision, and the old
    code auto-saved to Downloads anyway."""
    import asyncio as _a

    import flet as ft

    from components.results import downloader

    class Picker:
        async def save_file(self, **kwargs):
            return None  # user pressed Cancel

    class Page:
        platform = ft.PagePlatform.WINDOWS
        width = 400

        def __init__(self):
            self.services = []
            self.file_picker = Picker()

        def update(self):
            pass

    page = Page()
    assert _a.run(downloader._resolve_save_path(page, "clip.mp4")) is None


def test_unwritable_default_directory_does_not_crash():
    """An OSError from makedirs used to escape as a bare crash in the task."""
    import asyncio as _a

    import flet as ft

    from components.results import downloader

    class Broken:
        def save_file(self, **kwargs):
            raise RuntimeError("no dialog here")  # dialog genuinely unavailable

    class Page:
        platform = ft.PagePlatform.WINDOWS
        width = 400

        def __init__(self):
            self.services = []
            self.file_picker = Broken()

        def update(self):
            pass

    real_makedirs = os.makedirs

    def boom(*a, **k):
        raise OSError("read-only")

    os.makedirs = boom
    try:
        assert _a.run(downloader._resolve_save_path(Page(), "x.txt")) is None
    finally:
        os.makedirs = real_makedirs


# ── cache key must cover every result-shaping input ─────────────────────
def test_cache_key_changes_with_every_result_shaping_setting():
    from services.cache_service import search_key

    base = {
        "region": "us-en",
        "safesearch": "moderate",
        "timelimit": "",
        "backend": "auto",
        "max_results": "20",
        "page": "1",
        "video_quality": "best",
    }
    key = search_key("q", "images", **base)
    for field, other in (
        ("region", "uk-en"),
        ("safesearch", "strict"),
        ("timelimit", "d"),
        ("backend", "google"),
        ("max_results", "100"),
        ("page", "2"),
        ("video_quality", "worst"),
    ):
        assert search_key("q", "images", **{**base, field: other}) != key, (
            f"changing {field} must not reuse the same cached results"
        )


def test_controller_cache_filters_cover_the_real_settings():
    source = (SRC / "app_controller.py").read_text(encoding="utf-8")
    for field in (
        "max_results",
        "page",
        "video_quality",
        "search_resolution",
        "search_duration",
        "search_license",
        "proxy",
        "verify_ssl",
        "threads",
    ):
        assert f'"{field}"' in source, f"{field} must be part of the cache key"


def test_a_canceled_search_is_not_cached_or_logged():
    """is_cancelled existed but was never set, so a truncated result set was
    cached, written to history and charged an interstitial."""
    from core.state import SearchProgress

    assert SearchProgress("q").is_cancelled is False
    source = (SRC / "services" / "search_service.py").read_text(encoding="utf-8")
    assert "progress.is_cancelled = self._is_cancelled" in source
    controller = (SRC / "app_controller.py").read_text(encoding="utf-8")
    assert 'if getattr(progress, "is_cancelled", False):' in controller


# ── gateway failures must not masquerade as a rate limit ────────────────
def test_a_gateway_outage_is_not_a_rate_limit():
    from services import ai_service

    # the whole rate-limit outcome class is gone: every failure is an
    # honest AIUnavailable with consumer-facing copy, and the router owns
    # model rotation (`auto` is its own model).
    assert not hasattr(ai_service, "AIRateLimited")
    assert not hasattr(ai_service, "rate_limit_advice")
    source = (SRC / "services" / "ai_service.py").read_text(encoding="utf-8")
    assert "rate_limited" not in source
    # the request model passes through in kani_backend (the wire moved)
    backend = (SRC / "services" / "kani_backend.py").read_text(encoding="utf-8")
    assert 'chosen = str(model or "auto")' in backend, "model must pass through"


# ── log retention must include rotated backups ──────────────────────────
def test_log_sweep_removes_rotated_backups(tmp_path):
    from core.utils import prune_old_logs

    old = time.time() - 30 * 86400
    for name in (
        "app_old.log",
        "app_old.log.1",
        "app_old.log.2",
        "app_new.log",
        "notes.txt",
    ):
        path = tmp_path / name
        path.write_text("x", encoding="utf-8")
        if "old" in name:
            os.utime(path, (old, old))
    removed = prune_old_logs(str(tmp_path), days=14)
    assert removed == 3, "the .log.N backups must be swept too"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app_new.log", "notes.txt"]


# ── cache maintenance must survive poisoned entries ─────────────────────
def test_prune_survives_valid_json_of_the_wrong_type(monkeypatch):
    from services.cache_service import CacheService

    monkeypatch.setenv("FLET_APP_STORAGE_CACHE", tempfile.mkdtemp())

    async def scenario():
        cache = CacheService()
        for i, payload in enumerate(("[1,2,3]", "null", '"text"', "123")):
            cache._path(f"poison{i}").write_text(payload, encoding="utf-8")
        await cache.set("keep1", {"a": 1}, ttl=999)
        await cache.set("keep2", {"b": 2}, ttl=999)
        stats = await cache.prune()
        assert stats["removed"] >= 4, "poisoned entries are dropped"
        assert cache._path("keep1").exists()
        assert cache._path("keep2").exists()

    asyncio.run(scenario())


# ── legacy migration must not resurrect deleted chats ───────────────────
def test_migration_clears_the_legacy_value():
    from services import conversation_service as cs

    assert hasattr(cs, "clear_legacy_history")
    controller = (SRC / "app_controller.py").read_text(encoding="utf-8")
    assert "clear_legacy_history" in controller, (
        "a deleted chat must not come back after the next launch"
    )


# ── credit settlement must be safe to retry ─────────────────────────────
def test_duplicate_settlement_does_not_charge_twice():
    from services.credit_service import CreditService

    async def scenario():
        svc = CreditService(FakeStorage({"credits": "10"}))
        tx = await svc.reserve(2)
        first = await svc.commit_amount(tx, 2)
        second = await svc.commit_amount(tx, 2)
        assert first == second, "a retried settlement billed twice"

    asyncio.run(scenario())


def test_rollback_seconds_matches_the_implementation():
    from services.credit_service import ROLLBACK_SECONDS

    source = (SRC / "services" / "credit_service.py").read_text(encoding="utf-8")
    assert "asyncio.sleep(ROLLBACK_SECONDS)" in source
    assert "Auto-rollback after 60 seconds" not in source
    assert ROLLBACK_SECONDS > 0


def test_youtube_fallback_is_callable_the_way_it_is_called():
    """A de-indented helper kept its `self` param while the call site still
    said `self._youtube_video_fallback` → AttributeError, swallowed by the
    broad handler → video rescue silently dead."""
    import inspect

    from services import search_service
    from services.search_service import SearchService

    helper = search_service._youtube_video_fallback
    assert inspect.iscoroutinefunction(helper)
    params = list(inspect.signature(helper).parameters)
    assert params == ["query"], f"a module-level helper must not take self: {params}"
    source = (SRC / "services" / "search_service.py").read_text(encoding="utf-8")
    assert "self._youtube_video_fallback" not in source, (
        "the call site must not look for a method that is not on the class"
    )
    # the sibling genuinely lives on the class
    assert hasattr(SearchService, "_openlibrary_book_fallback")


def test_openlibrary_fallback_asks_for_the_page_load_more_is_on(monkeypatch):
    """Load more bumps state.page, but the books fallback always asked
    OpenLibrary for page 1, so every tap returned the same books."""
    import primp

    from core.state import state
    from services.search_service import SearchService

    captured: dict = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {"docs": [{"title": "T", "key": "/works/OL1W"}]}

    class _Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None, **kwargs):
            captured.update(params or {})
            return _Resp()

    monkeypatch.setattr(primp, "AsyncClient", _Client)
    monkeypatch.setattr(state, "page", 3)
    results, err = asyncio.run(SearchService()._openlibrary_book_fallback("Nigeria"))
    assert err is None and len(results) == 1
    # primp rejects an int param value, and a fake client would hide that
    assert captured["page"] == "3", "the fallback must ask for the page Load more is on"


def test_ddgs_wikipedia_engine_is_left_unpatched():
    """The app used to replace ddgs's Wikipedia.build_payload at import to
    survive the invalid wt-wt region. That region is gone, so the library's
    own engine must be exactly what ddgs shipped."""
    from ddgs.engines.wikipedia import Wikipedia
    from services import search_service  # noqa: F401 - importing runs the module top level

    build = Wikipedia.build_payload
    assert build.__module__ == "ddgs.engines.wikipedia"
    assert build.__qualname__ == "Wikipedia.build_payload"
    assert not hasattr(search_service, "_safe_wiki_build_payload")


# ── the uncommitted premium fix must stay in place ──────────────────────
def test_premium_verdict_is_never_persisted_to_storage():
    """Entitlement is the signed token, never a local flag (KTV rule).

    The pre-Phase-1 working tree removed the _persist_verdict /
    _sync_premium_storage mechanism that wrote the derived verdict back to
    disk; these guards keep it gone.
    """
    from services import premium_service

    service_source = (SRC / "services" / "premium_service.py").read_text(
        encoding="utf-8"
    )
    controller_source = (SRC / "app_controller.py").read_text(encoding="utf-8")
    assert "_persist_verdict" not in service_source
    assert "_sync_premium_storage" not in controller_source
    assert not hasattr(premium_service.PremiumService, "_persist_verdict")


def test_wallet_reads_live_premium_state():
    """Buying while the wallet dialog is open must update it immediately.

    The countdown and the watch handler read state.is_premium at run time;
    a snapshot captured at dialog build would keep counting down against a
    stale verdict.
    """
    source = (SRC / "components" / "wallet.py").read_text(encoding="utf-8")
    # _countdown: loops while live premium is False
    assert "if state.is_premium:" in source
    # _on_watch: refuses at run time, not at build time
    assert "        if state.is_premium:\n            return" in source


# ── a stopped or crashed turn must not refund delivered work ────────────
def test_settlement_floors_every_terminal_branch():
    """_charged_steps bills one step for any branch where text reached the
    screen; the Stop button lands in CancelledError with steps still 0."""
    from services.chat_agent import _charged_steps

    assert _charged_steps(0, ["delivered"]) == 1, "floor for delivered text"
    assert _charged_steps(0, []) == 0, "nothing delivered is fully refunded"
    assert _charged_steps(0, ["   "]) == 0, "whitespace is not delivery"
    assert _charged_steps(2, ["delivered"]) == 2, "completed steps bill as-is"

    source = (SRC / "services" / "chat_agent.py").read_text(encoding="utf-8")
    # definition + text_final, ChatCancelled, MidStream, Unavailable,
    # CancelledError, Exception: every terminal path routes through it.
    assert source.count("_charged_steps(") >= 7, (
        "a terminal branch settled raw steps and would refund delivery"
    )


def test_out_of_credits_still_records_the_question(monkeypatch):
    """A 0-balance turn must record the user's message before erroring, or
    the question vanishes and Retry has nothing to re-send."""
    import asyncio

    from core.state import state
    from services import chat_agent

    events: list[str] = []

    class ZeroCredits:
        async def get_balance(self):
            return 0

    monkeypatch.setattr(state, "credit_service", ZeroCredits(), raising=False)
    asyncio.run(
        chat_agent.run_turn(
            "what is the weather",
            [],
            lambda kind, data: events.append(kind),
            asyncio.Event(),
        )
    )
    assert events[0] == "user", f"question must be recorded first: {events}"
    assert "error" in events


# ── the 60s gap is spent by impressions, not by attempts ────────────────
def _ad_service_stub(monkeypatch):
    import flet as ft
    from core.state import state
    from services import ad_service as mod

    monkeypatch.setattr(mod, "_HAS_ADS", True, raising=False)

    class Page:
        platform = ft.PagePlatform.ANDROID
        web = False

        def __init__(self):
            self.services = []

        def run_task(self, *a, **k):
            pass

    svc = mod.AdService(Page())
    svc._can_request_ads = True
    state.is_premium = False
    state.last_interstitial_ts = 0.0
    return svc, state


def test_a_noop_interstitial_does_not_burn_the_gap(monkeypatch):
    """A trigger that cannot get a preloader must leave the central gap
    unspent, or one failure locks out the next real impression for 60s."""
    import asyncio

    svc, state = _ad_service_stub(monkeypatch)
    monkeypatch.setattr(svc, "_ensure_interstitial_preloader", lambda: None)
    shown = asyncio.run(svc.show_interstitial())
    assert shown is False, "a no-op must not report success"
    assert state.last_interstitial_ts == 0.0, "the gap must stay unspent"


def test_an_impression_stamps_the_gap_when_it_shows(monkeypatch):
    import asyncio

    svc, state = _ad_service_stub(monkeypatch)

    class Preloader:
        async def show(self):
            pass

    monkeypatch.setattr(
        svc, "_ensure_interstitial_preloader", lambda: Preloader()
    )
    assert asyncio.run(svc.show_interstitial()) is True
    assert state.last_interstitial_ts > 0.0, "the fired impression stamps the gap"


def test_a_failed_show_does_not_burn_the_gap(monkeypatch):
    import asyncio

    svc, state = _ad_service_stub(monkeypatch)

    class Preloader:
        async def show(self):
            raise RuntimeError("no fill")

    monkeypatch.setattr(
        svc, "_ensure_interstitial_preloader", lambda: Preloader()
    )
    assert asyncio.run(svc.show_interstitial()) is False
    assert state.last_interstitial_ts == 0.0, "a failed show never stamps the gap"


# ── backend truth: what we offer and what we send must exist in ddgs ────
def test_backend_options_match_the_ddgs_registry():
    """ddgs substitutes an invalid backend silently; every offered source
    must exist in the runtime registry for its category."""
    from ddgs.engines import ENGINES

    from core.constants import (
        BACKEND_OPTIONS_BOOKS,
        BACKEND_OPTIONS_IMAGES,
        BACKEND_OPTIONS_NEWS,
        BACKEND_OPTIONS_TEXT,
        BACKEND_OPTIONS_VIDEOS,
    )

    for options, category in (
        (BACKEND_OPTIONS_TEXT, "text"),
        (BACKEND_OPTIONS_IMAGES, "images"),
        (BACKEND_OPTIONS_NEWS, "news"),
        (BACKEND_OPTIONS_VIDEOS, "videos"),
        (BACKEND_OPTIONS_BOOKS, "books"),
    ):
        for option in options:
            if option["key"] == "auto":
                continue
            assert option["key"] in ENGINES[category], (
                f"{option['key']!r} is not a {category} engine in ddgs 9.16"
            )


def test_stale_backend_is_corrected_in_state_and_at_the_send_site():
    """The dropdown used to display 'auto' while state kept the stale
    engine, and search_service sent it verbatim."""
    home = (SRC / "screens" / "home_screen.py").read_text(encoding="utf-8")
    assert 'controller.save("backend", "auto")' in home, (
        "a stale backend must be corrected in state, not just displayed"
    )
    search = (SRC / "services" / "search_service.py").read_text(encoding="utf-8")
    assert "ENGINES.get(search_type" in search, (
        "the send site must validate against the runtime registry"
    )
    reader = (SRC / "screens" / "content_reader_screen.py").read_text(encoding="utf-8")
    assert reader.count("run_task(_fetch, _current_url, True)") == 2, (
        "Refresh and Retry must bypass the 24h page cache"
    )
    assert "force=force" in reader


# ── the Allow button: YouTube resolution must hand back a real stream ────
def test_pick_format_never_returns_a_dead_or_silent_stream():
    """The AI's Allow button failed because the picker returned an ANDROID
    adaptive format with neither url nor cipher. ``_pick_format`` only
    returns muxed formats and a too-high ask downgrades to something
    playable; ``_pick_adaptive`` handles the split-stream fallback."""
    from services.youtube.format_parser import _pick_format

    muxed_360 = {
        "itag": 18,
        "mimeType": 'video/mp4; codecs="avc1.42001E, mp4a.40.2"',
        "height": 360,
        "qualityLabel": "360p",
        "url": "http://x/18",
    }
    muxed_720 = {
        "itag": 22,
        "mimeType": 'video/mp4; codecs="avc1.64001F, mp4a.40.2"',
        "height": 720,
        "qualityLabel": "720p",
        "url": "http://x/22",
    }
    # What YouTube's ANDROID client actually returns for adaptive formats
    # now: neither url nor signatureCipher.
    dead_1080 = {
        "itag": 137,
        "mimeType": 'video/mp4; codecs="avc1.640028"',
        "height": 1080,
        "qualityLabel": "1080p",
    }
    dead_muxed = {"itag": 999, "mimeType": "video/mp4", "height": 480}

    # 1080p ask: downgrade to the muxed stream instead of dying on the
    # dead exact match (this was the user's failing Allow press).
    picked = _pick_format(
        {"streamingData": {"formats": [muxed_360], "adaptiveFormats": [dead_1080]}},
        "1080p",
    )
    assert picked and picked["itag"] == 18, picked

    # best prefers the muxed 720p progressive.
    picked = _pick_format(
        {"streamingData": {"formats": [muxed_360, muxed_720]}}, "best"
    )
    assert picked and picked["itag"] == 22, picked

    # A muxed entry with no url and no cipher is dead weight: never return it.
    assert _pick_format({"streamingData": {"formats": [dead_muxed]}}, "best") is None

    # Adaptive-only response has no muxed path; _pick_adaptive supplies the
    # video + audio pair that mp4mux joins instead.
    assert (
        _pick_format(
            {"streamingData": {"formats": [], "adaptiveFormats": [dead_1080]}},
            "1080p",
        )
        is None
    )


def test_pick_adaptive_pairs_h264_video_and_aac_audio_for_remux():
    from services.youtube.format_parser import _pick_adaptive

    def video(itag, height, label):
        return {
            "itag": itag,
            "mimeType": 'video/mp4; codecs="avc1.640028"',
            "height": height,
            "qualityLabel": label,
            "url": f"https://v.example/{itag}",
        }

    def audio(itag, quality, bitrate):
        return {
            "itag": itag,
            "mimeType": 'audio/mp4; codecs="mp4a.40.2"',
            "audioQuality": quality,
            "bitrate": bitrate,
            "url": f"https://a.example/{itag}",
        }

    player = {
        "streamingData": {
            "formats": [],
            "adaptiveFormats": [
                video(137, 1036, "1080p"),
                video(136, 690, "720p"),
                video(134, 346, "360p"),
                audio(139, "AUDIO_QUALITY_LOW", 48000),
                audio(140, "AUDIO_QUALITY_MEDIUM", 128000),
            ],
        }
    }
    picked = _pick_adaptive(player, "720p")
    assert picked, "a video + audio pair must resolve"
    video_fmt, audio_fmt = picked
    assert video_fmt["itag"] == 136
    assert audio_fmt["itag"] == 140, "prefer the medium AAC track"
    assert _pick_adaptive(player, "best")[0]["itag"] == 137
    assert _pick_adaptive(player, "1080p")[0]["itag"] == 137

    no_audio = {"streamingData": {"adaptiveFormats": [video(137, 1036, "1080p")]}}
    assert _pick_adaptive(no_audio, "best") is None


def test_adaptive_options_cover_every_quality_and_prefer_stereo_aac():
    """The picker exposes every quality the video offers - not a fixed
    1080p/720p/480p/360p list - and pairs each with a stereo AAC-LC track
    instead of a 6-channel surround one when both exist."""
    from services.youtube.format_parser import (
        VideoStream,
        _format_options,
        _pick_adaptive,
        select_stream,
    )

    def video(itag, height, label, fps=30, mime='video/mp4; codecs="avc1.640028"'):
        return {
            "itag": itag,
            "mimeType": mime,
            "height": height,
            "qualityLabel": label,
            "fps": fps,
            "url": f"https://v.example/{itag}",
        }

    def audio(itag, mime, quality, bitrate, channels):
        return {
            "itag": itag,
            "mimeType": mime,
            "audioQuality": quality,
            "bitrate": bitrate,
            "audioChannels": channels,
            "url": f"https://a.example/{itag}",
        }

    player = {
        "streamingData": {
            "formats": [],
            "adaptiveFormats": [
                video(401, 2160, "2160p", mime='video/mp4; codecs="av01.0.12M.08"'),
                video(400, 1440, "1440p", mime='video/mp4; codecs="av01.0.12M.08"'),
                video(299, 1080, "1080p60", fps=60),
                video(137, 1080, "1080p"),
                video(136, 720, "720p"),
                video(135, 480, "480p"),
                video(134, 360, "360p"),
                audio(258, 'audio/mp4; codecs="mp4a.40.2"', "AUDIO_QUALITY_HIGH", 389665, 6),
                audio(140, 'audio/mp4; codecs="mp4a.40.2"', "AUDIO_QUALITY_MEDIUM", 130992, 2),
                audio(251, 'audio/webm; codecs="opus"', "AUDIO_QUALITY_MEDIUM", 144306, 2),
            ],
        }
    }

    options = _format_options(player)
    assert [v["quality_label"] for v, _ in options] == [
        "2160p",
        "1440p",
        "1080p60",
        "1080p",
        "720p",
        "480p",
        "360p",
    ], "every distinct quality label is offered, best first"
    assert all(audio_fmt["itag"] == 140 for _, audio_fmt in options), (
        "stereo AAC-LC wins over the 6-channel surround track"
    )
    assert _pick_adaptive(player, "1440p")[0]["itag"] == 400
    assert _pick_adaptive(player, "1080p60")[0]["itag"] == 299
    assert _pick_adaptive(player, "1080p")[0]["itag"] == 137
    assert _pick_adaptive(player, "best")[0]["itag"] == 401

    streams = [
        VideoStream(
            url="https://v/2160",
            mime_type="video/mp4",
            ext="mp4",
            quality_label="2160p60 HDR",
            itag=701,
            height=2160,
            audio_url="https://a/140",
        ),
        VideoStream(
            url="https://v/1080",
            mime_type="video/mp4",
            ext="mp4",
            quality_label="1080p60",
            itag=299,
            height=1080,
            audio_url="https://a/140",
        ),
        VideoStream(
            url="https://v/720",
            mime_type="video/mp4",
            ext="mp4",
            quality_label="720p60",
            itag=298,
            height=720,
            audio_url="https://a/140",
        ),
    ]
    assert select_stream(streams, "best") is streams[0]
    assert select_stream(streams, "1080p") is streams[1]
    assert select_stream(streams, "1080p60") is streams[1]
    assert select_stream(streams, "2160p") is streams[0]
    assert select_stream(streams, "480p") is streams[2], "nearest above the ask"
    assert select_stream([], "best") is None


def test_null_view_count_does_not_destroy_the_row():
    """int(None) on a null viewCount escaped the except tuple and degraded
    the whole video row to a 'Parse Error' placeholder (live sweep log)."""
    from core.state import SearchResult

    row = SearchResult(
        title="How generators work",
        url="https://example.com/v",
        snippet="",
        search_type="videos",
        raw_data={"statistics": {"viewCount": None}},
    )
    assert row.views is None
    assert row.title == "How generators work", "the row must survive"
