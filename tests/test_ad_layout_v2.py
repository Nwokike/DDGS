"""Ad placement contracts for Reader, Extract, Images, History and Settings."""

from __future__ import annotations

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


class _DesktopPage:
    platform = ft.PagePlatform.WINDOWS
    theme_mode = ft.ThemeMode.DARK
    web = False
    width = 1200
    height = 800


@pytest.fixture(autouse=True)
def _clean_ads(monkeypatch):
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
        if isinstance(kid, list):
            for item in kid:
                yield from _walk(item)
        elif kid is not None:
            yield from _walk(kid)


def _native_ads(control):
    import flet_ads as fta

    return [c for c in _walk(control) if isinstance(c, fta.NativeAd)]


def _templates(control):
    return [a.template_style.template_type for a in _native_ads(control)]


def test_split_content_chunks_preserves_paragraphs_and_code_fences():
    from components.reader_content import split_content_chunks

    content = (
        "First paragraph.\n\n"
        "Second paragraph.\n\n"
        "```python\n"
        "def code():\n"
        "\n"
        "    return 42\n"
        "```\n\n"
        "Final paragraph."
    )
    chunks = split_content_chunks(content)
    joined = "\n\n".join(chunks)
    assert "First paragraph." in joined
    assert "Second paragraph." in joined
    assert "Final paragraph." in joined
    assert "def code():\n\n    return 42" in joined
    code_chunks = [c for c in chunks if "def code():" in c]
    assert len(code_chunks) == 1, "a fenced code block must stay in one chunk"


def test_split_content_chunks_breaks_long_paragraph_at_sentences():
    from components.reader_content import split_content_chunks

    sentence = "This is a sentence with enough words to fill space. "
    content = (sentence * 80).strip()
    chunks = split_content_chunks(content)
    assert len(chunks) > 1, "a long paragraph must be split into chunks"
    assert all(len(c) <= 2000 for c in chunks)
    assert "This is a sentence" in " ".join(chunks)


def test_build_content_with_ads_alternates_between_chunks_not_after_last():
    import flet_ads as fta

    from components.reader_content import build_content_with_ads

    paragraph = "Sentence with enough words to fill a chunk. " * 45
    content = "\n\n".join([paragraph, paragraph, paragraph, paragraph])
    controls = build_content_with_ads(
        _MobilePage(), content, slot_prefix="reader-inline"
    )
    markdowns = [c for c in controls if isinstance(c, ft.Container) and isinstance(c.content, ft.Markdown)]
    ads = [c for c in controls if _native_ads(c)]
    assert len(markdowns) > 1
    assert len(ads) == len(markdowns) - 1, "one ad between chunks, none after last"
    assert isinstance(controls[-1].content, ft.Markdown), "last child is content"
    sizes = [t for c in ads for t in _templates(c)]
    expected = [
        fta.NativeAdTemplateType.MEDIUM if i % 2 == 0 else fta.NativeAdTemplateType.SMALL
        for i in range(len(ads))
    ]
    assert sizes == expected


def test_build_content_with_ads_adds_no_ads_on_desktop():
    from components.reader_content import build_content_with_ads

    paragraph = "Sentence with enough words to fill a chunk. " * 45
    content = "\n\n".join([paragraph, paragraph, paragraph])
    controls = build_content_with_ads(
        _DesktopPage(), content, slot_prefix="reader-inline"
    )
    assert controls
    assert _native_ads(ft.Column(controls=controls)) == []


def test_reader_mixes_ads_inside_content_with_no_pinned_slot():
    reader = (SRC / "screens" / "content_reader_screen.py").read_text(encoding="utf-8")
    assert 'slot_prefix="reader-inline"' in reader
    assert "build_content_with_ads(" in reader
    assert "reader-pinned" not in reader
    assert "pooled_native_ad(" not in reader


def test_extract_is_full_page_with_inline_ads_and_no_card():
    results = (SRC / "screens" / "results_screen.py").read_text(encoding="utf-8")
    assert "build_extract_page(" in results
    assert "_extract_card" not in results
    assert "extract-inline" not in results, "extract ads live in extract_screen"

    extract = (SRC / "screens" / "extract_screen.py").read_text(encoding="utf-8")
    assert 'slot_prefix="extract-inline"' in extract
    assert "build_content_with_ads(" in extract
    assert "extract-pinned" not in extract
    assert "pooled_native_ad(" not in extract

    cards = (SRC / "components" / "results" / "cards.py").read_text(encoding="utf-8")
    assert "def _extract_card" not in cards


def test_results_pinned_ad_is_gone():
    results = (SRC / "screens" / "results_screen.py").read_text(encoding="utf-8")
    assert "results-pinned" not in results
    assert "pooled_native_ad(" not in results


def test_history_pinned_only_when_empty_and_inline_every_five():
    history = (SRC / "screens" / "history_screen.py").read_text(encoding="utf-8")
    assert 'slot_prefix="history"' in history
    assert "every=5" in history
    assert '"history-pinned"' in history
    assert "if not history" in history


def test_image_results_group_four_and_interleave_ads_like_videos():
    results = (SRC / "screens" / "results_screen.py").read_text(encoding="utf-8")
    assert "cards[i : i + 4]" in results
    assert 'slot_prefix="images"' in results
    assert "every=1" in results
    # video path still inserts every 4
    assert 'slot_prefix="results", every=4' in results
