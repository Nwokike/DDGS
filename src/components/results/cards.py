from __future__ import annotations

import flet as ft

from components.results.cards_media import (
    _books_card,
    _image_card,
    _news_card,
    _video_card,
)
from components.results.detail_sheet import (
    _result_actions_sheet,
    _show_result_sheet,
)
from core import theme, tokens
from core.state import SearchResult
from core.theme import AppColors
from core.utils import FetchNav, display_url, resolve_url

# Tap pacing for extract-card link opens: a double-tap must not stack
# two Reader views.
_link_nav = FetchNav()


def _open_link_in_reader(page: ft.Page, base_url: str, link: str) -> None:
    """Open a tapped content link in the full-screen Reader.

    Direct fetches already show their content full-width on the results
    screen; a subsequent page must continue in the same full-screen
    surface (the Reader), not drop a preview modal over the results.
    """
    resolved = resolve_url(base_url, link)
    if resolved is None or not _link_nav.allow_tap():
        return
    ctrl = getattr(page, "_ddgs_controller", None)
    if ctrl:
        ctrl.open_content_reader(resolved)


def _text_card(r: SearchResult, i: int, page: ft.Page) -> ft.GestureDetector:
    # Long-press (mobile) / right-click (desktop) opens the quick actions
    # sheet (plan C3); primary taps keep opening the detail sheet.
    return ft.GestureDetector(
        on_secondary_tap=lambda e: _result_actions_sheet(page, r),
        content=ft.Container(
            on_long_press=lambda e: _result_actions_sheet(page, r),
            content=ft.Column(
                [
                    ft.Text(
                        r.title,
                        size=tokens.FONT_MD,
                        weight=ft.FontWeight.W_600,
                        color=AppColors.PRIMARY,
                        max_lines=2,
                        font_family="Outfit",
                    ),
                    ft.Text(
                        display_url(r.url),
                        size=tokens.FONT_XS,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        r.snippet,
                        size=tokens.FONT_SM,
                        color=ft.Colors.ON_SURFACE,
                        max_lines=3,
                        style=ft.TextStyle(height=1.4),
                    ),
                ],
                spacing=tokens.SPACE_XS,
                tight=True,
            ),
            padding=16,
            border_radius=tokens.RADIUS_LG,
            bgcolor=theme.adaptive_glass_bg(page),
            border=ft.Border.all(1, theme.adaptive_glass_border(page)),
            ink=True,
            on_click=lambda _: _show_result_sheet(page, r, "text"),
        ),
    )


CARD_BUILDERS = {
    "text": _text_card,
    "images": _image_card,
    "videos": _video_card,
    "news": _news_card,
    "books": _books_card,
}
