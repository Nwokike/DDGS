"""Settings carries four native ad slots in the owner's positions:

1. immediately after Appearance / Display Theme (Small),
2. after Assistant (before Premium) (Medium),
3. after search results (before search source) (Small),
4. before About (Medium).
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _calls(body: str) -> list[str]:
    return re.findall(r"pooled_native_ad\((.*?)\),", body, re.DOTALL)


def test_settings_has_exactly_four_native_ads_in_owner_order():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    body = body.split("sections = ft.Column(")[1]
    assert body.count("pooled_native_ad(") == 4, (
        "Settings must carry exactly four native ad slots (owner directive)"
    )
    assert body.count("frame=AD_FRAME_SECTION") == 4

    pos = 0
    for marker in (
        "build_theme_section(",
        "settings-appearance",
        "build_ai_section(",
        "settings-1",
        "build_premium_section(",
        "build_search_rules_section(",
        "settings-2",
        "build_backends_section(",
        "build_storage_section(",
        "settings-3",
        "build_about_section(",
    ):
        idx = body.index(marker, pos)
        pos = idx + 1


def test_settings_ad_sizes_are_appearance_small_then_medium_small_medium():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    calls = _calls(body)
    assert len(calls) == 4
    expected = (
        ("settings-appearance", "NATIVE_SMALL"),
        ("settings-1", "NATIVE_MEDIUM"),
        ("settings-2", "NATIVE_SMALL"),
        ("settings-3", "NATIVE_MEDIUM"),
    )
    for call, (slot, size) in zip(calls, expected, strict=True):
        assert f'"{slot}"' in call
        assert size in call
        assert "frame=AD_FRAME_SECTION" in call
