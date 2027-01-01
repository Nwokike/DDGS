"""Shared article renderer: chunks extracted content and mixes native ads in.

Used by the full-page Reader and the full-page Extract surface so both put
the same alternating Medium/Small ad slots inside the content itself, with
no glass card (neither page uses glass containers). Reference-style links
(``[text][1]`` with definitions at the end, which is what ddgs' Markdown
extractor emits) are resolved to inline links before chunking so every link
stays clickable inside its own chunk.
"""

from __future__ import annotations

import re

import flet as ft

from components.native_ad import alternating_native_ad
from core import theme, tokens

# Ads are placed by article length, not by fixed character slices:
# ~1000 words -> 3 ads, shorter pages -> 1-2, longer pages -> 4-5 (capped).
_MAX_INLINE_ADS = 5
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+\S")
_REF_DEF_RE = re.compile(
    r'^[ \t]{0,3}\[([^\[\]\n]+)\]:[ \t]*(?:<([^>\n]+)>|(\S+))'
    r'(?:[ \t]+(?:"[^"\n]*"|\'[^\'\n]*\'|\([^)\n]*\)))?[ \t]*$'
)
_PIPE_TABLE_DELIM_RE = re.compile(
    r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$"
)
_BOX_TABLE_CHARS = frozenset("│┼┬┴├┤")


def _normalize_label(label: str) -> str:
    # ddgs tables wrap long labels across lines ("[71\n0]"), so whitespace
    # is not significant when matching a use to its definition.
    return "".join(label.split()).casefold()


def _balanced_parens(url: str) -> bool:
    depth = 0
    for char in url:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _markdown_destination(url: str) -> str:
    """Format a URL for an inline Markdown link destination."""
    if any(char.isspace() for char in url) or not _balanced_parens(url):
        return f"<{url}>"
    return url


def _code_span_end(text: str, start: int) -> int | None:
    """Return the index after a complete backtick code span, or None.

    Handles runs of any length, so a double-backtick span like
    ``` ``a`[x][1]`` ``` is skipped as one unit instead of exposing the
    inner single backtick to link conversion.
    """
    end_run = start
    while end_run < len(text) and text[end_run] == "`":
        end_run += 1
    run = end_run - start
    index = end_run
    while index < len(text):
        if text[index] != "`":
            index += 1
            continue
        close = index
        while close < len(text) and text[close] == "`":
            close += 1
        if close - index == run:
            return close
        index = close
    return None


def _parse_reference_link(
    text: str,
    start: int,
    defs: dict[str, str],
    *,
    image: bool,
) -> tuple[int, str] | None:
    """Parse one reference link at ``text[start] == '['``.

    Link text may contain balanced nested brackets (ddgs emits
    ``[ [Wikipedia] [The Free Encyclopedia] ][14]`` and ``[[9]][134]``)
    and inline code. A full reference label cannot contain an unescaped
    bracket. Inline links already written as ``[text](url)`` are left alone.
    """
    length = len(text)
    depth = 0
    index = start
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            index += 2
            continue
        if char == "`":
            code_end = _code_span_end(text, index)
            if code_end is not None:
                index = code_end
                continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                break
        index += 1
    else:
        return None

    close = index
    inner = text[start + 1 : close]
    after = close + 1

    if after < length and text[after] == "[":
        # Explicit reference label: [text][label] or collapsed [text][].
        label_end = after + 1
        label_chars: list[str] = []
        while label_end < length:
            char = text[label_end]
            if char == "\\" and label_end + 1 < length:
                label_chars.append(text[label_end : label_end + 2])
                label_end += 2
                continue
            if char == "[":
                return None  # a reference label cannot contain '['
            if char == "]":
                break
            label_chars.append(char)
            label_end += 1
            if label_end - after > 1000:
                return None
        else:
            return None
        label = "".join(label_chars)
        url = defs.get(_normalize_label(label if label.strip() else inner))
        if not url:
            return None
        return (
            label_end + 1,
            f"{'!' if image else ''}[{inner}]({_markdown_destination(url)})",
        )

    if after < length and text[after] == "(":
        return None  # already an inline link

    # Shortcut reference: [label] when that label has a definition.
    url = defs.get(_normalize_label(inner))
    if not url or not inner.strip():
        return None
    return (
        after,
        f"{'!' if image else ''}[{inner}]({_markdown_destination(url)})",
    )


def _convert_reference_uses_paragraph(text: str, defs: dict[str, str]) -> str:
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            out.append(text[index : index + 2])
            index += 2
            continue
        if char == "`":
            code_end = _code_span_end(text, index)
            if code_end is not None:
                out.append(text[index:code_end])
                index = code_end
                continue
        if char == "!" and index + 1 < length and text[index + 1] == "[":
            parsed = _parse_reference_link(text, index + 1, defs, image=True)
            if parsed is not None:
                end, replacement = parsed
                out.append(replacement)
                index = end
                continue
            out.append(char)
            index += 1
            continue
        if char == "[":
            parsed = _parse_reference_link(text, index, defs, image=False)
            if parsed is not None:
                end, replacement = parsed
                out.append(replacement)
                index = end
                continue
        out.append(char)
        index += 1
    return "".join(out)


def _convert_reference_uses(text: str, defs: dict[str, str]) -> str:
    """Resolve reference links in prose while leaving inline code untouched.

    Conversion is scoped to paragraphs (blank-line separated) because a
    CommonMark inline code span cannot cross a blank line: an unmatched
    backtick in one paragraph must never swallow links in the next one
    (ddgs pages contain malformed code spans).
    """
    parts = re.split(r"(\n[ \t]*\n)", text)
    for index in range(0, len(parts), 2):
        parts[index] = _convert_reference_uses_paragraph(parts[index], defs)
    return "".join(parts)


def _split_fenced_segments(text: str) -> list[tuple[bool, str]]:
    """Split markdown into (is_code_fence, text) segments, fences intact."""
    segments: list[tuple[bool, str]] = []
    prose: list[str] = []
    code: list[str] = []
    in_fence = False
    fence_marker: str | None = None

    def flush_prose() -> None:
        if prose:
            segments.append((False, "\n".join(prose)))
            prose.clear()

    def flush_code() -> None:
        if code:
            segments.append((True, "\n".join(code)))
            code.clear()

    for line in text.split("\n"):
        stripped = line.lstrip()
        if in_fence:
            code.append(line)
            if fence_marker and stripped.startswith(fence_marker):
                flush_code()
                in_fence = False
                fence_marker = None
            continue
        if _FENCE_RE.match(line):
            flush_prose()
            code.append(line)
            in_fence = True
            fence_marker = "```" if stripped.startswith("```") else "~~~"
            continue
        prose.append(line)

    flush_prose()
    flush_code()
    return segments


def resolve_reference_links(content: str) -> str:
    """Inline Markdown reference links and drop their definitions.

    ddgs returns Markdown whose links are reference style (``[text][1]``)
    with every ``[1]: url`` definition grouped at the end of the document.
    Once the article is split into chunks, definitions land only in the last
    chunk - leaving every link in the earlier chunks unresolved and
    unclickable. Resolving them to inline links before splitting keeps the
    URL next to its text in every chunk.
    """
    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    defs: dict[str, str] = {}
    cleaned: list[str] = []
    in_fence = False
    fence_marker: str | None = None

    for line in lines:
        stripped = line.lstrip()
        if in_fence:
            cleaned.append(line)
            if fence_marker and stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = None
            continue
        if _FENCE_RE.match(line):
            cleaned.append(line)
            in_fence = True
            fence_marker = "```" if stripped.startswith("```") else "~~~"
            continue
        match = _REF_DEF_RE.match(line)
        if match:
            url = match.group(2) or match.group(3) or ""
            if url:
                defs[_normalize_label(match.group(1))] = url
            continue
        cleaned.append(line)

    if not defs:
        return text

    segments = _split_fenced_segments("\n".join(cleaned))
    return "\n".join(
        segment if is_code else _convert_reference_uses(segment, defs)
        for is_code, segment in segments
    )


def _block_is_code(block: str) -> bool:
    return any(_FENCE_RE.match(line) for line in block.split("\n"))


def _block_is_table(block: str) -> bool:
    """True for a Markdown pipe table or ddgs' box-drawn table blocks."""
    lines = block.split("\n")
    if any(_BOX_TABLE_CHARS.intersection(line) for line in lines):
        return True
    pipe_lines = [line for line in lines if "|" in line]
    if len(pipe_lines) < 2:
        return False
    if any(_PIPE_TABLE_DELIM_RE.match(line) for line in lines):
        return True
    return all(
        line.strip().startswith("|") and line.strip().endswith("|")
        for line in pipe_lines
    )


def _block_is_atomic(block: str) -> bool:
    """A block whose internal lines must stay together (code or table)."""
    return _block_is_code(block) or _block_is_table(block)


def _split_by_lines(block: str, target: int) -> list[str]:
    pieces: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in block.split("\n"):
        extra = len(line) + (1 if current else 0)
        if current and current_len + extra > target:
            pieces.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line) + (1 if len(current) > 1 else 0)
    if current:
        pieces.append("\n".join(current))
    return pieces or [block]


def _split_long_block(block: str, target: int = 1800) -> list[str]:
    """Split an oversized prose block at sentence boundaries, keeping code whole.

    Tables and fenced code blocks are atomic: splitting a table destroys its
    header/row structure and wraps its cells into fragments. Other blocks
    with no usable sentence break (bibliography lists) are split on line
    boundaries so one giant block cannot starve the ad budget.
    """
    if len(block) <= target or _block_is_atomic(block):
        return [block]
    sentences = _SENTENCE_SPLIT_RE.split(block)
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if current and len(candidate) > target:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)

    out: list[str] = []
    for piece in pieces or [block]:
        if len(piece) > target and "\n" in piece:
            out.extend(_split_by_lines(piece, target))
        else:
            out.append(piece)
    return out or [block]


def _parse_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    fence_marker: str | None = None

    for line in text.split("\n"):
        stripped = line.lstrip()
        if in_fence:
            current.append(line)
            if fence_marker and stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = None
            continue
        if _FENCE_RE.match(line):
            if current:
                blocks.append("\n".join(current))
                current = []
            current.append(line)
            in_fence = True
            fence_marker = "```" if stripped.startswith("```") else "~~~"
            continue
        if not line.strip():
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line)

    if current:
        blocks.append("\n".join(current))
    return blocks


def _target_ad_count(words: int) -> int:
    """How many inline ads an article of this length should carry."""
    if words < 150:
        return 0
    if words < 500:
        return 1
    if words < 850:
        return 2
    if words < 1250:
        return 3
    if words < 1800:
        return 4
    return _MAX_INLINE_ADS


def _split_for_chunks(blocks: list[str], chunk_count: int) -> list[str]:
    """Split prose blocks until there are enough pieces for `chunk_count`."""
    if chunk_count <= 1:
        return blocks
    total_chars = sum(len(block) + 2 for block in blocks)
    # Split long blocks into pieces smaller than a chunk so grouping can
    # balance them instead of letting one oversized block dominate a chunk.
    target = max(400, total_chars // (chunk_count * 2))
    expanded: list[str] = []
    for block in blocks:
        expanded.extend(_split_long_block(block, target))

    while len(expanded) < chunk_count:
        best_index = -1
        best_len = -1
        for index, block in enumerate(expanded):
            if _block_is_atomic(block):
                continue
            if len(_SENTENCE_SPLIT_RE.split(block)) <= 1:
                continue
            if len(block) > best_len:
                best_len = len(block)
                best_index = index
        if best_index < 0:
            break
        block = expanded.pop(best_index)
        parts = _split_long_block(block, max(1, len(block) // 2))
        if len(parts) <= 1:
            expanded.insert(best_index, block)
            break
        expanded[best_index:best_index] = parts
    return expanded


def _group_blocks(blocks: list[str], chunk_count: int) -> list[list[str]]:
    """Group blocks into balanced chunks, keeping a heading with its section."""
    if len(blocks) <= chunk_count:
        return [[block] for block in blocks]

    total_chars = sum(len(block) + 2 for block in blocks)
    target = max(1, total_chars // chunk_count)
    groups: list[list[str]] = []
    current: list[str] = []
    current_len = 0

    for index, block in enumerate(blocks):
        remaining_blocks = len(blocks) - index
        groups_left = chunk_count - len(groups) - 1
        if (
            current
            and len(groups) < chunk_count - 1
            and (
                current_len >= target
                or (
                    current_len + len(block) > target * 1.2
                    and current_len >= target * 0.4
                )
                or remaining_blocks <= groups_left
            )
        ):
            groups.append(current)
            current = []
            current_len = 0
        current.append(block)
        current_len += len(block) + 2
    if current:
        groups.append(current)

    # An ad should never split a heading from the content it introduces.
    for group_index in range(len(groups) - 1):
        while (
            len(groups[group_index]) > 1
            and not _block_is_atomic(groups[group_index][-1])
            and _HEADING_RE.match(groups[group_index][-1].strip())
        ):
            moved = groups[group_index].pop()
            groups[group_index + 1].insert(0, moved)
    return groups


def split_content_chunks(content: str) -> list[str]:
    """Split markdown/text into article-sized chunks on paragraph boundaries.

    Reference links are resolved to inline links first so definitions do not
    get stranded in the last chunk. Blank lines separate blocks; fenced code
    blocks and tables are never split. The number of chunks follows the
    article length (about one ad per 350 words, capped at 5).
    """
    text = resolve_reference_links(str(content or ""))
    if not text.strip():
        return []

    blocks = _parse_blocks(text)
    if not blocks:
        return []

    ads = _target_ad_count(len(text.split()))
    chunk_count = ads + 1
    if chunk_count <= 1:
        return ["\n\n".join(blocks)]

    expanded = _split_for_chunks(blocks, chunk_count)
    groups = _group_blocks(expanded, chunk_count)
    return ["\n\n".join(group) for group in groups if group]


def _ad_is_empty(ad: ft.Control) -> bool:
    return (
        isinstance(ad, ft.Container)
        and ad.width == 0
        and ad.height == 0
        and ad.content is None
    )


def build_content_with_ads(
    page: ft.Page,
    content: str | bytes | None,
    *,
    slot_prefix: str,
    on_tap_link=None,
) -> list[ft.Control]:
    """Render extracted content as Markdown chunks with ads between them."""
    if content is None:
        return []
    if isinstance(content, bytes):
        return [
            ft.Container(
                content=ft.Text(
                    f"[Binary content: {len(content)} bytes]",
                    size=tokens.FONT_SM,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    font_family="Outfit",
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, tokens.SPACE_LG
                ),
            )
        ]

    chunks = split_content_chunks(str(content))
    if not chunks:
        return []

    is_dark = theme.is_dark_mode(page)
    controls: list[ft.Control] = []
    for index, chunk in enumerate(chunks):
        controls.append(
            ft.Container(
                content=ft.Markdown(
                    value=chunk,
                    selectable=True,
                    extension_set="gitHubWeb",
                    code_theme=(
                        ft.MarkdownCodeTheme.DRACULA
                        if is_dark
                        else ft.MarkdownCodeTheme.DEFAULT
                    ),
                    on_tap_link=on_tap_link,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG,
                    tokens.SPACE_MD,
                    tokens.SPACE_LG,
                    tokens.SPACE_MD,
                ),
            )
        )
        if index < len(chunks) - 1:
            ad = alternating_native_ad(slot_prefix, index, page=page)
            if not _ad_is_empty(ad):
                controls.append(
                    ft.Container(
                        content=ad,
                        # Generous breathing room around an inline ad: the
                        # article should never feel walled off by ad rows.
                        padding=ft.Padding(
                            tokens.SPACE_LG,
                            tokens.SPACE_LG,
                            tokens.SPACE_LG,
                            tokens.SPACE_LG,
                        ),
                    )
                )
    return controls
