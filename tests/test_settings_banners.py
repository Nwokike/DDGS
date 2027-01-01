"""Settings carries exactly three native ad slots in the owner's positions:

1. after Assistant (before Premium),
2. after search results (before search source),
3. before About.

Sizes alternate Medium -> Small -> Medium across the screen.
"""

from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_settings_has_exactly_three_native_ads_in_owner_order():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    body = body.split("sections = ft.Column(")[1]
    assert body.count("pooled_native_ad(") == 3, (
        "Settings must carry exactly three native ad slots (owner directive)"
    )

    pos = 0
    for marker in (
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


def test_settings_ad_sizes_alternate_medium_small_medium():
    body = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    assert 'pooled_native_ad("settings-1", page, NATIVE_MEDIUM)' in body
    assert 'pooled_native_ad("settings-2", page, NATIVE_SMALL)' in body
    assert 'pooled_native_ad("settings-3", page, NATIVE_MEDIUM)' in body
