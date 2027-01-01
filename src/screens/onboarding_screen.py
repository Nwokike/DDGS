"""OnboardingScreen - first-launch 3-slide introduction to DDGS.

House onboarding pattern shared with Sherlock, Colab and Proot: brand hero,
feature and step rows, swipe/tap navigation, animated dots, a bottom
Back/dots/CTA bar, and a passive legal note on the last slide. No checkbox:
continuing implies acceptance, with Privacy Policy and Terms links available
on the final slide and again in Settings > About.
"""

from __future__ import annotations

import flet as ft
from flet import Control

from contexts.app_state_ctx import AppStateCtx
from contexts.controller_ctx import ControllerMethodsCtx
from core import theme, tokens
from core.theme import AppColors

_PRIVACY_URL = "https://kiri.ng/privacy"
_TERMS_URL = "https://kiri.ng/terms"

_SLIDES = [
    {
        "kind": "brand",
        "title": "DDGS",
        "subtitle": "Dux Distributed Global Search",
        "features": [
            (
                ft.Icons.SHIELD_ROUNDED,
                "Private Web Search",
                "Search DuckDuckGo, Yahoo, Startpage, Wikipedia and more without an account or tracking.",
            ),
            (
                ft.Icons.TRAVEL_EXPLORE_ROUNDED,
                "Every Result Type",
                "Web, images, videos, news, books or a full page fetch in one place.",
            ),
            (
                ft.Icons.PHONE_ANDROID_ROUNDED,
                "Your Device, Your Data",
                "History, settings and downloads stay on your device.",
            ),
        ],
    },
    {
        "kind": "steps",
        "icon": ft.Icons.ROCKET_LAUNCH_ROUNDED,
        "title": "How It Works",
        "subtitle": "Search first, then open, save or let the Assistant act.",
        "steps": [
            (
                "1",
                "Choose a search type",
                "Pick Web, Images, Videos, News, Books or Extract and enter a query or link.",
            ),
            (
                "2",
                "Read or fetch",
                "Open results in the reader, switch formats, or paste any URL to extract it.",
            ),
            (
                "3",
                "Save or ask",
                "Download media, save pages, or turn on Assistant to search and read for you.",
            ),
        ],
        "note": (
            "Tip: Assistant is optional. Turn it on in Settings and use it when "
            "you want an agent to search, read and download for you."
        ),
    },
    {
        "kind": "privacy",
        "icon": ft.Icons.VERIFIED_USER_ROUNDED,
        "title": "Private by Design",
        "subtitle": "No sign-up, no profile, no server-side history.",
        "features": [
            (
                ft.Icons.AUTO_AWESOME_ROUNDED,
                "Ask Assistant",
                "An agent that searches pages, reads results and downloads files for you.",
            ),
            (
                ft.Icons.LOCK_ROUNDED,
                "No Account, Ever",
                "No sign-up, no profile and no history stored on a server.",
            ),
            (
                ft.Icons.TUNE_ROUNDED,
                "You Are in Control",
                "Manage ads, history, downloads and settings whenever you want.",
            ),
        ],
        "note": (
            "Manual search stays free. Assistant queries use the in-app Kiri "
            "router with no training on your data."
        ),
    },
]


def _feature_row(icon: ft.IconData, title: str, subtitle: str) -> ft.Control:
    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Container(
                    content=ft.Icon(icon, size=tokens.ICON_LG, color=AppColors.PRIMARY),
                    width=44,
                    height=44,
                    border_radius=tokens.RADIUS_MD,
                    bgcolor=ft.Colors.with_opacity(0.12, AppColors.PRIMARY),
                    alignment=ft.Alignment.CENTER,
                ),
                ft.Column(
                    controls=[
                        ft.Text(
                            title,
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.W_600,
                            font_family="Outfit",
                        ),
                        ft.Text(
                            subtitle,
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family="Outfit",
                            style=ft.TextStyle(height=1.35),
                        ),
                    ],
                    spacing=tokens.SPACE_XXS,
                    expand=True,
                ),
            ],
            spacing=tokens.SPACE_MD,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(0, tokens.SPACE_XS, 0, tokens.SPACE_XS),
    )


def _step_row(number: str, title: str, subtitle: str) -> ft.Control:
    return ft.Row(
        controls=[
            ft.Container(
                content=ft.Text(
                    number,
                    size=tokens.FONT_SM,
                    weight=ft.FontWeight.BOLD,
                    color=ft.Colors.WHITE,
                ),
                width=32,
                height=32,
                border_radius=tokens.RADIUS_PILL,
                bgcolor=AppColors.PRIMARY,
                alignment=ft.Alignment.CENTER,
            ),
            ft.Column(
                controls=[
                    ft.Text(
                        title,
                        size=tokens.FONT_MD,
                        weight=ft.FontWeight.W_600,
                        font_family="Outfit",
                    ),
                    ft.Text(
                        subtitle,
                        size=tokens.FONT_XS,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                        font_family="Outfit",
                        style=ft.TextStyle(height=1.35),
                    ),
                ],
                spacing=tokens.SPACE_XXS,
                expand=True,
            ),
        ],
        spacing=tokens.SPACE_MD,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def _notice_card(text: str) -> ft.Control:
    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Icon(
                    ft.Icons.INFO_OUTLINE_ROUNDED,
                    size=tokens.ICON_SM,
                    color=AppColors.PRIMARY,
                ),
                ft.Text(
                    text,
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    font_family="Outfit",
                    style=ft.TextStyle(height=1.35),
                    expand=True,
                ),
            ],
            spacing=tokens.SPACE_SM,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
        padding=ft.Padding(
            tokens.SPACE_MD,
            tokens.SPACE_SM,
            tokens.SPACE_MD,
            tokens.SPACE_SM,
        ),
        border_radius=tokens.RADIUS_MD,
        bgcolor=ft.Colors.with_opacity(0.06, AppColors.PRIMARY),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.12, AppColors.PRIMARY)),
    )


def _brand_header(title: str, subtitle: str) -> ft.Control:
    return ft.Column(
        controls=[
            ft.Container(
                content=ft.Image(
                    src="icon.png",
                    width=88,
                    height=88,
                    fit=ft.BoxFit.CONTAIN,
                ),
                width=116,
                height=116,
                border_radius=58,
                bgcolor=ft.Colors.with_opacity(0.08, AppColors.PRIMARY),
                alignment=ft.Alignment.CENTER,
            ),
            ft.Text(
                title,
                size=tokens.FONT_XXXL,
                weight=ft.FontWeight.BOLD,
                text_align=ft.TextAlign.CENTER,
                font_family="Outfit",
            ),
            ft.Text(
                subtitle,
                size=tokens.FONT_SM,
                color=ft.Colors.ON_SURFACE_VARIANT,
                text_align=ft.TextAlign.CENTER,
                font_family="Outfit",
            ),
        ],
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=tokens.SPACE_SM,
    )


def _slide_header(icon: ft.IconData, title: str, subtitle: str) -> ft.Control:
    return ft.Column(
        controls=[
            ft.Container(
                content=ft.Icon(icon, size=tokens.ICON_XL, color=AppColors.PRIMARY),
                width=64,
                height=64,
                border_radius=32,
                bgcolor=ft.Colors.with_opacity(0.12, AppColors.PRIMARY),
                alignment=ft.Alignment.CENTER,
            ),
            ft.Text(
                title,
                size=tokens.FONT_XXL,
                weight=ft.FontWeight.W_700,
                text_align=ft.TextAlign.CENTER,
                font_family="Outfit",
            ),
            ft.Text(
                subtitle,
                size=tokens.FONT_SM,
                color=ft.Colors.ON_SURFACE_VARIANT,
                text_align=ft.TextAlign.CENTER,
                font_family="Outfit",
                style=ft.TextStyle(height=1.35),
            ),
        ],
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=tokens.SPACE_SM,
    )


def _build_slide(slide: dict) -> ft.Column:
    if slide["kind"] == "brand":
        body: list[ft.Control] = [
            _brand_header(slide["title"], slide["subtitle"]),
            ft.Container(height=tokens.SPACE_MD),
            *[
                _feature_row(icon, title, subtitle)
                for icon, title, subtitle in slide["features"]
            ],
        ]
    elif slide["kind"] == "steps":
        body = [
            _slide_header(slide["icon"], slide["title"], slide["subtitle"]),
            ft.Container(height=tokens.SPACE_MD),
            *[
                _step_row(num, title, subtitle)
                for num, title, subtitle in slide["steps"]
            ],
            ft.Container(height=tokens.SPACE_SM),
            _notice_card(slide["note"]),
        ]
    else:
        body = [
            _slide_header(slide["icon"], slide["title"], slide["subtitle"]),
            ft.Container(height=tokens.SPACE_MD),
            *[
                _feature_row(icon, title, subtitle)
                for icon, title, subtitle in slide["features"]
            ],
            ft.Container(height=tokens.SPACE_SM),
            _notice_card(slide["note"]),
        ]
    return ft.Column(
        controls=body,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=tokens.SPACE_SM,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )


def _legal_note(visible: bool) -> ft.Control:
    link_style = ft.TextStyle(
        size=tokens.FONT_XS,
        color=AppColors.PRIMARY,
        weight=ft.FontWeight.W_600,
        font_family="Outfit",
        decoration=ft.TextDecoration.UNDERLINE,
    )
    return ft.Text(
        spans=[
            ft.TextSpan("By continuing, you agree to the "),
            ft.TextSpan("Privacy Policy", style=link_style, url=_PRIVACY_URL),
            ft.TextSpan(" and "),
            ft.TextSpan("Terms of Service", style=link_style, url=_TERMS_URL),
            ft.TextSpan("."),
        ],
        size=tokens.FONT_XS,
        color=ft.Colors.ON_SURFACE_VARIANT,
        font_family="Outfit",
        text_align=ft.TextAlign.CENTER,
        visible=visible,
    )


@ft.component
def OnboardingScreen() -> Control:
    """Swipeable 3-slide onboarding, self-contained and responsive."""
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)

    from flet import context as flet_context

    page = flet_context.page
    slide_index, set_slide_index = ft.use_state(0)

    side_pad = ft.use_page_size(
        lambda size: max(24, int(((size.width or 400) - 600) / 2))
    )

    is_last = slide_index == len(_SLIDES) - 1

    async def _finish():
        await controller.save_async("onboarding_done", True)
        state.has_accepted_terms = True

    def _on_next(e=None):
        if is_last:
            page.run_task(_finish)
        else:
            set_slide_index(slide_index + 1)

    def _on_back(e=None):
        if slide_index > 0:
            set_slide_index(slide_index - 1)

    def _on_skip(e=None):
        page.run_task(_finish)

    def _on_swipe(e: ft.DragEndEvent):
        velocity = e.primary_velocity
        if velocity is None:
            return
        if velocity < -200 and slide_index < len(_SLIDES) - 1:
            set_slide_index(slide_index + 1)
        elif velocity > 200 and slide_index > 0:
            set_slide_index(slide_index - 1)

    dots = []
    for idx in range(len(_SLIDES)):
        active = idx == slide_index
        dots.append(
            ft.GestureDetector(
                on_tap=lambda e, i=idx: set_slide_index(i),
                content=ft.Container(
                    width=22 if active else 8,
                    height=8,
                    border_radius=4,
                    bgcolor=AppColors.PRIMARY
                    if active
                    else ft.Colors.with_opacity(0.25, ft.Colors.ON_SURFACE),
                    animate=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
                ),
            )
        )

    top_bar = ft.Container(
        padding=ft.Padding(
            tokens.SPACE_MD, tokens.SPACE_XS, tokens.SPACE_MD, tokens.SPACE_XS
        ),
        content=ft.Row(
            controls=[
                ft.Container(expand=True),
                ft.TextButton(
                    "Skip",
                    visible=not is_last,
                    on_click=_on_skip,
                    style=ft.ButtonStyle(color=ft.Colors.ON_SURFACE_VARIANT),
                ),
            ],
        ),
    )

    slide_area = ft.Container(
        expand=True,
        padding=ft.Padding(side_pad, 0, side_pad, 0),
        content=ft.GestureDetector(
            on_horizontal_drag_end=_on_swipe,
            expand=True,
            content=_build_slide(_SLIDES[slide_index]),
        ),
    )

    bottom_bar = ft.Container(
        padding=ft.Padding(
            tokens.SPACE_LG, tokens.SPACE_XS, tokens.SPACE_LG, tokens.SPACE_LG
        ),
        content=ft.Column(
            controls=[
                _legal_note(is_last),
                ft.Row(
                    controls=[
                        ft.Container(
                            width=96,
                            alignment=ft.Alignment.CENTER_LEFT,
                            content=ft.TextButton(
                                "Back",
                                visible=slide_index > 0,
                                on_click=_on_back,
                                style=ft.ButtonStyle(
                                    color=ft.Colors.ON_SURFACE_VARIANT
                                ),
                            ),
                        ),
                        ft.Row(controls=dots, spacing=tokens.SPACE_SM),
                        ft.FilledButton(
                            content=ft.Text(
                                "Get Started" if is_last else "Next",
                                size=tokens.FONT_MD,
                                weight=ft.FontWeight.W_600,
                                font_family="Outfit",
                                color=ft.Colors.WHITE,
                            ),
                            icon=ft.Icons.CHECK_ROUNDED
                            if is_last
                            else ft.Icons.ARROW_FORWARD_ROUNDED,
                            on_click=_on_next,
                            width=160,
                            height=46,
                            style=ft.ButtonStyle(
                                bgcolor=AppColors.PRIMARY,
                                color=ft.Colors.WHITE,
                                shape=ft.RoundedRectangleBorder(
                                    radius=tokens.RADIUS_PILL
                                ),
                            ),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=tokens.SPACE_SM,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    return ft.Container(
        expand=True,
        gradient=theme.AppStyles.brand_gradient(page),
        content=ft.Column(
            controls=[top_bar, slide_area, bottom_bar],
            expand=True,
            spacing=0,
        ),
    )
