"""SettingsScreen - all app settings with theme, search rules, backends, etc.

Converted from views/settings/view_builder.py to declarative @ft.component.
During migration, section builders are imported from old views/settings/.
Phase 5 will move these to components/.
"""

from __future__ import annotations

import flet as ft
from flet import Control

from components.app_header import AppHeader
from components.native_ad import (
    AD_FRAME_SECTION,
    NATIVE_MEDIUM,
    NATIVE_SMALL,
    pooled_native_ad,
)
from contexts.controller_ctx import ControllerMethodsCtx
from core import theme
from core.state import state
from core.theme import AppColors
from core.tokens import (
    FONT_LG,
    FONT_XS,
)


@ft.component
def SettingsScreen() -> Control:
    """All app settings: theme, search rules, backends, connection, about."""
    controller = ft.use_context(ControllerMethodsCtx)

    from flet import context as flet_context

    def _get_page():
        return flet_context.page

    # The verdict can change while this screen is open: a purchase lands, a
    # restore succeeds, or reconcile() on resume reports a lapse. KTV Player
    # subscribes the same way (ktv settings_screen.py:523-539). Without this
    # the card is a snapshot from the moment Settings was built, so a user
    # who has just paid is still looking at buy buttons under the success
    # snackbar, and a revoked licence still reads "Premium active".
    _premium_verdict, _set_premium_verdict = ft.use_state(bool(state.is_premium))

    def _sync_premium(e=None):
        _set_premium_verdict(bool(state.is_premium))

    def _watch_premium(e=None):
        service = getattr(
            getattr(_get_page(), "_ddgs_controller", None), "premium", None
        )
        if service is None:
            return None
        service.add_listener(_sync_premium)
        _sync_premium()

        def _cleanup():
            service.remove_listener(_sync_premium)

        return _cleanup

    ft.on_mounted(_watch_premium)
    # Read so the hook holds a live subscription; the card below re-derives
    # every row from `state` when this function re-runs.
    assert _premium_verdict is not None  # noqa: S101 - live-subscription read

    def _set(key: str, val):
        controller.save(key, val)

    def _current_theme():
        page = _get_page()
        if page.theme_mode == ft.ThemeMode.DARK:
            return "dark"
        elif page.theme_mode == ft.ThemeMode.LIGHT:
            return "light"
        return "system"

    async def _change_theme(mode_str: str):
        _set("theme", mode_str)

    def _show_clear_dialog(e):
        async def _do_clear():
            page = _get_page()
            page.pop_dialog()
            state.search_history.clear()
            await controller.save_async("history", [])

        page = _get_page()
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(
                "Clear Search History?",
                font_family="Outfit",
                size=FONT_LG,
                weight=ft.FontWeight.BOLD,
            ),
            content=ft.Text(
                "This will delete all saved search entries. This action is irreversible.",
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

    # ── Import old section builders during migration ──
    from components.settings.sections_about import (
        build_about_section,
        build_logs_section,
        build_storage_section,
    )
    from components.settings.sections_advanced import (
        build_backends_section,
        build_connection_section,
        build_downloads_section,
        build_extraction_section,
        build_performance_section,
    )
    from components.settings.sections_ai import build_ai_section
    from components.settings.sections_general import (
        build_search_rules_section,
        build_theme_section,
    )
    from components.settings.sections_premium import build_premium_section
    from core.build_channel import CHANNEL

    page = _get_page()
    narrow = ft.use_page_size(lambda size: (size.width or 0) < 560)

    # ── Header with KTV/Sherlock live version chip ──
    header = AppHeader(
        page,
        title="Settings",
        subtitle="Preferences & network rules",
        show_back=True,
        on_back=lambda e: controller.navigate_tab(0),
        show_settings=False,
        show_theme=False,
    )

    # ── Sections ──
    # Old section builders use page.run_task() internally, so all callbacks
    # passed to them must be async (coroutine functions).
    async def _set_safe_search(v):
        await controller.save_async("safe_search", v)

    sections = ft.Column(
        [
            build_theme_section(page, _current_theme(), _change_theme),
            # Owner: one Small ad immediately after the appearance section.
            pooled_native_ad(
                "settings-appearance", page, NATIVE_SMALL, frame=AD_FRAME_SECTION
            ),
            build_ai_section(page, controller.save_async, narrow=narrow),
            # Owner: exactly three native ad slots in Settings - after
            # Assistant (before Premium), after search results (before search
            # source), and before About. Sizes alternate Medium, Small, Medium.
            pooled_native_ad(
                "settings-1", page, NATIVE_MEDIUM, frame=AD_FRAME_SECTION
            ),
            # The Play AAB has no premium card at all (KTV Player rule):
            # no purchase surface, nothing to declare, ads stay on. The
            # gate is the stamped channel, decided at build time.
            *(
                []
                if CHANNEL == "play"
                else [build_premium_section(page, narrow=narrow)]
            ),
            build_search_rules_section(
                page,
                controller.save_async,
                _set_safe_search,
            ),
            pooled_native_ad(
                "settings-2", page, NATIVE_SMALL, frame=AD_FRAME_SECTION
            ),
            build_backends_section(page, controller.save_async),
            build_extraction_section(page, controller.save_async),
            build_downloads_section(page, controller.save_async),
            build_connection_section(page, controller.save_async),
            build_performance_section(page, controller.save_async),
            build_logs_section(page),
            build_storage_section(page, _show_clear_dialog),
            pooled_native_ad(
                "settings-3", page, NATIVE_MEDIUM, frame=AD_FRAME_SECTION
            ),
            build_about_section(
                page,
                "https://kiri.ng/privacy",
                "https://kiri.ng/terms",
            ),
            ft.Container(
                content=ft.Text(
                    "Dux Distributed Global Search (DDGS)",
                    size=FONT_XS,
                    text_align=ft.TextAlign.CENTER,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding(0, 12, 0, 24),
            ),
        ],
        spacing=16,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )

    return ft.Container(
        content=ft.Column(
            [header, ft.Container(content=sections, padding=16, expand=True)],
            spacing=0,
            expand=True,
        ),
        gradient=theme.AppStyles.brand_gradient(page),
        expand=True,
    )
