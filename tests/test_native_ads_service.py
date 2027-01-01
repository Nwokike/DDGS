"""Flet 1.2 ad-service contracts: preloader, rewarded, consent, privacy UI."""

from __future__ import annotations

import asyncio
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

import flet as ft

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class _Page:
    platform = ft.PagePlatform.ANDROID
    web = False

    def __init__(self):
        self.services = []
        self.tasks = []

    def run_task(self, handler, *args, **kwargs):
        self.tasks.append((handler, args, kwargs))


async def _drain(page: _Page) -> None:
    while page.tasks:
        handler, args, kwargs = page.tasks.pop(0)
        result = handler(*args, **kwargs)
        if inspect.isawaitable(result):
            await result


def _service(monkeypatch, page=None):
    from core.state import state
    from services import ad_service as ads

    monkeypatch.setattr(ads, "_HAS_ADS", True, raising=False)
    monkeypatch.setattr(state, "is_premium", False)
    monkeypatch.setattr(state, "can_request_ads", True)
    state.last_interstitial_ts = 0.0
    page = page or _Page()
    svc = ads.AdService(page)
    svc._can_request_ads = True
    return svc, page, ads


def test_interstitial_preloader_is_idempotent_and_uses_production_id(monkeypatch):
    svc, page, ads = _service(monkeypatch)
    instances = []

    class FakePreloader:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.shown = 0
            instances.append(self)

        async def show(self):
            self.shown += 1

    monkeypatch.setattr(ads.fta, "AdPreloader", FakePreloader)

    asyncio.run(svc.preload_interstitial())
    asyncio.run(svc.preload_interstitial())
    assert len(instances) == 1, "preloader must be created once"
    pre = instances[0]
    assert pre.kwargs["unit_id"] == ads.AdService.INTERSTITIAL_ID_ANDROID_PROD
    assert pre.kwargs["ad_format"] is ads.fta.PreloadAdFormat.INTERSTITIAL
    assert pre.kwargs["buffer_size"] == 2
    assert pre in page.services

    assert asyncio.run(svc.show_interstitial()) is True
    assert pre.shown == 1
    assert svc._ensure_interstitial_preloader() is pre


def test_consent_syncs_state_and_privacy_options_outcomes(monkeypatch):
    svc, _page, ads = _service(monkeypatch)

    class FakeConsent:
        def __init__(self):
            self.status = ads.fta.PrivacyOptionsRequirementStatus.REQUIRED
            self.can = True
            self.forms = 0

        async def request_consent_info_update(self):
            pass

        async def load_and_show_consent_form_if_required(self):
            pass

        async def can_request_ads(self):
            return self.can

        async def get_privacy_options_requirement_status(self):
            return self.status

        async def show_privacy_options_form(self):
            self.forms += 1
            self.can = False

    fake = FakeConsent()
    monkeypatch.setattr(ads.fta, "ConsentManager", lambda: fake)
    from core.state import state

    asyncio.run(svc.gather_consent())
    assert state.can_request_ads is True
    assert svc.privacy_options_required is True

    assert asyncio.run(svc.show_privacy_options()) == "form_shown"
    assert fake.forms == 1
    assert state.can_request_ads is False

    fake.status = ads.fta.PrivacyOptionsRequirementStatus.NOT_REQUIRED
    assert asyncio.run(svc.show_privacy_options()) == "not_required"

    svc._consent_manager = None
    assert asyncio.run(svc.show_privacy_options()) == "no_manager"


def test_rewarded_ad_grants_only_on_on_reward(monkeypatch):
    svc, page, ads = _service(monkeypatch)
    instances = []

    class FakeRewardedAd:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.loads = 0
            self.shows = 0
            instances.append(self)

        async def load(self):
            self.loads += 1

        async def show(self):
            self.shows += 1

    monkeypatch.setattr(ads.fta, "RewardedAd", FakeRewardedAd)
    rewards = []
    failures = []

    async def flow():
        ok = await svc.show_rewarded_ad(
            lambda: rewards.append("rewarded"),
            on_failure=lambda: failures.append("failed"),
        )
        assert ok is True
        ad = instances[-1]
        assert ad.kwargs["unit_id"] == ads.AdService.REWARDED_ID_ANDROID_PROD
        ad.kwargs["on_load"](None)
        await _drain(page)
        assert ad.shows == 1
        ad.kwargs["on_reward"](SimpleNamespace(type="credits", amount=2))
        await _drain(page)
        assert rewards == ["rewarded"]
        assert failures == []
        ad.kwargs["on_close"](None)
        await _drain(page)
        assert rewards == ["rewarded"], "closing after reward must not re-grant"
        assert failures == []

    asyncio.run(flow())


def test_rewarded_early_close_or_error_calls_failure_without_reward(monkeypatch):
    svc, page, ads = _service(monkeypatch)
    instances = []

    class FakeRewardedAd:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            instances.append(self)

        async def load(self):
            pass

        async def show(self):
            pass

    monkeypatch.setattr(ads.fta, "RewardedAd", FakeRewardedAd)

    def run_case(event):
        rewards = []
        failures = []

        async def flow():
            ok = await svc.show_rewarded_ad(
                lambda: rewards.append("rewarded"),
                on_failure=lambda: failures.append("failed"),
            )
            assert ok is True
            ad = instances[-1]
            if event == "close":
                ad.kwargs["on_load"](None)
                await _drain(page)
                ad.kwargs["on_close"](None)
            else:
                ad.kwargs["on_error"](
                    SimpleNamespace(message="no fill", code=3, domain="x")
                )
            await _drain(page)

        asyncio.run(flow())
        assert rewards == [], f"{event} must never grant credits"
        assert failures == ["failed"], f"{event} must unlock the wallet button"

    run_case("close")
    run_case("error")


def test_rewarded_unavailable_on_desktop_and_premium(monkeypatch):
    from core.state import state

    class DesktopPage(_Page):
        platform = ft.PagePlatform.WINDOWS

    svc, _page, _ads = _service(monkeypatch, DesktopPage())
    assert asyncio.run(svc.show_rewarded_ad(lambda: None)) is False

    svc, _page, _ads = _service(monkeypatch)
    monkeypatch.setattr(state, "is_premium", True)
    assert asyncio.run(svc.show_rewarded_ad(lambda: None)) is False


def test_about_shows_ad_privacy_options_only_when_required(monkeypatch):
    from components.settings.sections_about import build_about_section
    from core.state import state

    class Service:
        def __init__(self, required):
            self.privacy_options_required = required

        async def show_privacy_options(self):
            return "not_required"

    class Page:
        platform = ft.PagePlatform.ANDROID
        theme_mode = ft.ThemeMode.DARK

        def run_task(self, handler, *a, **k):
            pass

    def texts(required):
        monkeypatch.setattr(state, "ad_service", Service(required))
        section = build_about_section(Page(), "https://x/p", "https://x/t")

        def walk(c):
            yield c
            for attr in ("content", "controls"):
                kid = getattr(c, attr, None)
                if isinstance(kid, list):
                    for item in kid:
                        yield from walk(item)
                elif kid is not None:
                    yield from walk(kid)

        return {
            c.value
            for c in walk(section)
            if isinstance(c, ft.Text) and isinstance(c.value, str)
        }

    assert "Ad privacy options" in texts(True)
    assert "Ad privacy options" not in texts(False)


def test_flet_1_2_ux_adoptions_are_wired():
    home = (SRC / "screens" / "home_screen.py").read_text(encoding="utf-8")
    model = (SRC / "components" / "model_picker.py").read_text(encoding="utf-8")
    controller = (SRC / "app_controller.py").read_text(encoding="utf-8")
    reader = (SRC / "screens" / "content_reader_screen.py").read_text(encoding="utf-8")
    settings = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")

    assert "text_input_action=ft.TextInputAction.SEARCH" in home
    assert "await bar.blur()" in home
    assert "text_input_action=ft.TextInputAction.SEARCH" in model
    assert "await search.blur()" in model
    assert "ft.KeyboardKey.ESCAPE" in controller
    assert "ft.KeyboardKey.BROWSER_BACK" in reader
    assert "ft.use_page_size(" in settings
