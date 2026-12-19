"""primp hardening pins (utilization plan A2).

primp's errors are NOT builtin (`PrimpError`, not `OSError`), so they
used to escape every caller's handler. download_media now maps them to
plain RuntimeError, and an anti-bot 403/429 gets ONE retry on a fresh
"profile random" profile before the status is reported honestly.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import ClassVar

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class _FakeStatus(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"HTTP {code}")
        self.status_code = code


class _FakeTimeout(Exception):
    pass


class _FakeResponse:
    def __init__(self, content_type: str = "video/mp4") -> None:
        self.headers = {"content-type": content_type, "content-length": "0"}
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    async def aiter_bytes(self, _n: int):  # pragma: no cover - not reached
        return
        yield b""


class _FakeClient:
    """One construction per profile; behavior chosen by construction order."""

    plans: ClassVar[list] = []
    built: ClassVar[list] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        type(self).built.append(kwargs.get("impersonate"))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, *args, **kwargs):
        plan = type(self).plans.pop(0)
        if isinstance(plan, Exception):
            raise plan
        return plan


def _install(monkeypatch, plans: list) -> list:
    import primp

    _FakeClient.plans = list(plans)
    _FakeClient.built = []
    monkeypatch.setattr(primp, "AsyncClient", _FakeClient)
    monkeypatch.setattr(primp, "StatusError", _FakeStatus)
    monkeypatch.setattr(primp, "TimeoutError", _FakeTimeout)
    return _FakeClient.built


def test_403_retries_once_on_a_fresh_profile_then_maps_the_status(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    built = _install(monkeypatch, [_FakeStatus(403), _FakeStatus(404)])
    dest = tmp_path / "clip.mp4"
    with pytest.raises(RuntimeError, match="HTTP 404"):
        asyncio.run(md.download_media("https://host/x.mp4", str(dest)))
    assert built == [md.DEFAULT_IMPERSONATE, "random"], built


def test_non_retryable_status_fails_on_the_first_profile(monkeypatch, tmp_path):
    from services import media_downloader as md

    built = _install(monkeypatch, [_FakeStatus(404)])
    with pytest.raises(RuntimeError, match="HTTP 404"):
        asyncio.run(md.download_media("https://host/x.mp4", str(tmp_path / "a.mp4")))
    assert built == [md.DEFAULT_IMPERSONATE], built


def test_timeout_maps_to_plain_text(monkeypatch, tmp_path):
    from services import media_downloader as md

    _install(monkeypatch, [_FakeTimeout("read timeout")])
    with pytest.raises(RuntimeError, match="timed out"):
        asyncio.run(md.download_media("https://host/x.mp4", str(tmp_path / "b.mp4")))


def test_html_answer_still_raises_not_media_before_any_retry(monkeypatch, tmp_path):
    from services import media_downloader as md

    _install(monkeypatch, [_FakeResponse("text/html")])
    with pytest.raises(md.NotMediaError):
        asyncio.run(
            md.download_media(
                "https://host/page", str(tmp_path / "c.bin"), expect_media=True
            )
        )


def test_sanitize_filename_keeps_unicode_and_strips_illegal():
    from services.media_downloader import sanitize_filename

    # Stdlib-only: illegal filesystem chars become "_", unicode preserved.
    assert sanitize_filename("", "mp4") == "download.mp4"
    assert sanitize_filename("My Clip: best/of?", ".mp4") == "My Clip_ best_of_.mp4"
    assert sanitize_filename("Résumé ünter", "pdf") == "Résumé ünter.pdf"
    # Existing trailing extensions don't double.
    assert sanitize_filename("My Clip.mp4", "mp4") == "My Clip.mp4"


def test_real_client_accepts_connect_timeout():
    import primp

    async def go():
        async with primp.AsyncClient(connect_timeout=10.0):
            pass

    asyncio.run(go())  # construction only - no request is made


class _FakeBytesResponse:
    def __init__(self, content_type: str, body: bytes) -> None:
        self.headers = {
            "content-type": content_type,
            "content-length": str(len(body)),
        }
        self.status_code = 200
        self._body = body

    def raise_for_status(self) -> None:
        return None

    async def aiter_bytes(self, _n: int):
        yield self._body


def test_download_renames_to_real_extension_and_returns_final_path(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    body = b"RIFFfake-webp"
    _install(monkeypatch, [_FakeBytesResponse("image/webp", body)])
    dest = tmp_path / "photo.jpg"
    written, final = asyncio.run(md.download_media("https://host/photo.jpg", str(dest)))
    assert written == len(body)
    assert final == str(tmp_path / "photo.webp")
    assert not dest.exists()
    assert (tmp_path / "photo.webp").read_bytes() == body


def test_download_rename_does_not_overwrite_an_existing_file(monkeypatch, tmp_path):
    from services import media_downloader as md

    existing = tmp_path / "photo.webp"
    existing.write_bytes(b"OLD")
    _install(monkeypatch, [_FakeBytesResponse("image/webp", b"NEW")])
    written, final = asyncio.run(
        md.download_media("https://host/photo.jpg", str(tmp_path / "photo.jpg"))
    )
    assert written == 3
    assert final == str(tmp_path / "photo (1).webp")
    assert existing.read_bytes() == b"OLD"
    assert (tmp_path / "photo (1).webp").read_bytes() == b"NEW"


def test_download_rename_keeps_dots_in_the_parent_directory(monkeypatch, tmp_path):
    from services import media_downloader as md

    parent = tmp_path / "dir.with.dots"
    parent.mkdir()
    _install(monkeypatch, [_FakeBytesResponse("image/webp", b"W")])
    written, final = asyncio.run(
        md.download_media("https://host/photo", str(parent / "photo"))
    )
    assert written == 1
    assert final == str(parent / "photo.webp")
    assert (parent / "photo.webp").exists()


def test_download_does_not_rename_when_extension_matches(monkeypatch, tmp_path):
    from services import media_downloader as md

    body = b"\xff\xd8\xffjpeg"
    _install(monkeypatch, [_FakeBytesResponse("image/jpeg", body)])
    dest = tmp_path / "photo.jpg"
    written, final = asyncio.run(md.download_media("https://host/photo.jpg", str(dest)))
    assert written == len(body)
    assert final == str(dest)
    assert dest.read_bytes() == body
    assert not (tmp_path / "photo.webp").exists()


def test_download_rename_falls_back_when_hardlinks_unsupported(monkeypatch, tmp_path):
    from services import media_downloader as md

    body = b"fallback"

    def _no_link(_src, _dst):
        raise OSError("hard links unsupported")

    monkeypatch.setattr(md.os, "link", _no_link)
    _install(monkeypatch, [_FakeBytesResponse("image/webp", body)])
    written, final = asyncio.run(
        md.download_media("https://host/photo.jpg", str(tmp_path / "photo.jpg"))
    )
    assert written == len(body)
    assert final == str(tmp_path / "photo.webp")
    assert (tmp_path / "photo.webp").read_bytes() == body


def test_download_rename_keeps_original_when_move_fails(monkeypatch, tmp_path):
    from services import media_downloader as md

    def _no_move(_src, _dst):
        raise OSError("move failed")

    monkeypatch.setattr(md.os, "link", _no_move)
    monkeypatch.setattr(md.os, "replace", _no_move)
    _install(monkeypatch, [_FakeBytesResponse("image/webp", b"stay")])
    written, final = asyncio.run(
        md.download_media("https://host/photo.jpg", str(tmp_path / "photo.jpg"))
    )
    assert written == 4
    assert final == str(tmp_path / "photo.jpg")
    assert (tmp_path / "photo.jpg").read_bytes() == b"stay"
