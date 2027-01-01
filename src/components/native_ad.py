"""Native ads: mobile only, pooled by slot, alternating medium and small templates.

Flet 1.2's ``flet_ads.NativeAd`` renders a Google native template in the app's
own colors. Ads sit directly in the layout as part of the app - no glass card,
background or border wrapper. Only SMALL and MEDIUM templates exist in
flet-ads 1.2 (there is no LARGE template).
"""

from __future__ import annotations

import logging

import flet as ft
from flet import Control

from core import theme, tokens
from core.theme import AppColors

logger = logging.getLogger(__name__)

NATIVE_SMALL = "small"
NATIVE_MEDIUM = "medium"
_VALID_SIZES = (NATIVE_SMALL, NATIVE_MEDIUM)

# Pool key: (slot, size, light_theme, consent verdict). Including the theme
# means a light/dark switch builds a fresh ad with the right colors instead
# of reusing stale template colors; including consent keeps a pre-verdict ad
# from being reused after UMP changes the answer.
_AD_POOL: dict[tuple[str, str, bool, bool], Control] = {}


def _resolve_page(page: ft.Page | None) -> ft.Page | None:
    if page is not None:
        return page
    try:
        from flet import context

        return context.page
    except Exception:
        return None


def _is_mobile(page: ft.Page | None) -> bool:
    try:
        return bool(page) and not getattr(page, "web", False) and page.platform.is_mobile()
    except Exception:
        return False


def _is_premium() -> bool:
    from core.state import state

    return bool(getattr(state, "is_premium", False))


def _can_request_ads() -> bool:
    from core.state import state

    return bool(getattr(state, "can_request_ads", True))


def _zero() -> Control:
    return ft.Container(width=0, height=0)


def _log_ad_error(e) -> None:
    """Log the structured AdErrorEvent fields (message, code, domain)."""
    message = getattr(e, "message", None) or getattr(e, "data", e)
    logger.warning(
        "NativeAd load error: %s (code=%s domain=%s)",
        message,
        getattr(e, "code", None),
        getattr(e, "domain", None),
    )


def _on_load(_e) -> None:
    logger.debug("NativeAd loaded")


def _on_paid(e) -> None:
    logger.debug(
        "NativeAd paid event: %s %s",
        getattr(e, "value", None),
        getattr(e, "currency_code", "USD"),
    )


def _template_style(fta, size: str, light: bool):
    text = AppColors.LIGHT_TEXT if light else AppColors.DARK_TEXT
    dim = AppColors.LIGHT_TEXT_DIM if light else AppColors.DARK_TEXT_DIM
    bg = AppColors.LIGHT_SURFACE if light else AppColors.DARK_SURFACE
    template_type = (
        fta.NativeAdTemplateType.SMALL
        if size == NATIVE_SMALL
        else fta.NativeAdTemplateType.MEDIUM
    )
    return fta.NativeAdTemplateStyle(
        template_type=template_type,
        bgcolor=bg,
        corner_radius=tokens.RADIUS_LG,
        primary_text_style=fta.NativeAdTemplateTextStyle(
            size=tokens.FONT_LG,
            color=text,
            font_style=fta.NativeAdTemplateFontStyle.BOLD,
        ),
        secondary_text_style=fta.NativeAdTemplateTextStyle(
            size=tokens.FONT_SM,
            color=dim,
            font_style=fta.NativeAdTemplateFontStyle.NORMAL,
        ),
        tertiary_text_style=fta.NativeAdTemplateTextStyle(
            size=tokens.FONT_SM,
            color=dim,
        ),
        call_to_action_text_style=fta.NativeAdTemplateTextStyle(
            size=tokens.FONT_SM,
            color=ft.Colors.WHITE,
            bgcolor=AppColors.PRIMARY,
            font_style=fta.NativeAdTemplateFontStyle.BOLD,
        ),
    )


def _native_unit_id(page: ft.Page | None, unit_id: str | None) -> str:
    if unit_id:
        return unit_id
    from core.state import state

    service = getattr(state, "ad_service", None)
    native_id = getattr(service, "native_id", None)
    if native_id:
        return str(native_id)
    from services.ad_service import AdService

    if AdService.USE_TEST_IDS:
        return AdService.NATIVE_ID_ANDROID_TEST
    return AdService.NATIVE_ID_ANDROID_PROD


def build_native_ad(
    page: ft.Page | None = None,
    *,
    size: str = NATIVE_MEDIUM,
    unit_id: str | None = None,
) -> Control:
    """Build one themed ``NativeAd`` with no glass or card wrapper."""
    size = str(size or NATIVE_MEDIUM).lower()
    if size not in _VALID_SIZES:
        size = NATIVE_MEDIUM

    resolved = _resolve_page(page)
    if not _is_mobile(resolved) or _is_premium() or not _can_request_ads():
        return _zero()

    try:
        import flet_ads as fta
    except Exception as e:
        logger.warning("flet_ads unavailable for NativeAd: %s", e)
        return _zero()

    resolved_unit_id = _native_unit_id(resolved, unit_id)
    if not resolved_unit_id:
        logger.info("NativeAd hidden: native unit ID is not configured")
        return _zero()

    light = not theme.is_dark_mode(resolved)
    try:
        ad = fta.NativeAd(
            unit_id=resolved_unit_id,
            template_style=_template_style(fta, size, light),
            media_aspect_ratio=(
                None
                if size == NATIVE_SMALL
                else fta.NativeAdMediaAspectRatio.LANDSCAPE
            ),
            start_muted=True,
            on_load=_on_load,
            on_error=_log_ad_error,
            on_paid=_on_paid,
        )
    except Exception as e:
        logger.warning("Failed to build NativeAd: %s", e)
        return _zero()

    # Bare ad: no card, background or border of our own; it takes no space
    # until loaded.
    return ft.Row(controls=[ad], alignment=ft.MainAxisAlignment.CENTER)


def pooled_native_ad(
    slot: str,
    page: ft.Page | None = None,
    size: str = NATIVE_MEDIUM,
) -> Control:
    """Return one pooled native ad for a slot (reused across re-renders)."""
    size = str(size or NATIVE_MEDIUM).lower()
    if size not in _VALID_SIZES:
        size = NATIVE_MEDIUM
    resolved = _resolve_page(page)
    if (
        not _is_mobile(resolved)
        or _is_premium()
        or not _can_request_ads()
    ):
        return _zero()
    light = not theme.is_dark_mode(resolved)
    key = (str(slot), size, light, _can_request_ads())
    ad = _AD_POOL.get(key)
    if ad is None:
        ad = build_native_ad(resolved, size=size)
        _AD_POOL[key] = ad
    return ad


def alternating_native_ad(
    slot_prefix: str,
    ad_index: int,
    page: ft.Page | None = None,
) -> Control:
    """Return the next ad in a Medium -> Small alternation (index 0 = Medium)."""
    size = NATIVE_MEDIUM if ad_index % 2 == 0 else NATIVE_SMALL
    return pooled_native_ad(f"{slot_prefix}-{ad_index}", page=page, size=size)


def insert_periodic_ads(
    items: list[Control],
    *,
    slot_prefix: str,
    every: int = 4,
    page: ft.Page | None = None,
) -> list[Control]:
    """Insert alternating native ads between items, never after the last."""
    every = max(int(every or 1), 1)
    out: list[Control] = []
    ad_index = 0
    for index, item in enumerate(items):
        out.append(item)
        if (index + 1) % every == 0 and index != len(items) - 1:
            out.append(alternating_native_ad(slot_prefix, ad_index, page=page))
            ad_index += 1
    return out


def clear_native_ad_pool() -> None:
    """Drop every pooled native ad (theme change / page teardown)."""
    _AD_POOL.clear()
