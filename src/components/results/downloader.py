from __future__ import annotations

import asyncio
import os
import time

import flet as ft

from core import tokens
from core.build_channel import CHANNEL
from core.state import SearchResult, state
from core.theme import AppColors
from core.utils import is_launchable_url
from services.media_downloader import (
    DownloadCancelled,
    NotMediaError,
    download_media,
    download_video_stream,
    ext_from_url,
    sanitize_filename,
)
from services.youtube import (
    VideoStream,
    is_youtube_url,
    list_youtube_streams,
    resolve_youtube,
)


def _human_bytes(n: int) -> str:
    """Format a byte count as a human-readable string (e.g. '14.0 MB')."""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


async def launch_url(url: str, page: ft.Page | None = None):
    """Open a URL in the system browser. Works on mobile + desktop."""
    if not url:
        return
    if not is_launchable_url(url):
        # Markdown link taps come from untrusted content (scraped pages,
        # model replies): javascript:/file:/data: never reaches the OS.
        return
    launcher = getattr(page, "url_launcher", None) if page is not None else None
    if launcher is None and page is not None:
        # Transient UrlLaunchers have no channel on mobile - register one.
        launcher = ft.UrlLauncher()
        page.services.append(launcher)
    try:
        if launcher is not None:
            await launcher.launch_url(url)
        else:
            import webbrowser

            webbrowser.open(url)
            return
    except (
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        ConnectionError,
        ImportError,
        KeyError,
        IndexError,
        AttributeError,
        TimeoutError,
    ):
        import webbrowser

        webbrowser.open(url)


async def _resolve_save_path(page: ft.Page, default_name: str) -> str | None:
    """Resolve destination file save path with native dialog across all platforms and auto-fallback."""
    file_picker = getattr(page, "file_picker", None)
    if not file_picker:
        file_picker = ft.FilePicker()
        page.services.append(file_picker)
        page.update()

    path: str | None = None
    dialog_failed = False
    try:
        path = await file_picker.save_file(
            dialog_title=f"Save {default_name}",
            file_name=default_name,
        )
    except (ValueError, TypeError, OSError, RuntimeError, AttributeError):
        # The dialog itself is unavailable on this platform/build. Only in
        # that case may we pick a destination ourselves.
        path = None
        dialog_failed = True

    if not path and not dialog_failed:
        # save_file() returned None because the user cancelled. That is a
        # decision, not a failure, and auto-saving to Downloads anyway
        # writes a file the user just said no to.
        return None

    if not path:
        is_mobile = page.platform in (
            ft.PagePlatform.ANDROID,
            getattr(ft.PagePlatform, "ANDROID_TV", ft.PagePlatform.ANDROID),
            ft.PagePlatform.IOS,
        )
        # mkdir + the exists() uniqueness loop are real syscalls; they run
        # on a worker so the UI loop never stalls picking a path.
        path = await asyncio.to_thread(_default_save_path, is_mobile, default_name)
        if not path:
            return None

    return path


def _default_save_path(is_mobile: bool, default_name: str) -> str | None:
    """Fallback path under Downloads: mkdir + unique name. Sync by design."""
    if is_mobile:
        dl_dir = "/storage/emulated/0/Download"
        if not os.path.exists(dl_dir):
            dl_dir = os.path.join(os.path.expanduser("~"), "Downloads")
    else:
        dl_dir = os.path.join(os.path.expanduser("~"), "Downloads")
    try:
        os.makedirs(dl_dir, exist_ok=True)
    except OSError:
        # No writable default location: the caller reports the failure
        # instead of an unhandled OSError escaping the task.
        return None
    name_part, ext_part = os.path.splitext(default_name)
    counter = 1
    unique_name = default_name
    while os.path.exists(os.path.join(dl_dir, unique_name)):
        unique_name = f"{name_part} ({counter}){ext_part}"
        counter += 1
    return os.path.join(dl_dir, unique_name)


def _show_feedback(
    page: ft.Page,
    title: str,
    message: str,
    is_error: bool = False,
    path: str | None = None,
):
    """Display a clear, prominent completion/error dialog on both mobile and desktop screens."""
    icon = ft.Icons.CHECK_CIRCLE_ROUNDED if not is_error else ft.Icons.ERROR_OUTLINED
    icon_color = AppColors.SUCCESS if not is_error else AppColors.ERROR
    dlg = ft.AlertDialog(
        modal=False,
        title=ft.Row(
            [
                ft.Icon(icon, color=icon_color, size=24),
                ft.Text(
                    title,
                    size=tokens.FONT_MD,
                    font_family="Outfit",
                    weight=ft.FontWeight.BOLD,
                ),
            ],
            spacing=tokens.SPACE_XS,
        ),
        content=ft.Text(
            message,
            size=tokens.FONT_SM,
            selectable=True,
            style=ft.TextStyle(height=1.4),
        ),
        actions=(_feedback_actions(page, title, path, is_error)),
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)
    page.update()
    if not is_error:
        # Plan C8: a finished save buzzes on mobile (no-op on desktop).
        try:
            haptic = getattr(page, "haptic_feedback", None)
            if not haptic:
                haptic = ft.HapticFeedback()
                page.services.append(haptic)
            page.run_task(haptic.medium_impact)
        except Exception:
            pass


def _feedback_actions(page: ft.Page, title: str, path: str | None, is_error: bool):
    """OK always; Share sits beside it when a real file was just written."""
    actions = []
    if path and not is_error:

        async def _share(e=None):
            share = getattr(page, "share", None)
            if not share:
                share = ft.Share()
                page.services.append(share)
            await share.share_files([ft.ShareFile(path=path)], title=title)

        actions.append(
            ft.OutlinedButton(
                "Share",
                on_click=lambda e: page.run_task(_share),
                style=ft.ButtonStyle(
                    side=ft.BorderSide(1, AppColors.PRIMARY),
                ),
            )
        )
    actions.append(
        ft.FilledButton(
            "OK",
            on_click=lambda e: page.pop_dialog(),
            style=ft.ButtonStyle(bgcolor=AppColors.PRIMARY, color=ft.Colors.WHITE),
        )
    )
    return actions


async def _choose_stream(
    page: ft.Page, streams: list[VideoStream]
) -> VideoStream | None:
    """Let the user pick from the qualities the video actually offers."""
    if len(streams) == 1:
        return streams[0]
    choice = asyncio.get_running_loop().create_future()

    def _finish(selected: VideoStream | None, *, pop: bool = True):
        if not choice.done():
            choice.set_result(selected)
        if pop:
            try:
                page.pop_dialog()
            except Exception:
                pass

    rows = []
    for stream in streams:
        label = stream.quality_label or f"{stream.height}p"
        detail = (
            f"{stream.ext.upper()} · "
            + ("video + audio" if stream.audio_url else "video with audio")
        )
        rows.append(
            ft.Container(
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.HIGH_QUALITY_ROUNDED,
                            size=tokens.ICON_SM,
                            color=AppColors.PRIMARY,
                        ),
                        ft.Column(
                            [
                                ft.Text(
                                    label,
                                    size=tokens.FONT_SM,
                                    weight=ft.FontWeight.W_600,
                                    color=ft.Colors.ON_SURFACE,
                                ),
                                ft.Text(
                                    detail,
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                ),
                            ],
                            spacing=0,
                            expand=True,
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding(8, 6, 8, 6),
                ink=True,
                border_radius=tokens.RADIUS_SM,
                on_click=lambda e, s=stream: _finish(s),
            )
        )

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(
            "Choose Video Quality",
            size=tokens.FONT_MD,
            font_family="Outfit",
            weight=ft.FontWeight.BOLD,
        ),
        content=ft.Container(
            content=ft.Column(
                rows,
                spacing=2,
                tight=True,
                scroll=ft.ScrollMode.AUTO,
            ),
            width=320,
        ),
        scrollable=True,
        actions=[
            ft.TextButton("Cancel", on_click=lambda e: _finish(None)),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
        on_dismiss=lambda e: _finish(None, pop=False),
    )
    page.show_dialog(dlg)
    try:
        page.update()
    except Exception:
        pass
    return await choice


async def _download_media(page: ft.Page, result: SearchResult, search_type: str):
    file_picker = getattr(page, "file_picker", None)
    if not file_picker:
        file_picker = ft.FilePicker()
        page.services.append(file_picker)
        page.update()

    is_image = search_type == "images"
    is_video = search_type == "videos"
    # Set when a YouTube stream cannot be resolved. Falling through to the
    # direct path with the watch-page URL and expect_media=True guaranteed a
    # confusing "not a media file" failure, because a YouTube watch page is
    # always HTML.
    yt_unresolved = False
    # Why the resolver gave up, in its own words: "no stream" and
    # "YouTube refused the request" are different problems.
    yt_reason = ""
    audio_url = ""
    yt_quality = ""
    yt_resolved = False

    if is_image:
        media_url = result.image_url or result.url
        ext = ext_from_url(media_url, "jpg")
    elif is_video:
        # Play policy is a build property, exactly like the premium gate:
        # the AAB job stamps CHANNEL = "play" before flet build aab, so the
        # block is baked into the artifact. The direct APK, desktop and web
        # builds keep CHANNEL = "direct" and resolve YouTube normally.
        if CHANNEL == "play" and is_youtube_url(result.url):
            page.show_dialog(
                ft.AlertDialog(
                    modal=True,
                    title=ft.Text(
                        "YouTube Downloading Restricted",
                        font_family="Outfit",
                        weight=ft.FontWeight.BOLD,
                    ),
                    content=ft.Text(
                        "Downloading from YouTube is disabled in the Google Play Store version "
                        "of DDGS to comply with Google Play Developer Policies and YouTube's Terms of Service. "
                        "Open the video in YouTube instead.\n\n"
                        "Other video sources (Vimeo, Dailymotion, etc.) can still be downloaded normally.\n\n"
                        "The full edition is available on Windows, Linux, and on GitHub.",
                        size=tokens.FONT_SM,
                        style=ft.TextStyle(height=1.4),
                    ),
                    actions=[
                        ft.TextButton(
                            "Full Edition on GitHub",
                            action=ft.OpenUrl("https://github.com/Nwokike/DDGS"),
                        ),
                        ft.TextButton(
                            "Cancel", on_click=lambda e: page.pop_dialog()
                        ),
                        ft.FilledButton(
                            "Open in YouTube",
                            icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                            on_click=lambda e: (
                                page.pop_dialog(),
                                page.run_task(launch_url, result.url),
                            ),
                            style=ft.ButtonStyle(
                                bgcolor=AppColors.PRIMARY, color=ft.Colors.WHITE
                            ),
                        ),
                    ],
                    actions_alignment=ft.MainAxisAlignment.END,
                )
            )
            page.update()
            return
        media_url = result.url
        ext = "mp4"
        if is_youtube_url(media_url):
            try:
                streams = await list_youtube_streams(media_url)
                if not streams:
                    yt_unresolved = True
                else:
                    stream = await _choose_stream(page, streams)
                    if stream is None:
                        return
                    media_url = stream.url
                    ext = stream.ext
                    audio_url = stream.audio_url
                    yt_quality = stream.quality_label or ""
                    yt_resolved = True
            except (
                ValueError,
                TypeError,
                OSError,
                RuntimeError,
                ConnectionError,
                ImportError,
            ) as _ex:
                __import__("logging").getLogger("app").debug(f"Ignored: {_ex}")
                yt_unresolved = True
                yt_reason = str(_ex)
        if yt_unresolved:
            _show_feedback(
                page,
                "Could not fetch this video",
                f"{yt_reason or 'YouTube did not return a downloadable stream for this video.'} "
                "Try another video, or open this one on YouTube.",
                is_error=True,
            )
            return
    else:
        media_url = result.url
        ext = ext_from_url(media_url, "html")

    default_name = sanitize_filename(result.title or "download", ext)

    path = await _resolve_save_path(page, default_name)
    if not path:
        return

    prog_bar = ft.ProgressBar(
        color=AppColors.PRIMARY,
        bgcolor=ft.Colors.with_opacity(0.12, AppColors.PRIMARY),
    )
    prog_text = ft.Text(
        "Starting download…",
        size=tokens.FONT_XS,
        color=ft.Colors.ON_SURFACE_VARIANT,
    )
    cancel_event = asyncio.Event()

    def _cancel():
        cancel_event.set()
        page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(
            f"Downloading {default_name}",
            size=tokens.FONT_SM,
            font_family="Outfit",
        ),
        content=ft.Column(
            [
                prog_bar,
                prog_text,
                ft.Row(
                    [ft.TextButton("Cancel", on_click=lambda e: _cancel())],
                    alignment=ft.MainAxisAlignment.END,
                ),
            ],
            spacing=tokens.SPACE_SM,
            tight=True,
        ),
    )

    page.show_dialog(dlg)
    page.update()

    written = 0
    last_update = 0.0

    def _on_progress(w, total=None):
        nonlocal written, last_update
        written = w
        if total:
            prog_bar.value = min(w / total, 1.0)
            prog_text.value = f"{_human_bytes(w)} / {_human_bytes(total)}"
        else:
            prog_text.value = f"{_human_bytes(w)} downloaded"
        now = time.monotonic()
        if now - last_update >= 0.2:
            last_update = now
            page.update()

    refresh_stream = None
    if is_video and yt_resolved:
        async def _refresh_stream():
            fresh = await resolve_youtube(
                result.url, preferred_quality=yt_quality or "best"
            )
            if not fresh:
                return None
            return fresh.url, fresh.audio_url

        refresh_stream = _refresh_stream

    try:
        if is_video:
            _, path = await download_video_stream(
                media_url,
                audio_url,
                path,
                referer=result.url,
                expect_media=True,
                cancel_event=cancel_event,
                on_progress=_on_progress,
                refresh=refresh_stream,
            )
        else:
            # Images, audio and documents get the same content-type check
            # the video branch already had. Without it a broken image host
            # returning an HTML error page was written to the .jpg the user
            # had just chosen and the UI reported Download Complete.
            _, path = await download_media(
                media_url,
                path,
                referer=result.url,
                expect_media=True,
                cancel_event=cancel_event,
                on_progress=_on_progress,
            )
        page.pop_dialog()
        page.update()
        if getattr(state, "ad_service", None) and not state.is_premium:
            try:
                await state.ad_service.show_interstitial()
            except (
                ValueError,
                TypeError,
                OSError,
                RuntimeError,
                ConnectionError,
                ImportError,
                AttributeError,
            ) as _ex:
                __import__("logging").getLogger("app").debug(
                    f"Ad display ignored: {_ex}"
                )
        _show_feedback(
            page,
            "Download Complete",
            f"File successfully saved to:\n\n{path}",
            is_error=False,
            path=path,
        )
    except NotMediaError:
        page.pop_dialog()
        page.update()
        _show_feedback(
            page,
            "Download Unavailable",
            "Can't download this directly. Open it in your browser.",
            is_error=True,
        )
    except DownloadCancelled:
        page.pop_dialog()
        page.update()
        _show_feedback(
            page, "Download Cancelled", "Download was cancelled.", is_error=True
        )
    except (
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        ConnectionError,
        ImportError,
    ) as ex:
        page.pop_dialog()
        page.update()
        _show_feedback(
            page, "Download Failed", f"Failed to download: {ex}", is_error=True
        )


async def _save_text_content(page: ft.Page, text: str, default_name: str):
    path = await _resolve_save_path(page, default_name)
    if path:
        try:
            await asyncio.to_thread(
                lambda: (
                    __import__("pathlib").Path(path).write_text(text, encoding="utf-8")
                )
            )
            _show_feedback(
                page,
                "File Saved",
                f"File successfully saved to:\n\n{path}",
                is_error=False,
                path=path,
            )
        except (
            ValueError,
            TypeError,
            OSError,
            RuntimeError,
            ConnectionError,
            ImportError,
        ) as ex:
            _show_feedback(
                page, "Save Failed", f"Failed to save file: {ex}", is_error=True
            )


async def _save_bytes_content(page: ft.Page, data: bytes, default_name: str):
    path = await _resolve_save_path(page, default_name)
    if path:
        try:
            await asyncio.to_thread(
                lambda: __import__("pathlib").Path(path).write_bytes(data)
            )
            _show_feedback(
                page,
                "File Saved",
                f"File successfully saved to:\n\n{path}",
                is_error=False,
            )
        except (
            ValueError,
            TypeError,
            OSError,
            RuntimeError,
            ConnectionError,
            ImportError,
        ) as ex:
            _show_feedback(
                page, "Save Failed", f"Failed to save file: {ex}", is_error=True
            )
