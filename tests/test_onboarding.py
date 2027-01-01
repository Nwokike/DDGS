"""Onboarding house pattern: 3 slides, no checkbox gate, responsive, legal links."""

from __future__ import annotations

import sys
from pathlib import Path

import flet as ft

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _walk(control):
    yield control
    for attr in ("content", "controls", "spans"):
        kid = getattr(control, attr, None)
        if isinstance(kid, list):
            for item in kid:
                yield from _walk(item)
        elif kid is not None:
            yield from _walk(kid)


def test_onboarding_is_three_modern_slides():
    from screens import onboarding_screen as ob

    assert len(ob._SLIDES) == 3
    assert [s["kind"] for s in ob._SLIDES] == ["brand", "steps", "privacy"]
    for slide in ob._SLIDES:
        tree = ob._build_slide(slide)
        assert isinstance(tree, ft.Column)
        assert tree.scroll == ft.ScrollMode.AUTO, "slide must scroll on short screens"
        assert list(_walk(tree)), "slide must contain controls"


def test_onboarding_has_no_terms_checkbox_or_gating():
    source = (SRC / "screens" / "onboarding_screen.py").read_text(encoding="utf-8")
    assert "ft.Checkbox" not in source
    assert "agreed" not in source
    assert "Accept the Privacy Policy & Terms of Service" not in source
    for slide in __import__("screens.onboarding_screen", fromlist=["_SLIDES"])._SLIDES:
        tree = __import__("screens.onboarding_screen", fromlist=["_build_slide"])._build_slide(
            slide
        )
        assert not [c for c in _walk(tree) if isinstance(c, ft.Checkbox)]


def test_onboarding_legal_note_has_clickable_privacy_and_terms_links():
    from screens import onboarding_screen as ob

    note = ob._legal_note(True)
    spans = [c for c in _walk(note) if isinstance(c, ft.TextSpan)]
    urls = [s.url for s in spans if s.url]
    assert ob._PRIVACY_URL in urls
    assert ob._TERMS_URL in urls
    assert "By continuing" in (note.value or "") or any(
        "By continuing" in (s.text or "") for s in spans
    )
    # The note is hidden until the final slide.
    assert ob._legal_note(False).visible is False
    assert ob._legal_note(True).visible is True


def test_onboarding_is_responsive_and_has_no_version_chip():
    source = (SRC / "screens" / "onboarding_screen.py").read_text(encoding="utf-8")
    assert "ft.use_page_size(" in source
    assert "_on_back" in source
    assert "_on_skip" in source
    assert "visible=not is_last" in source
    assert "_build_version_chip" not in source
