"""HistoryScreen - search history list with re-search and clear-all.

Converted from views/history_view.py to declarative @ft.component.
"""

from __future__ import annotations

import flet as ft
from flet import Control

from components.app_header import AppHeader
from contexts.app_state_ctx import AppStateCtx
from contexts.controller_ctx import ControllerMethodsCtx
from core import theme, tokens
from components.native_ad import (
    AD_FRAME_GLASS,
    NATIVE_SMALL,
    insert_periodic_ads,
    pooled_native_ad,
)
from core.theme import AppColors
from core.snack import show_snack

_TAB_ICONS = {
    "text": ft.Icons.SEARCH_ROUNDED,
    "images": ft.Icons.IMAGE_ROUNDED,
    "videos": ft.Icons.PLAY_CIRCLE_ROUNDED,
    "news": ft.Icons.ARTICLE_ROUNDED,
    "books": ft.Icons.BOOK_ROUNDED,
    "extract": ft.Icons.DOWNLOAD_ROUNDED,
}

_TAB_LABELS = {
    "text": "Web",
    "images": "Images",
    "videos": "Videos",
    "news": "News",
    "books": "Books",
    "extract": "Extract",
}


@ft.component
def HistoryScreen() -> Control:
    """Search history with re-search and clear-all."""
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)

    history = state.search_history

    from flet import context as flet_context

    def _get_page():
        return flet_context.page

    def _on_research(query: str, search_type: str):
        _get_page().run_task(controller.start_search, query, search_type)

    def _on_delete_entry(entry: dict):
        # Swipe-to-delete (plan C5): one entry gone, persisted, list
        # re-renders off the same observable state clear-all uses.
        try:
            state.search_history.remove(entry)
        except ValueError:
            return
        _get_page().run_task(
            controller.save_async, "history", list(state.search_history)
        )

    def _on_clear():
        page = _get_page()

        saved = [dict(entry) for entry in state.search_history]

        async def _do_clear():
            page.pop_dialog()
            state.search_history.clear()
            await controller.save_async("history", [])

            def _undo(e=None):
                state.search_history.clear()
                state.search_history.extend(saved)
                page.run_task(controller.save_async, "history", list(saved))

            show_snack(
                page,
                ft.SnackBar(ft.Text("History cleared"), action="Undo", on_action=_undo),
            )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(
                "Clear All History?",
                font_family="Outfit",
                size=tokens.FONT_LG,
                weight=ft.FontWeight.BOLD,
            ),
            content=ft.Text(
                "This will remove all saved searches. You can undo right after.",
                style=ft.TextStyle(height=1.4),
            ),
            actions=[
                ft.TextButton("Cancel", on_click=lambda _: page.pop_dialog()),
                ft.FilledButton(
                    "Clear All",
                    on_click=lambda _: page.run_task(_do_clear),
                    style=ft.ButtonStyle(
                        bgcolor=AppColors.ERROR, color=ft.Colors.WHITE
                    ),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)

    def _go_home():
        controller.navigate_tab(0)

    # ── Build history list ──
    if history:
        items = []
        for entry in history:
            q = entry.get("query", "")
            st = entry.get("search_type", "text")
            ts = entry.get("timestamp", "")
            rc = entry.get("results_count", 0)
            icon = _TAB_ICONS.get(st, ft.Icons.SEARCH_ROUNDED)
            label = _TAB_LABELS.get(st, st.capitalize())

            items.append(
                ft.Dismissible(
                    on_dismiss=lambda _, entry=entry: _on_delete_entry(entry),
                    background=ft.Container(
                        content=ft.Icon(
                            ft.Icons.DELETE_OUTLINE_ROUNDED,
                            color=ft.Colors.WHITE,
                            size=tokens.ICON_MD,
                        ),
                        alignment=ft.Alignment.CENTER_RIGHT,
                        bgcolor=AppColors.ERROR,
                        border_radius=tokens.BORDER_RADIUS_LG,
                        padding=ft.Padding(0, 0, tokens.SPACE_LG, 0),
                    ),
                    content=ft.Container(
                        content=ft.Row(
                            [
                                ft.Container(
                                    content=ft.Icon(
                                        icon,
                                        size=tokens.ICON_MD,
                                        color=AppColors.PRIMARY,
                                    ),
                                    padding=10,
                                    bgcolor=ft.Colors.with_opacity(
                                        0.12, AppColors.PRIMARY
                                    ),
                                    border_radius=tokens.BORDER_RADIUS_MD,
                                ),
                                ft.Column(
                                    [
                                        ft.Text(
                                            q,
                                            size=tokens.FONT_MD,
                                            weight=ft.FontWeight.W_600,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                            font_family="Outfit",
                                        ),
                                        ft.Text(
                                            f"{label} \u00b7 {rc} results \u00b7 {ts}",
                                            size=tokens.FONT_XS,
                                            color=ft.Colors.ON_SURFACE_VARIANT,
                                            font_family="Outfit",
                                        ),
                                    ],
                                    spacing=2,
                                    expand=True,
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.ARROW_FORWARD_ROUNDED,
                                    icon_size=tokens.ICON_SM,
                                    on_click=lambda _, qq=q, stt=st: _on_research(
                                        qq, stt
                                    ),
                                ),
                            ],
                            spacing=tokens.SPACE_MD,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        padding=ft.Padding(
                            tokens.SPACE_MD,
                            tokens.SPACE_SM,
                            tokens.SPACE_SM,
                            tokens.SPACE_SM,
                        ),
                        border_radius=tokens.BORDER_RADIUS_LG,
                        bgcolor=theme.adaptive_glass_bg(flet_context.page),
                        border=ft.Border.all(
                            1, theme.adaptive_glass_border(flet_context.page)
                        ),
                        ink=True,
                        on_click=lambda _, qq=q, stt=st: _on_research(qq, stt),
                    ),
                )
            )

        # With entries, mix ads inside the list every 5 rows (Proot's
        # AD_EVERY_ROWS cadence), alternating Medium -> Small; no pinned ad.
        items = insert_periodic_ads(
            items,
            slot_prefix="history",
            every=5,
            page=flet_context.page,
            frame=AD_FRAME_GLASS,
        )
        history_list = ft.Column(
            controls=items, spacing=8, scroll=ft.ScrollMode.AUTO, expand=True
        )
    else:
        history_list = ft.Container(
            content=ft.Column(
                [
                    ft.Container(height=60),
                    ft.Icon(
                        ft.Icons.HISTORY_ROUNDED,
                        size=64,
                        color=ft.Colors.with_opacity(0.3, AppColors.PRIMARY),
                    ),
                    ft.Container(height=16),
                    ft.Text(
                        "No history yet",
                        size=tokens.FONT_LG,
                        weight=ft.FontWeight.W_600,
                        font_family="Outfit",
                    ),
                    ft.Text(
                        "Your searches will appear here",
                        size=tokens.FONT_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                        font_family="Outfit",
                    ),
                ],
                horizontal_alignment="center",
                spacing=4,
            ),
            padding=ft.Padding(
                tokens.SPACE_XL, tokens.SPACE_XL, tokens.SPACE_XL, tokens.SPACE_XL
            ),
            expand=True,
            alignment=ft.Alignment.CENTER,
        )

    # ── Header with KTV/Sherlock live version chip ──
    header_actions = []
    if history:
        header_actions.append(
            ft.IconButton(
                icon=ft.Icons.DELETE_SWEEP_ROUNDED,
                icon_size=tokens.ICON_MD,
                on_click=lambda _: _on_clear(),
                icon_color=AppColors.ERROR,
                tooltip="Clear history",
            )
        )

    # History is a top-level dashboard page like Home: same gear + theme
    # so the user can reach Settings or flip the theme from either.
    controller = ft.use_context(ControllerMethodsCtx)
    header = AppHeader(
        _get_page(),
        title="History",
        subtitle="Search & extraction history",
        show_back=True,
        on_back=lambda _: _go_home(),
        extra_actions=header_actions,
        on_settings=lambda e: controller.navigate_tab(2),
    )

    return ft.Container(
        content=ft.Column(
            [
                header,
                ft.Container(
                    content=history_list,
                    padding=ft.Padding(tokens.SPACE_MD, 0, tokens.SPACE_MD, 0),
                    expand=True,
                ),
                # Pinned bottom slot only when there is no history to mix
                # ads into; list screens use in-flow slots instead.
                *(
                    [
                        ft.Container(
                            content=pooled_native_ad(
                                "history-pinned", flet_context.page, NATIVE_SMALL
                            ),
                            padding=ft.Padding(
                                tokens.SPACE_MD,
                                tokens.SPACE_XS,
                                tokens.SPACE_MD,
                                tokens.SPACE_SM,
                            ),
                        )
                    ]
                    if not history
                    else []
                ),
            ],
            spacing=0,
            expand=True,
        ),
        gradient=theme.AppStyles.brand_gradient(flet_context.page),
        expand=True,
    )
