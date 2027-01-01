"""Flet API verification against the INSTALLED flet in .venv.

Two bugs escaped construction tests and only exploded in Dart:

- ``SafeArea(top=True)``: ``top`` binds through the MRO to
  ``LayoutControl.top`` (a Number / double? on the Dart side), so a bool
  value crashed every Assistant open with "type 'bool' is not a subtype
  of type 'double?'" (owner-reproduced on desktop). SafeArea's own field
  is ``avoid_intrusions_top``, default True.
- ``ft.Colors.WARNING``: the constant does not exist in flet 1.0.1 (the
  name is ORANGE), so ``ui.notice(level="warning")`` raised AttributeError.

Both classes are now swept: every ft.<Enum>.TOKEN referenced in src/
must exist on the installed class, and every CONSTRUCTED control tree
may never carry a bool on a field whose declared type does not allow
bool (Python accepts it because bool subclasses int; Dart does not).
"""

from __future__ import annotations

import asyncio
import re
import sys
import types
import typing
from pathlib import Path

import flet as ft

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_ENUMS = (
    "Colors",
    "Icons",
    "ScrollMode",
    "PagePlatform",
    "MainAxisAlignment",
    "CrossAxisAlignment",
    "TextAlign",
    "FontWeight",
    "Brightness",
    "BorderStyle",
)


def test_every_referenced_flet_enum_token_exists():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for cls in _ENUMS:
            for name in sorted(set(re.findall(rf"ft\.{cls}\.([A-Za-z0-9_]+)", text))):
                if not hasattr(getattr(ft, cls), name):
                    offenders.append(f"{path.name}: ft.{cls}.{name}")
    assert not offenders, f"missing flet enum tokens: {offenders}"


def test_safearea_never_gets_the_layout_top_kwarg():
    """SafeArea(top=...) would land on LayoutControl.top: Number (double?).
    The real field, avoid_intrusions_top, already defaults to True."""
    source = (SRC / "screens" / "chat_screen.py").read_text(encoding="utf-8")
    assert "ft.SafeArea(" in source, "the chat view keeps its SafeArea"
    assert re.search(r"ft\.SafeArea\(\s*top=", source) is None, (
        "SafeArea(top=) binds to LayoutControl.top (Number): bool there "
        "crashes Dart with 'bool is not a subtype of double?'"
    )


# ── bool-on-Number sweep over constructed trees ──────────────────────────

_HINTS: dict[type, dict] = {}


def _hints(cls: type) -> dict:
    if cls not in _HINTS:
        try:
            _HINTS[cls] = typing.get_type_hints(cls)
        except Exception:
            _HINTS[cls] = {}
    return _HINTS[cls]


def _allows_bool(ann: object) -> bool:
    stack = [ann]
    while stack:
        a = stack.pop()
        if a is bool or a is typing.Any:
            return True
        if "bool" in str(a):  # exotic aliases, Annotated[bool | int, ...]
            return True
        origin = typing.get_origin(a)
        if origin is typing.Union or isinstance(a, types.UnionType):
            stack.extend(typing.get_args(a))
    return False


def _iter_controls(root):
    seen: set[int] = set()
    stack = [root]
    while stack:
        ctrl = stack.pop()
        if not isinstance(ctrl, ft.Control) or id(ctrl) in seen:
            continue
        seen.add(id(ctrl))
        yield ctrl
        for name in dir(ctrl):
            if name.startswith("_"):
                continue
            try:
                value = getattr(ctrl, name)
            except Exception:
                value = None
            if isinstance(value, ft.Control):
                stack.append(value)
            elif isinstance(value, (list, tuple)):
                stack.extend(v for v in value if isinstance(v, ft.Control))


def _assert_no_bool_on_number(root) -> None:
    offenders = []
    for ctrl in _iter_controls(root):
        for name, ann in _hints(type(ctrl)).items():
            try:
                value = getattr(ctrl, name)
            except Exception:
                value = None
            if type(value) is bool and not _allows_bool(ann):
                offenders.append(
                    f"{type(ctrl).__name__}.{name}=True on declared type {ann}"
                )
    assert not offenders, f"bool landed on a Number prop: {offenders}"


def _chat_stub(platform=ft.PagePlatform.ANDROID):
    from screens.chat_screen import ChatSession

    class Controller:
        billing = None
        storage = None

        async def _grant_premium_benefits(self, *, first_time=False):
            return False

        async def _sync_premium_storage(self):
            pass

        async def verify_purchases(self):
            pass

    class Page:
        width = 393
        height = 852
        theme_mode = ft.ThemeMode.DARK

        def __init__(self):
            self.dialogs = []
            self.views = []
            self._ddgs_controller = Controller()
            self.scheduled = []

        def run_task(self, handler, *args, **kwargs):
            if not asyncio.iscoroutinefunction(handler):
                raise TypeError("handler must be a coroutine function")
            self.scheduled.append(handler.__name__)

        def run_thread(self, handler, *args, **kwargs):
            self.scheduled.append(getattr(handler, "__name__", "thread"))

        def show_dialog(self, dlg):
            self.dialogs.append(dlg)

        def pop_dialog(self):
            pass

        def update(self):
            pass

    Page.platform = platform
    return ChatSession, Page


def test_chat_view_carries_no_bool_on_number_props(tmp_path, monkeypatch):
    """The Assistant view end to end: header, SafeArea, transcript, composer."""
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path / "data"))
    ChatSession, Page = _chat_stub()
    session = ChatSession(Page())
    session.turns = []
    session._render()
    _assert_no_bool_on_number(session.view)


def test_chat_safearea_fills_the_view(tmp_path, monkeypatch):
    """expand on the View's top-level SafeArea is load-bearing (LM Router's
    shell does the same): without it the Column gets loose height, the
    ListView never receives a bounded extent (no scrolling) and the
    composer stops being pinned to the bottom (owner: "the chat box was
    just there on top ... cannot scroll")."""
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path / "data"))
    ChatSession, Page = _chat_stub()
    session = ChatSession(Page())
    host = session.view.controls[0]
    assert isinstance(host, ft.SafeArea), "the chat view keeps its SafeArea"
    assert host.expand is True, "SafeArea must fill the View (LM Router rule)"


def test_notice_and_native_ad_carry_no_bool_on_number_props():
    from components.native_ad import build_native_ad
    from core.state import state
    from core.ui import notice

    class MobilePage:
        platform = ft.PagePlatform.ANDROID
        theme_mode = ft.ThemeMode.DARK
        web = False

    state.can_request_ads = True
    state.is_premium = False
    _assert_no_bool_on_number(notice("receipt text", level="warning"))
    _assert_no_bool_on_number(
        build_native_ad(MobilePage(), unit_id="ca-app-pub-test/native")
    )


def test_segmented_button_set_selected_callback_is_safe():
    """Flet 1.2 makes SegmentedButton.selected a set after user changes."""
    from types import SimpleNamespace

    from components.settings.sections_ai import build_ai_section

    calls = []

    class Controller:
        billing = None

        async def cancel_scheduled_scrape(self, url):
            pass

    class Page:
        platform = ft.PagePlatform.ANDROID
        width = 390
        theme_mode = ft.ThemeMode.LIGHT
        _ddgs_controller = Controller()

        def run_task(self, handler, *a, **k):
            calls.append((handler, a))

        def show_dialog(self, dlg):
            pass

        def update(self):
            pass

    async def save(key, value):
        pass

    card = build_ai_section(Page(), save)

    def walk(control):
        yield control
        for attr in ("content", "controls"):
            kid = getattr(control, attr, None)
            if isinstance(kid, list):
                for item in kid:
                    yield from walk(item)
            elif kid is not None:
                yield from walk(kid)

    buttons = [c for c in walk(card) if isinstance(c, ft.SegmentedButton)]
    depth = next(
        b
        for b in buttons
        if {"auto", "low", "high"}
        <= {getattr(seg, "value", None) for seg in b.segments}
    )
    depth.on_change(
        SimpleNamespace(control=SimpleNamespace(selected={"high"}))
    )
    assert calls[-1] == (save, ("reasoning_effort", "high"))


def test_page_run_task_rejects_a_sync_handler():
    """flet 1.1.4 checks the handler with inspect.iscoroutinefunction and
    raises TypeError before scheduling anything."""

    def _sync():
        return None

    try:
        ft.Page.run_task(object(), _sync)
    except TypeError as exc:
        assert "coroutine function" in str(exc)
    else:
        raise AssertionError("Page.run_task accepted a sync handler")


def _module_file(module: str) -> Path | None:
    base = SRC.joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.exists():
            return candidate
    return None


def test_every_run_task_handler_is_a_coroutine_function():
    """The sync-closure trap: a `def _go(): ...; page.run_task(_go)` raises
    TypeError only when the user clicks (the 2.2.2 AI overview and Assistant
    source links did exactly this). Resolve every run_task handler against
    its definition and require an async function."""
    import ast
    import inspect

    trees = {
        path: ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(SRC.rglob("*.py"))
    }
    all_defs: dict[str, list[bool]] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                all_defs.setdefault(node.name, []).append(
                    isinstance(node, ast.AsyncFunctionDef)
                )

    # Callbacks passed as parameters; their callers (settings_screen /
    # model_picker) pass controller.save_async or async closures.
    known_async_params = {
        "set_fn",
        "save_fn",
        "change_theme_fn",
        "set_rebuild_fn",
        "action",
        "runner",
    }
    # Aliases / API members whose origin is not a same-named src def.
    aliases = {"save_async": "save_setting"}
    external = {"medium_impact": ft.HapticFeedback.medium_impact}

    offenders: list[str] = []
    for path, tree in trees.items():
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node

        imports: dict[str, tuple[Path, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                target = _module_file(node.module)
                if target is not None:
                    for alias in node.names:
                        imports[alias.asname or alias.name] = (target, alias.name)

        def defs_in_file(target: Path, name: str) -> list[bool]:
            t = trees.get(target)
            if t is None:
                return []
            out = []
            for n in t.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if n.name == name:
                        out.append(isinstance(n, ast.AsyncFunctionDef))
            return out

        def enclosing(node, kind, _parents=parents):
            cur = node
            while cur in _parents:
                cur = _parents[cur]
                if isinstance(cur, kind):
                    yield cur

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "run_task"
            ):
                continue
            if not node.args:
                continue
            arg = node.args[0]
            where = f"{path.relative_to(SRC)}:{node.lineno}"
            candidates: list[bool] = []

            if isinstance(arg, ast.Lambda):
                offenders.append(f"{where}: lambda is not a coroutine function")
                continue
            if isinstance(arg, ast.Name):
                name = arg.id
                for scope in enclosing(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef)
                ):
                    for n in ast.walk(scope):
                        if (
                            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and n.name == name
                        ):
                            candidates.append(isinstance(n, ast.AsyncFunctionDef))
                    if candidates:
                        break
                if not candidates:
                    for n in tree.body:
                        if (
                            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and n.name == name
                        ):
                            candidates.append(isinstance(n, ast.AsyncFunctionDef))
                if not candidates and name in imports:
                    candidates = defs_in_file(*imports[name])
                if not candidates and name not in known_async_params:
                    offenders.append(f"{where}: unresolved handler {name!r}")
                    continue
            elif isinstance(arg, ast.Attribute):
                name = arg.attr
                if name in aliases:
                    name = aliases[name]
                if name in external:
                    candidates = [
                        bool(inspect.iscoroutinefunction(external[name]))
                    ]
                else:
                    # Prefer the enclosing class method for self.<method>.
                    if isinstance(arg.value, ast.Name) and arg.value.id == "self":
                        for cls in enclosing(node, ast.ClassDef):
                            for n in cls.body:
                                if (
                                    isinstance(
                                        n, (ast.FunctionDef, ast.AsyncFunctionDef)
                                    )
                                    and n.name == name
                                ):
                                    candidates.append(
                                        isinstance(n, ast.AsyncFunctionDef)
                                    )
                            if candidates:
                                break
                    if not candidates:
                        candidates = all_defs.get(name, [])
                if not candidates:
                    offenders.append(
                        f"{where}: unresolved handler {ast.unparse(arg)!r}"
                    )
                    continue
            else:
                offenders.append(
                    f"{where}: unsupported handler {type(arg).__name__}"
                )
                continue

            if not all(candidates) and candidates:
                offenders.append(f"{where}: sync handler {ast.unparse(arg)!r}")

    assert not offenders, "run_task handlers must be async functions: " + "; ".join(
        offenders
    )
