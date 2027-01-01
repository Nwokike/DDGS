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
    # video/text path still inserts every 4
    assert 'slot_prefix="results"' in results
    assert "every=4" in results
    assert results.count("frame=AD_FRAME_GLASS") >= 2


def test_reference_links_are_inline_before_chunking_so_they_stay_clickable():
    from components.reader_content import split_content_chunks

    filler = " ".join(f"word{i}." for i in range(220))
    content = (
        "Intro with [a link][1], [`with`][2] and [multi\nline][3].\n\n"
        "```python\nliteral = '[inside][1]'\n```\n\n"
        f"{filler}\n\n"
        "[1]: https://example.com/a\n"
        "[2]: https://example.com/with\n"
        "[3]: https://example.com/b_(c)\n"
    )
    chunks = split_content_chunks(content)
    joined = "\n\n".join(chunks)
    assert len(chunks) > 1
    assert "[a link](https://example.com/a)" in chunks[0]
    assert "[`with`](https://example.com/with)" in chunks[0]
    assert "[multi\nline](https://example.com/b_(c))" in chunks[0]
    assert "[inside][1]" in joined, "code blocks must not be rewritten"
    assert "[1]:" not in joined, "reference definitions are folded in and removed"


def test_reference_links_handle_nested_brackets_wrapped_labels_and_images():
    from components.reader_content import resolve_reference_links

    content = (
        "[ [Wikipedia] [The Free Encyclopedia] ][14]\n"
        "Citation ^{[[9]][134]} and [[MDN]][571].\n"
        "Wrapped [split label][7\n91].\n"
        "Image ![alt][2].\n\n"
        "[14]: https://example.com/wiki\n"
        "[134]: https://example.com/cite\n"
        "[571]: https://example.com/mdn\n"
        "[791]: https://example.com/791\n"
        "[2]: https://example.com/img.png\n"
    )
    resolved = resolve_reference_links(content)
    assert (
        "[ [Wikipedia] [The Free Encyclopedia] ](https://example.com/wiki)"
        in resolved
    )
    assert "[[9]](https://example.com/cite)" in resolved
    assert "[[MDN]](https://example.com/mdn)" in resolved
    assert "[split label](https://example.com/791)" in resolved
    assert "![alt](https://example.com/img.png)" in resolved
    assert "[14]:" not in resolved


def test_reference_links_skip_multi_backtick_inline_code():
    from components.reader_content import resolve_reference_links

    content = (
        "Use ``a`[x][1]`` and [a][1] and [`with`][2].\n\n"
        "[1]: https://e.com/a\n"
        "[2]: https://e.com/w\n"
    )
    resolved = resolve_reference_links(content)
    assert "``a`[x][1]``" in resolved
    assert "`[x](https://" not in resolved
    assert "[a](https://e.com/a)" in resolved
    assert "[`with`](https://e.com/w)" in resolved


def test_tables_stay_atomic_and_links_inside_keep_their_text():
    from components.reader_content import split_content_chunks

    intro = " ".join(f"intro{i}." for i in range(300))
    rows = "\n".join(
        f"| Lang {i} | Sentence one about language {i}. "
        f"Sentence two with [doc {i}][1]. |"
        for i in range(25)
    )
    table = "| Language | Notes |\n| --- | --- |\n" + rows
    content = f"{intro}\n\n{table}\n\n[1]: https://example.com/doc\n"
    chunks = split_content_chunks(content)
    assert len(chunks) > 1
    table_indexes = [i for i, chunk in enumerate(chunks) if "| Language | Notes |" in chunk]
    assert len(table_indexes) == 1
    table_chunk = chunks[table_indexes[0]]
    for i in range(25):
        assert f"Lang {i}" in table_chunk
        assert f"| Lang {i}" not in "".join(
            chunk for j, chunk in enumerate(chunks) if j != table_indexes[0]
        )
    assert "[doc 0](https://example.com/doc)" in table_chunk
    assert "[1]:" not in "\n\n".join(chunks)


def test_ddgs_box_table_stays_atomic():
    from components.reader_content import split_content_chunks

    intro = " ".join(f"intro{i}." for i in range(300))
    rows = "\n".join(
        f"L{i}│Sentence one. Sentence two about row {i}. [doc][1]"
        for i in range(20)
    )
    table = "Lang│Notes\n────┼─────\n" + rows
    content = f"{intro}\n\n{table}\n\n[1]: https://example.com/doc\n"
    chunks = split_content_chunks(content)
    table_chunks = [c for c in chunks if "Lang│Notes" in c]
    assert len(table_chunks) == 1
    assert all(f"L{i}│" in table_chunks[0] for i in range(20))


@pytest.mark.parametrize(
    ("words", "expected_ads"),
    [
        (100, 0),
        (300, 1),
        (650, 2),
        (1000, 3),
        (1500, 4),
        (2500, 5),
        (10000, 5),
    ],
)
def test_inline_ad_count_scales_with_article_length(words, expected_ads):
    from components.reader_content import split_content_chunks

    paragraphs = []
    per_paragraph = max(1, words // 10)
    for p in range(10):
        paragraphs.append(
            " ".join(f"p{p}word{i}." for i in range(per_paragraph))
        )
    chunks = split_content_chunks("\n\n".join(paragraphs))
    assert len(chunks) - 1 == expected_ads


def test_inline_ads_keep_bare_surface_and_generous_breathing_room():
    from components.reader_content import build_content_with_ads
    from core import tokens

    paragraph = " ".join(f"word{i}." for i in range(100))
    content = "\n\n".join([paragraph] * 10)
    controls = build_content_with_ads(
        _MobilePage(), content, slot_prefix="reader-inline"
    )
    ad_wrappers = [c for c in controls if _native_ads(c)]
    assert ad_wrappers
    for wrapper in ad_wrappers:
        assert wrapper.bgcolor is None, "Reader/Extract ads stay bare, not glass"
        assert wrapper.border is None
        assert wrapper.padding.top >= tokens.SPACE_LG
        assert wrapper.padding.bottom >= tokens.SPACE_LG


def test_card_screens_frame_ads_while_reader_extract_chat_stay_bare():
    settings = (SRC / "screens" / "settings_screen.py").read_text(encoding="utf-8")
    results = (SRC / "screens" / "results_screen.py").read_text(encoding="utf-8")
    history = (SRC / "screens" / "history_screen.py").read_text(encoding="utf-8")
    home = (SRC / "screens" / "home_screen.py").read_text(encoding="utf-8")
    reader = (SRC / "screens" / "content_reader_screen.py").read_text(encoding="utf-8")
    extract = (SRC / "screens" / "extract_screen.py").read_text(encoding="utf-8")
    chat = (SRC / "screens" / "chat_screen.py").read_text(encoding="utf-8")
    content = (SRC / "components" / "reader_content.py").read_text(encoding="utf-8")

    assert settings.count("frame=AD_FRAME_SECTION") == 4
    assert results.count("frame=AD_FRAME_GLASS") >= 2
    assert "frame=AD_FRAME_GLASS" in history
    assert home.count("frame=AD_FRAME_GLASS") == 2
    assert "AD_FRAME_" not in reader
    assert "AD_FRAME_" not in extract
    assert "AD_FRAME_" not in content
    assert "AD_FRAME_" not in chat
