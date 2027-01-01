"""Settings carries four native ad slots in the owner's positions:

1. immediately after Appearance / Display Theme (Small),
2. after Assistant (before Premium) (Medium),
3. after search results (before search source) (Small),
4. before About (Medium).
"""

from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_settings_has_exactly_four_native_ads_in_owner_order():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    body = body.split("sections = ft.Column(")[1]
    assert body.count("pooled_native_ad(") == 4, (
        "Settings must carry exactly four native ad slots (owner directive)"
    )

    pos = 0
    for marker in (
        "build_theme_section(",
        'pooled_native_ad("settings-appearance"',
        "build_ai_section(",
        'pooled_native_ad("settings-1"',
        "build_premium_section(",
        "build_search_rules_section(",
        'pooled_native_ad("settings-2"',
        "build_backends_section(",
        "build_storage_section(",
        'pooled_native_ad("settings-3"',
        "build_about_section(",
    ):
        idx = body.index(marker, pos)
        pos = idx + 1


def test_settings_ad_sizes_are_appearance_small_then_medium_small_medium():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    assert (
        'pooled_native_ad("settings-appearance", page, NATIVE_SMALL)' in body
    )
    assert 'pooled_native_ad("settings-1", page, NATIVE_MEDIUM)' in body
    assert 'pooled_native_ad("settings-2", page, NATIVE_SMALL)' in body
    assert 'pooled_native_ad("settings-3", page, NATIVE_MEDIUM)' in body
