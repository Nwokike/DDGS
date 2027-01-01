"""Always-check updates: start, resume and reconnect trigger the update feed."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import flet as ft

from app_controller import AppController
from core.state import state


class _FakePage:
    def __init__(self) -> None:
        self.tasks: list[tuple] = []

    def run_task(self, handler, *args, **kwargs):
        self.tasks.append((handler, args, kwargs))


class _FakeConnectivity:
    def __init__(self, types):
        self._types = types

    async def get_connectivity(self):
        return self._types


class _FakePremium:
    async def reconcile_if_due(self) -> None:
        return None


def _controller():
    page = _FakePage()
    controller = AppController(page)
    controller._background = False
    controller._router_wakeup = asyncio.Event()
    controller.connectivity = _FakeConnectivity([ft.ConnectivityType.WIFI])
    controller.premium = _FakePremium()
    return controller, page


def _scheduled(page, handler) -> bool:
    return any(fn == handler for fn, _args, _kwargs in page.tasks)


def test_resume_schedules_update_check():
    controller, page = _controller()
    saved = state.is_online
    try:
        state.is_online = True
        asyncio.run(
            controller._on_lifecycle_change(
                SimpleNamespace(state=ft.AppLifecycleState.RESUME)
            )
        )
        assert _scheduled(page, controller.check_for_updates)
    finally:
        state.is_online = saved


def test_show_schedules_update_check():
    controller, page = _controller()
    saved = state.is_online
    try:
        state.is_online = True
        asyncio.run(
            controller._on_lifecycle_change(
                SimpleNamespace(state=ft.AppLifecycleState.SHOW)
            )
        )
        assert _scheduled(page, controller.check_for_updates)
    finally:
        state.is_online = saved


def test_background_pause_does_not_schedule_update_check():
    controller, page = _controller()
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.PAUSE)
        )
    )
    assert not _scheduled(page, controller.check_for_updates)


def test_inactive_does_not_schedule_update_check():
    controller, page = _controller()
    saved = state.is_online
    try:
        state.is_online = True
        asyncio.run(
            controller._on_lifecycle_change(
                SimpleNamespace(state=ft.AppLifecycleState.INACTIVE)
            )
        )
        assert not _scheduled(page, controller.check_for_updates)
    finally:
        state.is_online = saved


def test_connectivity_restore_schedules_update_check():
    controller, page = _controller()
    saved = state.is_online
    try:
        state.is_online = False
        controller._on_connectivity_change(
            SimpleNamespace(connectivity=[ft.ConnectivityType.WIFI])
        )
        assert state.is_online is True
        assert _scheduled(page, controller.check_for_updates)
    finally:
        state.is_online = saved


def test_connectivity_loss_does_not_schedule_update_check():
    controller, page = _controller()
    saved = state.is_online
    try:
        state.is_online = True
        controller._on_connectivity_change(
            SimpleNamespace(connectivity=[ft.ConnectivityType.NONE])
        )
        assert state.is_online is False
        assert not _scheduled(page, controller.check_for_updates)
    finally:
        state.is_online = saved
