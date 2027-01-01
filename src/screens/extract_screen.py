"""Full-page Extract result - reader-like layout without a card wrapper.

The extracted content fills the page with alternating native ads mixed
inside the Markdown chunks. There is no ad below the content and no pinned
ad, because the content already carries its own in-flow ad slots.
"""

from __future__ import annotations

import flet as ft

from components.reader_content import build_content_with_ads
from components.results.cards import _open_link_in_reader
from components.results.content_fetcher import build_format_chip_bar
from components.results.downloader import (
    _save_bytes_content,
    _save_text_content,
)
from components.results.empty_states import build_error_box, build_loading_box
from core import theme, tokens
from core.snack import show_snack
from core.state import state
from core.utils import set_extract_format
from screens.content_reader_screen import _page_title


def _extract_title(result: dict | None, url: str) -> str:
    if isinstance(result, dict):
        declared = result.get("title")
        if isinstance(declared, str) and declared.strip():
            return declared.strip()[:120]
        content = result.get("content")
        if isinstance(content, str) and content:
            return _page_title(content, url)
    return _page_title(None, url)


def build_extract_page(page: ft.Page, progress, extract_result, controller) -> ft.Control:
    url = str(
        (extract_result or {}).get("url")
        if isinstance(extract_result, dict) and extract_result.get("url")
        else (progress.query or "")
    )
    result = extract_result if isinstance(extract_result, dict) else None
    content = result.get("content") if result else None
    is_bytes = isinstance(content, bytes)
    title = _extract_title(result, url)

    async def save_extract(e=None):
        if content is None:
            return
        if is_bytes:
            await _save_bytes_content(page, content, "extracted_file.bin")
        else:
            await _save_text_content(page, str(content), "extracted_page.md")

    async def _change_format(new_fmt: str):
        await set_extract_format(page, new_fmt)
        from core.state import SearchProgress
        from services.search_service import SearchService

        # Mirror the Reader's loading/error handling during re-extraction:
        # publish a running progress state, then the finished state, so the
        # full page shows its spinner/error instead of a stale result.
        progress_state = SearchProgress(
            query=url, search_type="extract", is_running=True
        )
        state.search_progress = progress_state
        result, err = await SearchService().extract_url(url, fmt=new_fmt)
        progress_state.is_running = False
        progress_state.error = err
        if result:
            state.extract_result = result
        state.search_progress = progress_state
        if not result:
            show_snack(
                page,
                ft.SnackBar(
                    ft.Text(f"Could not re-extract ({err or 'Unavailable'})")
                ),
            )

    def _open_reader(e=None):
        if not state.is_premium and state.ad_service:
            try:
                page.run_task(state.ad_service.show_interstitial)
            except Exception:
                pass
        opener = getattr(controller, "open_content_reader", None)
        if opener is not None and url:
            opener(url, str(content) if not is_bytes else None, title)

    def _on_link_tap(e):
        _open_link_in_reader(page, url, e.data)

    appbar = ft.AppBar(
        leading=ft.IconButton(
            icon=ft.Icons.ARROW_BACK_ROUNDED,
            icon_size=tokens.ICON_MD,
            on_click=lambda _: page.run_task(controller.go_home),
            tooltip="Back to Home",
        ),
        title=ft.Column(
            [
                ft.Text(
                    title or url,
                    size=tokens.FONT_MD,
                    weight=ft.FontWeight.W_600,
                    font_family="Outfit",
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    url,
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
            spacing=2,
        ),
        bgcolor=ft.Colors.TRANSPARENT,
        elevation=0,
        toolbar_height=64,
    )

    actions_row = ft.Container(
        content=ft.Row(
            [
                ft.IconButton(
                    icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                    icon_size=tokens.ICON_SM,
                    tooltip="Open in full reader",
                    on_click=_open_reader,
                ),
                ft.IconButton(
                    icon=ft.Icons.OPEN_IN_BROWSER_ROUNDED,
                    icon_size=tokens.ICON_SM,
                    tooltip="Open in browser",
                    action=ft.OpenUrl(url or ""),
                ),
                ft.IconButton(
                    icon=ft.Icons.SAVE_ALT_ROUNDED,
                    icon_size=tokens.ICON_SM,
                    tooltip="Save content to file",
                    on_click=lambda e: page.run_task(save_extract),
                ),
                ft.IconButton(
                    icon=ft.Icons.REFRESH_ROUNDED,
                    icon_size=tokens.ICON_SM,
                    tooltip="Refresh content",
                    on_click=lambda _: page.run_task(controller.run_extract, url),
                ),
            ],
            spacing=0,
            wrap=False,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(4, 0, 4, 0),
    )

    format_bar_container = ft.Container(
        content=build_format_chip_bar(
            state.extract_format, lambda k: page.run_task(_change_format, k)
        ),
        padding=ft.Padding(
            tokens.SPACE_MD, tokens.SPACE_XS, tokens.SPACE_MD, tokens.SPACE_XS
        ),
    )

    is_running = bool(getattr(progress, "is_running", False))
    error = getattr(progress, "error", None)
    loading_box = build_loading_box(is_running)
    error_box = build_error_box(
        error,
        url,
        is_running,
        False,
        lambda q: page.run_task(controller.run_extract, q),
    )

    if result and content is not None:
        content_controls = build_content_with_ads(
            page,
            content,
            slot_prefix="extract-inline",
            on_tap_link=_on_link_tap,
        )
        if not content_controls:
            content_controls = [_empty_content()]
    else:
        content_controls = [_empty_content()]

    content_column = ft.Column(
        controls=content_controls,
        spacing=0,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
        visible=not is_running and not error,
    )

    return ft.Container(
        content=ft.Column(
            [
                appbar,
                actions_row,
                format_bar_container,
                loading_box,
                error_box,
                content_column,
            ],
            spacing=0,
            expand=True,
        ),
        gradient=theme.AppStyles.brand_gradient(page),
        expand=True,
    )


def _empty_content() -> ft.Container:
    return ft.Container(
        content=ft.Column(
            [
                ft.Icon(
                    ft.Icons.ERROR_OUTLINE_ROUNDED,
                    size=tokens.ICON_LG,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
                ft.Text(
                    "No content extracted.",
                    size=tokens.FONT_MD,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    text_align=ft.TextAlign.CENTER,
                    font_family="Outfit",
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=tokens.SPACE_SM,
        ),
        padding=ft.Padding(32, 48, 32, 48),
        alignment=ft.Alignment.CENTER,
        expand=True,
    )
