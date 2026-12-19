"""Media downloader - streams video/image bytes with ``primp`` (no new deps).

Uses ``primp``'s async client with browser impersonation so it can fetch from
sites that otherwise block automated requests (the same approach used to pull
from animepahe-style hosts). Falls back gracefully when a URL is not actually a
media file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import urllib.parse

import primp

from services.net_clients import primp_kwargs

logger = logging.getLogger(__name__)

DEFAULT_IMPERSONATE = "chrome_153"
_CHUNK = 1 << 16  # 64 KiB


class NotMediaError(Exception):
    """Raised when a download attempt returned a non-media (e.g. HTML) response."""


class DownloadCancelled(Exception):
    """Raised when the user cancels an in-progress download."""


def sanitize_filename(name: str, ext: str) -> str:
    """Build a safe file name from a title + extension.

    Stdlib only (Android parity): strip characters illegal on
    Windows/Android filesystems, keep unicode intact.
    """
    if not name:
        name = "download"
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip().strip(".")
    if not name:
        name = "download"
    # Drop an existing trailing extension (e.g. "My Clip.mp4") so we don't
    # end up with "My Clip.mp4.mp4".
    if "." in name:
        head, _, tail = name.rpartition(".")
        if 1 <= len(tail) <= 5 and tail.isalnum():
            name = head
    if not ext.startswith("."):
        ext = "." + ext
    return f"{name}{ext}"


def ext_from_url(url: str, default: str = "bin") -> str:
    """Extract a file extension from a URL path, or return ``default``."""
    try:
        path = urllib.parse.urlparse(url).path
    except (ValueError, TypeError, OSError, RuntimeError, ConnectionError, ImportError):
        path = ""
    last = path.rsplit("/", 1)[-1]
    if "." in last:
        ext = last.rsplit(".", 1)[-1].lower()
        if 1 <= len(ext) <= 5 and ext.isalnum():
            return ext
    return default


_EXT_BY_CTYPE = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/svg+xml": "svg",
    "image/bmp": "bmp",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "application/pdf": "pdf",
}


def ext_from_content_type(content_type: str | None) -> str | None:
    """Extension implied by a response Content-Type, or ``None`` when unknown.

    The URL path lies: image hosts routinely serve WebP bytes from a ``.jpg``
    URL, so the saved file must be named for what it IS, not what the URL says.
    """
    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    return _EXT_BY_CTYPE.get(mime)


def _unique_dest(path: str) -> str:
    """Pick ``path`` or the first free ``name (n).ext`` beside it."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 1
    while True:
        candidate = f"{root} ({n}){ext}"
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _move_no_clobber(src: str, dst: str) -> str:
    """Move ``src`` to a free name derived from ``dst`` without overwriting.

    Uses an exclusive hard link so a concurrent download cannot be clobbered
    between the uniqueness check and the move; falls back to ``os.replace``
    when hard links are unavailable. Returns the final path (``src`` if the
    move failed, with a warning).
    """
    while True:
        dst = _unique_dest(dst)
        try:
            os.link(src, dst)
        except FileExistsError:
            continue
        except OSError:
            try:
                os.replace(src, dst)
                return dst
            except OSError as exc:
                logger.warning("Could not rename %s to %s: %s", src, dst, exc)
                return src
        else:
            try:
                os.unlink(src)
            except OSError:
                pass
            return dst


async def download_media(
    url: str,
    dest: str,
    *,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 60.0,
    referer: str | None = None,
    expect_media: bool = False,
    chunk_size: int = _CHUNK,
    cancel_event: asyncio.Event | None = None,
    on_progress=None,
) -> tuple[int, str]:
    """Stream ``url`` to ``dest`` and return ``(bytes_written, final_path)``.

    Uses ``primp`` (browser impersonation + redirects). If ``expect_media`` is
    True and the response is HTML, raises ``NotMediaError`` so the caller can
    fall back gracefully. ``on_progress(written, total)`` is called as chunks
    are written (``total`` is ``None`` when the size is unknown). If
    ``cancel_event`` is set mid-download, raises ``DownloadCancelled`` after
    removing the partial file.

    The file is renamed to match the real bytes when the Content-Type names a
    known media type that disagrees with the destination extension (image
    hosts routinely serve WebP bytes from a ``.jpg`` URL). A colliding target
    gets a `` (n)`` suffix instead of overwriting an earlier download.
    """
    headers = {}
    if referer:
        headers["Referer"] = referer

    written = 0
    # One fresh-profile retry on an anti-bot block (audit A2): the pinned
    # chrome_153 ages out of credibility while "random" tracks current
    # releases. Only the pre-flight GET can retry - once writing starts,
    # a failure is terminal (the cleanup below owns the partial file).
    profiles = [impersonate]
    if impersonate != "random":
        profiles.append("random")
    for profile in profiles:
        try:
            async with primp.AsyncClient(
                impersonate=profile,
                follow_redirects=True,
                timeout=timeout,
                connect_timeout=10.0,
                **primp_kwargs(),
            ) as client:
                r = await client.get(
                    url,
                    headers=headers or None,
                    stream=True,
                    follow_redirects=True,
                )
                r.raise_for_status()

                ctype = (r.headers.get("content-type") or "").lower()
                if expect_media and ctype.startswith("text/html"):
                    raise NotMediaError(
                        f"Response is not a media file (content-type: {ctype or 'unknown'})"
                    )
                sniffed = ext_from_content_type(ctype)
                base_dest, current_suffix = os.path.splitext(dest)
                current_ext = current_suffix.lstrip(".").lower()
                # Rename target decided now, applied after the file is closed.
                real_dest = dest
                if sniffed and sniffed != current_ext:
                    real_dest = _unique_dest(f"{base_dest}.{sniffed}")

                total = _safe_int(r.headers.get("content-length"))
                completed = False
                try:
                    f = await asyncio.to_thread(open, dest, "wb")
                    try:
                        async for chunk in r.aiter_bytes(chunk_size):
                            if not chunk:
                                continue
                            if cancel_event is not None and cancel_event.is_set():
                                raise DownloadCancelled()
                            await asyncio.to_thread(f.write, chunk)
                            written += len(chunk)
                            if on_progress is not None:
                                on_progress(written, total)
                    finally:
                        await asyncio.to_thread(f.close)
                    completed = True
                except BaseException:
                    # Every failure, not just a cancel: a network drop mid-transfer
                    # or a full disk used to leave a truncated file behind while the
                    # UI reported the download failed. Nothing half-written is worth
                    # keeping.
                    if not completed:
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    raise
            # Success: the file is fully written and closed.
            if real_dest != dest:
                dest = _move_no_clobber(dest, real_dest)
            logger.info("Downloaded %d bytes to %s", written, dest)
            return written, dest
        except primp.StatusError as exc:
            # primp errors are NOT builtins (PrimpError, not OSError), so
            # they used to escape every caller's handler: map them to plain
            # RuntimeError with honest text instead of a repr.
            code = getattr(exc, "status_code", 0)
            if code in (403, 429) and profile != profiles[-1]:
                logger.info(
                    "HTTP %d on a fresh download; retrying with profile %r",
                    code,
                    profile,
                )
                continue
            raise RuntimeError(
                f"the server refused the download (HTTP {code})"
            ) from exc
        except primp.TimeoutError as exc:
            raise RuntimeError("the download timed out") from exc
        except primp.PrimpError as exc:
            raise RuntimeError(f"download failed: {exc}") from exc
    raise RuntimeError("the download was refused")  # profiles exhausted


def _safe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
