"""Shared article renderer: chunks extracted content and mixes native ads in.

Used by the full-page Reader and the full-page Extract surface so both put
the same alternating Medium/Small ad slots inside the content itself, with
no separate pinned ad.
"""

from __future__ import annotations

import re

import flet as ft

from components.native_ad import alternating_native_ad
from core import theme, tokens

_TARGET_CHUNK_CHARS = 1800
_MAX_BLOCKS_PER_CHUNK = 3
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _block_is_code(block: str) -> bool:
    return any(_FENCE_RE.match(line) for line in block.split("\n"))


def _split_long_block(block: str, target: int = _TARGET_CHUNK_CHARS) -> list[str]:
    """Split an oversized prose block at sentence boundaries, keeping code whole."""
    if len(block) <= target or _block_is_code(block):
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
    return pieces or [block]


def split_content_chunks(content: str) -> list[str]:
    """Split markdown/text into article-sized chunks on paragraph boundaries.

    Blank lines separate blocks; fenced code blocks are never split. Long
    paragraphs are broken at sentence boundaries. The rendered markdown
    preserves the original words; only whitespace between chunks changes.
    """
    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []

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

    expanded: list[str] = []
    for block in blocks:
        expanded.extend(_split_long_block(block))

    chunks: list[str] = []
    chunk: list[str] = []
    chunk_len = 0
    for block in expanded:
        extra = len(block) + (2 if chunk else 0)
        if chunk and (
            len(chunk) >= _MAX_BLOCKS_PER_CHUNK
            or chunk_len + extra > _TARGET_CHUNK_CHARS
        ):
            chunks.append("\n\n".join(chunk))
            chunk = []
            chunk_len = 0
        chunk.append(block)
        chunk_len += len(block) + (2 if len(chunk) > 1 else 0)

    if chunk:
        chunks.append("\n\n".join(chunk))
    return chunks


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
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, tokens.SPACE_SM
                ),
            )
        )
        if index < len(chunks) - 1:
            ad = alternating_native_ad(slot_prefix, index, page=page)
            if not _ad_is_empty(ad):
                controls.append(
                    ft.Container(
                        content=ad,
                        padding=ft.Padding(
                            tokens.SPACE_LG,
                            tokens.SPACE_XS,
                            tokens.SPACE_LG,
                            tokens.SPACE_XS,
                        ),
                    )
                )
    return controls
