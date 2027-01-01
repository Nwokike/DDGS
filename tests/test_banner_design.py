"""Native ad design contract (owner directive):

* bare NativeAd controls; card-based screens (Settings, results, Home,
  History) wrap them in matching glass/section card frames, while Reader,
  Extract and Assistant chat stay bare because they have no card containers,
* Medium and Small templates styled from the app theme; no LARGE exists,
* sticky/pinned slots use Small, everything else alternates Medium -> Small,
* premium, desktop, web and pre-consent stay zero-size,
* production unit IDs (never Google test IDs), pooling and periodic insertion.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import flet as ft
import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class _MobilePage:
    platform = ft.PagePlatform.ANDROID
    theme_mode = ft.ThemeMode.DARK
    web = False
    width = 400
    height = 800


class _LightMobilePage(_MobilePage):
    theme_mode = ft.ThemeMode.LIGHT


class _DesktopPage:
    platform = ft.PagePlatform.WINDOWS
    theme_mode = ft.ThemeMode.DARK
    web = False
    width = 1200
    height = 800


class _WebMobilePage(_MobilePage):
    web = True


@pytest.fixture(autouse=True)
def _clean_ad_state(monkeypatch):
    from components.native_ad import clear_native_ad_pool
    from core.state import state

    monkeypatch.setattr(state, "is_premium", False)
    monkeypatch.setattr(state, "can_request_ads", True)
    monkeypatch.setattr(state, "ad_service", None, raising=False)
    clear_native_ad_pool()
    yield
    clear_native_ad_pool()


def _walk(control):
    yield control
    for attr in ("content", "controls"):
        kid = getattr(control, attr, None)
        if kid is None:
            continue
        if isinstance(kid, list):
            for item in kid:
                yield from _walk(item)
        else:
            yield from _walk(kid)


def _native(control):
    import flet_ads as fta

    ads = [c for c in _walk(control) if isinstance(c, fta.NativeAd)]
    assert len(ads) == 1, f"expected one NativeAd, found {len(ads)}"
    return ads[0]


def test_medium_native_ad_is_bare_and_themed():
    import flet_ads as fta

    from components.native_ad import NATIVE_MEDIUM, build_native_ad
    from core.theme import AppColors

    row = build_native_ad(
        _MobilePage(), size=NATIVE_MEDIUM, unit_id="ca-app-pub-test/native"
    )
    assert isinstance(row, ft.Row)
    assert row.alignment == ft.MainAxisAlignment.CENTER
    assert len(row.controls) == 1

    ad = _native(row)
    assert ad.template_style.template_type is fta.NativeAdTemplateType.MEDIUM
    assert ad.media_aspect_ratio is fta.NativeAdMediaAspectRatio.LANDSCAPE
    assert ad.start_muted is True
    assert ad.template_style.bgcolor == AppColors.DARK_SURFACE
    assert ad.template_style.primary_text_style.color == AppColors.DARK_TEXT
    assert ad.template_style.secondary_text_style.color == AppColors.DARK_TEXT_DIM
    assert ad.template_style.call_to_action_text_style.bgcolor == AppColors.PRIMARY
    assert ad.unit_id == "ca-app-pub-test/native"

    # Bare: no glass/card wrapper around the ad.
    containers = [c for c in _walk(row) if isinstance(c, ft.Container)]
    assert containers == [], "native ad must not be wrapped in a container/glass"


def test_small_native_ad_uses_small_template_and_light_theme():
    import flet_ads as fta

    from components.native_ad import NATIVE_SMALL, build_native_ad
    from core.theme import AppColors

    ad = _native(
        build_native_ad(
            _LightMobilePage(), size=NATIVE_SMALL, unit_id="ca-app-pub-test/native"
        )
    )
    assert ad.template_style.template_type is fta.NativeAdTemplateType.SMALL
    assert ad.media_aspect_ratio is None
    assert ad.template_style.bgcolor == AppColors.LIGHT_SURFACE
    assert ad.template_style.primary_text_style.color == AppColors.LIGHT_TEXT


def test_native_ad_contains_no_label_text():
    from components.native_ad import NATIVE_MEDIUM, build_native_ad

    row = build_native_ad(
        _MobilePage(), size=NATIVE_MEDIUM, unit_id="ca-app-pub-test/native"
    )
    texts = [c for c in _walk(row) if isinstance(c, ft.Text)]
    assert texts == [], "the SPONSORED tag is gone by design (Sherlock)"


def test_sponsored_label_exists_nowhere_under_src():
    """The literal label must not exist as a string anywhere in the app."""
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value.strip() == "SPONSORED"
            ):
                raise AssertionError(
                    f"{path.relative_to(SRC)}:{node.lineno} carries the "
                    "banned SPONSORED label"
                )


def test_native_ad_gates_premium_desktop_web_and_consent(monkeypatch):
    from components.native_ad import build_native_ad
    from core.state import state

    unit = "ca-app-pub-test/native"
    monkeypatch.setattr(state, "is_premium", True)
    ctrl = build_native_ad(_MobilePage(), unit_id=unit)
    assert (ctrl.width, ctrl.height) == (0, 0)
    monkeypatch.setattr(state, "is_premium", False)

    for page in (_DesktopPage(), _WebMobilePage()):
        ctrl = build_native_ad(page, unit_id=unit)
        assert (ctrl.width, ctrl.height) == (0, 0)

    monkeypatch.setattr(state, "can_request_ads", False)
    ctrl = build_native_ad(_MobilePage(), unit_id=unit)
    assert (ctrl.width, ctrl.height) == (0, 0)


def test_native_pool_reuses_slot_size_and_theme(monkeypatch):
    from components.native_ad import (
        AD_FRAME_GLASS,
        AD_FRAME_SECTION,
        NATIVE_MEDIUM,
        NATIVE_SMALL,
        clear_native_ad_pool,
        pooled_native_ad,
    )
    from core.state import state
    from core.theme import AppColors

    a = pooled_native_ad("slot-a", _MobilePage(), NATIVE_MEDIUM)
    b = pooled_native_ad("slot-a", _MobilePage(), NATIVE_MEDIUM)
    assert a is b, "the same slot/size/theme must reuse one control"
    c = pooled_native_ad("slot-a", _MobilePage(), NATIVE_SMALL)
    assert c is not a, "a different size is a different ad"
    d = pooled_native_ad("slot-b", _MobilePage(), NATIVE_MEDIUM)
    assert d is not a, "a different slot is a different ad"

    light = pooled_native_ad("slot-a", _LightMobilePage(), NATIVE_MEDIUM)
    assert light is not a, "theme is part of the pool key"

    glass = pooled_native_ad(
        "slot-a", _MobilePage(), NATIVE_MEDIUM, frame=AD_FRAME_GLASS
    )
    assert glass is not a, "frame is part of the pool key"
    assert isinstance(glass, ft.Container)
    assert glass.bgcolor == "white,0.05"
    assert glass.border is not None
    assert glass.border_radius > 0
    assert _native(glass).template_style.bgcolor == ft.Colors.TRANSPARENT

    section = pooled_native_ad(
        "slot-a", _MobilePage(), NATIVE_MEDIUM, frame=AD_FRAME_SECTION
    )
    assert isinstance(section, ft.Container)
    assert section.bgcolor == AppColors.DARK_SURFACE
    assert section.border is not None
    assert _native(section).template_style.bgcolor == ft.Colors.TRANSPARENT

    light_section = pooled_native_ad(
        "slot-a", _LightMobilePage(), NATIVE_MEDIUM, frame=AD_FRAME_SECTION
    )
    assert light_section.bgcolor == AppColors.LIGHT_SURFACE

    # Bare remains the default (Reader / Extract / chat).
    assert isinstance(a, ft.Row)
    assert not isinstance(a, ft.Container)

    monkeypatch.setattr(state, "can_request_ads", False)
    assert (pooled_native_ad("slot-a", _MobilePage()).width) == 0
    monkeypatch.setattr(state, "can_request_ads", True)

    clear_native_ad_pool()
    fresh = pooled_native_ad("slot-a", _MobilePage(), NATIVE_MEDIUM)
    assert fresh is not a, "clear_native_ad_pool drops pooled ads"


def test_alternating_native_ad_starts_medium_then_small():
    import flet_ads as fta

    from components.native_ad import alternating_native_ad

    first = _native(alternating_native_ad("feed", 0, page=_MobilePage()))
    second = _native(alternating_native_ad("feed", 1, page=_MobilePage()))
    third = _native(alternating_native_ad("feed", 2, page=_MobilePage()))
    assert first.template_style.template_type is fta.NativeAdTemplateType.MEDIUM
    assert second.template_style.template_type is fta.NativeAdTemplateType.SMALL
    assert third.template_style.template_type is fta.NativeAdTemplateType.MEDIUM


def test_insert_periodic_ads_never_after_last_and_alternates():
    import flet_ads as fta

    from components.native_ad import insert_periodic_ads

    items = [ft.Text(str(i)) for i in range(10)]
    out = insert_periodic_ads(
        items, slot_prefix="feed", every=4, page=_MobilePage()
    )
    assert len(out) == 12
    assert [o.value for o in out if isinstance(o, ft.Text)] == [str(i) for i in range(10)]
    first_ad = _native(out[4])
    second_ad = _native(out[9])
    assert first_ad.template_style.template_type is fta.NativeAdTemplateType.MEDIUM
    assert second_ad.template_style.template_type is fta.NativeAdTemplateType.SMALL
    assert out[-1] is items[-1], "never insert an ad after the last item"

    four = [ft.Text(str(i)) for i in range(4)]
    assert len(insert_periodic_ads(four, slot_prefix="x", every=4)) == 4

    five = [ft.Text(str(i)) for i in range(5)]
    out5 = insert_periodic_ads(
        five, slot_prefix="y", every=4, page=_MobilePage()
    )
    assert len(out5) == 6 and isinstance(_native(out5[4]), object)


def test_production_ad_unit_ids_are_not_google_test_ids():
    from services.ad_service import AdService

    assert AdService.USE_TEST_IDS is False
    assert AdService.NATIVE_ID_ANDROID_PROD == (
        "ca-app-pub-5679949845754640/6603711292"
    )
    assert AdService.REWARDED_ID_ANDROID_PROD == (
        "ca-app-pub-5679949845754640/8156466119"
    )
    for unit in (
        AdService.NATIVE_ID_ANDROID_PROD,
        AdService.INTERSTITIAL_ID_ANDROID_PROD,
        AdService.REWARDED_ID_ANDROID_PROD,
    ):
        assert "3940256099942544" not in unit
