"""Assistant model picker - a live pill and menu over the router's models.

Every startup circumstance gets its own honest label, so an empty
list during discovery reads as "still starting" rather than as a
broken app.

The label logic lives in `model_picker_state()` and is shared by the chat
header pill and the Settings row, so the two can never disagree about what
the router is doing.

List order: `auto` first, then the rest by the router's own latency, each
with its live rate hint. Nothing is hardcoded; the default is `auto`.
"""

from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from core import tokens
from core.state import state
from core.theme import AppColors

_CHAT = ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED
_DIALOG_TITLE = "Assistant model"
# One refresh at a time; re-entering the picker while a refresh runs used
# to stack dialogs.
_reloading = {"active": False}


@dataclass(frozen=True)
class PickerState:
    """What the picker should show right now."""

    label: str
    discovering: bool
    selected: str
    active: bool
    models: tuple[dict, ...]
    message: str = ""
    action: str = ""


def model_picker_state() -> PickerState:
    """Derive the picker's label, models and empty-state copy from state.

    Two resting states (research): the chosen model's name, or "Offline".
    "Starting router..." and "Loading models..." are the only transients.
    The chosen name only counts once it is actually present in the catalog
    we hold, so a saved preference can never outlive the router itself.
    """
    from services import ai_service

    # Only active high/medium-availability models are ever offered; the
    # catalog itself holds the rest, but the picker and the fallback
    # pool agree on this set, so switching models never proposes a
    # flaky tier the turn would refuse to use.
    catalog = [m for m in ai_service.snapshot_models() if m.get("id") == "auto"]
    catalog.extend(
        m
        for m in ai_service.snapshot_models()
        if m.get("id") != "auto" and (m.get("tier") or "low") in ("high", "medium")
    )
    models = tuple(catalog)
    selected = state.ai_model
    status = getattr(state, "ai_router_status", "starting") or "starting"
    fetched = bool(getattr(ai_service, "_catalog_fetched_at", 0.0))
    # Spin only while we are genuinely still finding out. Once a fetch has
    # completed, an empty list is a real answer, not a wait.
    discovering = status in ("starting", "ready") and not models and not fetched

    current = next(
        (m for m in models if str(m.get("id") or "").lower() == str(selected or "").lower()),
        None,
    )
    if current is None and models:
        serving = ai_service.serving_model()
        if serving:
            current = next(
                (m for m in models if str(m.get("id") or "").lower() == serving.lower()),
                None,
            )

    # A stopped or unavailable router outranks a stale catalog: the catalog
    # is only a snapshot, so once the router is down the pill must not keep
    # showing a model name forever.
    if status in ("stopped", "unavailable"):
        label = "Offline"
    elif current is not None:
        label = "Auto" if str(current.get("id")).lower() == "auto" else str(current["id"])
        discovering = False
    elif status == "starting":
        label = "Starting router..."
    elif fetched:
        label = "Offline"
    else:
        label = "Loading models..."

    message = action = ""
    if status == "stopped":
        message, action = "The local model router stopped.", "Start router"
    elif status == "unavailable":
        message, action = (
            "No local model router is running. Replies wait for it.",
            "Start router",
        )
    elif not models:
        if discovering:
            message, action = "Looking for available models...", ""
        elif status == "stopped":
            message, action = "The local model router stopped.", "Start router"
        elif status == "unavailable":
            message, action = (
                "No local model router is running. Replies wait for it.",
                "Start router",
            )
        else:
            message, action = "No models reported by the router.", "Refresh"

    return PickerState(
        label=label,
        discovering=discovering,
        selected=selected,
        # True only when the saved choice is in the catalog we actually
        # hold, so the pill does not claim a model it cannot see.
        active=current is not None,
        models=models,
        message=message,
        action=action,
    )


def _pill_state(ps: PickerState) -> tuple[str, ft.Control | None]:
    """Pill label + leading icon/spinner."""
    if ps.active:
        icon = ft.Icon(
            _CHAT if ps.selected == "auto" else ft.Icons.MEMORY_ROUNDED,
            size=tokens.ICON_SM,
            color=AppColors.PRIMARY,
        )
        return ps.label, icon
    if ps.discovering:
        return ps.label, ft.ProgressRing(width=12, height=12, stroke_width=2)
    icon = ft.Icon(
        ft.Icons.CLOUD_OFF_ROUNDED
        if ps.action == "Start router"
        else ft.Icons.MEMORY_ROUNDED,
        size=tokens.ICON_SM,
        color=ft.Colors.ON_SURFACE_VARIANT,
    )
    return ps.label, icon


def build_model_pill(
    page: ft.Page,
    *,
    on_pick=None,
    on_open=None,
) -> ft.Control:
    """The chat-header model dropdown. Label reflects live state."""
    ps = model_picker_state()
    label, icon = _pill_state(ps)

    pill_color = AppColors.PRIMARY if ps.active else ft.Colors.ON_SURFACE_VARIANT
    if ps.label == "Offline":
        pill_color = AppColors.ERROR

    content = ft.Container(
        content=ft.Row(
            [
                *([icon] if icon is not None else []),
                ft.Text(
                    label,
                    size=tokens.FONT_XS,
                    weight=ft.FontWeight.W_600,
                    color=pill_color,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Icon(
                    ft.Icons.EXPAND_MORE_ROUNDED,
                    size=12,
                    color=pill_color,
                ),
            ],
            spacing=2,
            tight=True,
        ),
        padding=ft.Padding(7, 3, 7, 3),
        border_radius=tokens.RADIUS_PILL,
        bgcolor=ft.Colors.with_opacity(0.1 if ps.active else 0.06, pill_color),
        ink=True,
        tooltip=label or "Assistant model",
    )

    if on_open is not None:
        content.on_click = lambda e: on_open()
        return content

    def _handle_pick(model_id: str):
        if on_pick is not None:
            on_pick(model_id)
        else:
            async def _default_save():
                state.ai_model = model_id
                ctrl = getattr(page, "_ddgs_controller", None)
                if ctrl and ctrl.storage:
                    await ctrl.storage.set("ai_model", model_id)
                session = getattr(page, "_chat_session", None)
                if session and hasattr(session, "refresh_model_chip"):
                    session.refresh_model_chip()

            page.run_task(_default_save)

    items: list[ft.PopupMenuItem] = []
    for m in ps.models:
        mid = str(m.get("id") or "")
        selected = mid.lower() == str(ps.selected or "").lower()
        hint = m.get("hint") or ""
        tier = m.get("tier") or ""
        caption = " · ".join(p for p in (f"{tier} tier" if tier else "", hint) if p)
        items.append(
            ft.PopupMenuItem(
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.MEMORY_ROUNDED,
                            size=tokens.ICON_SM,
                            color=AppColors.PRIMARY if selected else ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        ft.Column(
                            [
                                ft.Text(
                                    mid,
                                    size=tokens.FONT_SM,
                                    weight=ft.FontWeight.W_600 if selected else ft.FontWeight.W_400,
                                    color=ft.Colors.ON_SURFACE,
                                    no_wrap=True,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                *(
                                    [
                                        ft.Text(
                                            caption,
                                            size=tokens.FONT_XS,
                                            color=ft.Colors.ON_SURFACE_VARIANT,
                                            no_wrap=True,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                        )
                                    ]
                                    if caption
                                    else []
                                ),
                            ],
                            spacing=0,
                            expand=True,
                            tight=True,
                        ),
                        *(
                            [
                                ft.Icon(
                                    ft.Icons.CHECK_ROUNDED,
                                    size=tokens.ICON_SM,
                                    color=AppColors.PRIMARY,
                                )
                            ]
                            if selected
                            else []
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                on_click=lambda e, m_id=mid: _handle_pick(m_id),
            )
        )

    if not items:
        async def _start(e=None):
            from services import ai_service
            await ai_service.ensure_router(verify=True)
            await ai_service.refresh_catalog()
            session = getattr(page, "_chat_session", None)
            if session and hasattr(session, "refresh_model_chip"):
                session.refresh_model_chip()

        async def _refresh(e=None):
            from services import ai_service
            await ai_service.refresh_catalog()
            session = getattr(page, "_chat_session", None)
            if session and hasattr(session, "refresh_model_chip"):
                session.refresh_model_chip()

        runner = _start if ps.action == "Start router" else _refresh
        items.append(
            ft.PopupMenuItem(
                content=ft.Column(
                    [
                        ft.Text(
                            ps.message or "No models reported by router.",
                            size=tokens.FONT_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        ft.Text(
                            ps.action or "Refresh",
                            size=tokens.FONT_XS,
                            weight=ft.FontWeight.W_600,
                            color=AppColors.PRIMARY,
                        ),
                    ],
                    spacing=0,
                    tight=True,
                ),
                on_click=lambda e: page.run_task(runner),
            )
        )
    else:
        async def _refresh_menu(e=None):
            from services import ai_service
            await ai_service.refresh_catalog()
            session = getattr(page, "_chat_session", None)
            if session and hasattr(session, "refresh_model_chip"):
                session.refresh_model_chip()

        items.append(ft.PopupMenuItem(content=ft.Divider(height=1, thickness=1)))
        items.append(
            ft.PopupMenuItem(
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.REFRESH_ROUNDED,
                            size=tokens.ICON_SM,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        ft.Text(
                            "Refresh models",
                            size=tokens.FONT_XS,
                            weight=ft.FontWeight.W_600,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                    ],
                    spacing=0,
                    tight=True,
                ),
                on_click=lambda e: page.run_task(_refresh_menu),
            )
        )

    return ft.PopupMenuButton(
        content=content,
        items=items,
        menu_position=ft.PopupMenuPosition.UNDER,
        tooltip=label or "Assistant model",
    )


def model_status_subtitle() -> str:
    """One line for the Settings row, under the model name."""
    from services import ai_service

    ps = model_picker_state()
    if ps.active:
        return ai_service.model_hint(ps.selected) or "Active at last fetch"
    if ps.message:
        return ps.message
    return "No model selected"


def show_model_picker(page: ft.Page) -> None:
    """Open the full picker dialog with a live, filterable model list."""

    ctrl = getattr(page, "_ddgs_controller", None)
    ps = model_picker_state()

    if not ps.models or ps.action:
        # Either nothing to list, or the router is down while a stale
        # catalog still exists. In both cases say what is happening and
        # offer the action that helps, rather than presenting a list of
        # models the current state cannot honour.
        async def _load_and_show() -> None:
            from services import ai_service as _ai

            if _reloading["active"]:
                # One refresh at a time: re-entering used to stack dialogs
                # when the router stayed down.
                return
            _reloading["active"] = True
            try:
                if ps.action == "Start router":
                    await _ai.ensure_router(verify=True)
                await _ai.refresh_catalog()
            finally:
                _reloading["active"] = False
            show_model_picker(page)

        _show_empty_dialog(page, ps, _load_and_show)
        return

    filter_box = {"q": ""}
    list_col = ft.Column([], spacing=2, scroll=ft.ScrollMode.AUTO, tight=True)

    def _fit() -> None:
        list_col.height = min(400, max(56, 52 * len(list_col.controls) + 8))

    def _rows() -> list[ft.Control]:
        out: list[ft.Control] = []
        for entry in ps.models:
            model_id = str(entry.get("id") or "")
            if not model_id:
                continue
            if filter_box["q"] and filter_box["q"] not in model_id.lower():
                continue
            selected = state.ai_model == model_id
            out.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(
                                _CHAT
                                if model_id == "auto"
                                else ft.Icons.MEMORY_ROUNDED,
                                size=tokens.ICON_SM,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        "Auto" if model_id == "auto" else model_id,
                                        size=tokens.FONT_SM,
                                        weight=ft.FontWeight.W_500,
                                        color=ft.Colors.ON_SURFACE,
                                    ),
                                    ft.Text(
                                        entry.get("hint", ""),
                                        size=tokens.FONT_XS,
                                        color=ft.Colors.ON_SURFACE_VARIANT,
                                        max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                                expand=True,
                                spacing=0,
                            ),
                            *(
                                [
                                    ft.Icon(
                                        ft.Icons.CHECK_ROUNDED,
                                        size=tokens.ICON_SM,
                                        color=AppColors.PRIMARY,
                                    )
                                ]
                                if selected
                                else []
                            ),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding(8, 6, 8, 6),
                    ink=True,
                    border_radius=tokens.RADIUS_SM,
                    on_click=lambda e, mid=model_id: _select(page, ctrl, mid),
                )
            )
        if filter_box["q"] and not out:
            out.append(
                ft.Container(
                    content=ft.Text(
                        f"No models match \"{filter_box['q']}\"",
                        size=tokens.FONT_XS,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                    ),
                    padding=ft.Padding(8, 12, 8, 12),
                )
            )
        return out

    def _apply_filter(e=None) -> None:
        filter_box["q"] = (e.control.value or "").lower() if e is not None else ""
        list_col.controls = _rows()
        _fit()
        try:
            page.update()
        except Exception:
            pass

    list_col.controls = _rows()
    _fit()

    search = ft.SearchBar(
        bar_hint_text="Filter models",
        text_input_action=ft.TextInputAction.SEARCH,
        on_change=_apply_filter,
    )

    async def _blur_search():
        try:
            await search.blur()
        except Exception:
            pass

    search.on_submit = lambda e: page.run_task(_blur_search)

    dlg = ft.AlertDialog(
        title=ft.Text(_DIALOG_TITLE, font_family="Outfit"),
        content=ft.Container(
            content=ft.Column([search, list_col], spacing=6, tight=True),
            width=360,
        ),
        scrollable=True,
        actions=[
            ft.TextButton(
                "Close",
                on_click=lambda e: page.pop_dialog(),
            ),
        ],
    )
    page.show_dialog(dlg)


def _show_empty_dialog(page: ft.Page, ps: PickerState, on_action) -> None:
    """Dialog for the no-models-yet case: status + the action that helps."""
    controls: list[ft.Control] = [
        ft.Row(
            [
                ft.Icon(
                    ft.Icons.CLOUD_OFF_ROUNDED
                    if ps.action == "Start router"
                    else ft.Icons.MEMORY_ROUNDED,
                    size=20,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
                ft.Text(
                    ps.message,
                    size=tokens.FONT_SM,
                    color=ft.Colors.ON_SURFACE,
                    expand=True,
                ),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    ]
    actions: list[ft.Control] = []
    if ps.action:
        actions.append(
            ft.FilledButton(
                ps.action,
                on_click=lambda e: _dismiss_then(page, on_action),
                style=ft.ButtonStyle(bgcolor=AppColors.PRIMARY, color=ft.Colors.WHITE),
            )
        )
    actions.append(ft.TextButton("Close", on_click=lambda e: page.pop_dialog()))

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text(_DIALOG_TITLE, font_family="Outfit"),
            content=ft.Container(
                content=ft.Column(controls, spacing=8, tight=True), width=320
            ),
            actions=actions,
        )
    )


def _dismiss_then(page: ft.Page, action) -> None:
    try:
        page.pop_dialog()
    except Exception:
        pass
    try:
        page.run_task(action)
    except Exception:
        # `action` is an async coroutine function. Calling it here would
        # only build a coroutine nobody awaits, so the user would see a
        # "coroutine was never awaited" warning and nothing would happen.
        # The button is simply inert when the page cannot schedule work.
        import logging

        logging.getLogger(__name__).warning(
            "could not schedule %r: the page refused the task", action
        )


def _select(page: ft.Page, ctrl, model_id: str) -> None:
    try:
        page.pop_dialog()
    except Exception:
        pass
    # Apply locally first so the checkmark, the Settings row and the chat
    # chip all reflect the choice on this tap, then persist in the
    # background. ctrl.save() also sets state, but only after the storage
    # write, which left the UI looking unchanged.
    state.ai_model = model_id
    if ctrl:
        ctrl.save("ai_model", model_id)
    # The chat view is imperative, not a state subscriber: without this
    # the header pill only caught up on the next render (the owner had to
    # press New chat to see the model change).
    session = getattr(page, "_chat_session", None)
    refresh = getattr(session, "refresh_model_chip", None)
    if callable(refresh):
        try:
            refresh()
        except Exception:
            pass
