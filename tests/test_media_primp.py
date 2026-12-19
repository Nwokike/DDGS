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


def test_download_video_stream_muxes_parts_and_cleans_temp_files(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    downloaded: list[str] = []

    async def fake_dl(url, dest, **kwargs):
        data = url.encode()
        await asyncio.to_thread(Path(dest).write_bytes, data)
        downloaded.append(url)
        return len(data), dest

    def fake_mux(inputs, output):
        assert len(inputs) == 2
        Path(output).write_bytes(
            b"".join(Path(path).read_bytes() for path in inputs)
        )

    monkeypatch.setattr(md, "download_media", fake_dl)
    monkeypatch.setattr(md.mp4mux, "mux", fake_mux)
    dest = tmp_path / "clip.mp4"
    written, final = asyncio.run(
        md.download_video_stream("https://v/", "https://a/", str(dest))
    )

    assert downloaded == ["https://v/", "https://a/"]
    assert written == len("https://v/") + len("https://a/")
    assert final == str(dest)
    assert dest.read_bytes() == b"https://v/https://a/"
    assert [p.name for p in tmp_path.iterdir()] == ["clip.mp4"]


def test_download_video_stream_cleans_parts_when_mux_fails(monkeypatch, tmp_path):
    from services import media_downloader as md

    async def fake_dl(url, dest, **kwargs):
        await asyncio.to_thread(Path(dest).write_bytes, b"data")
        return 4, dest

    def fake_mux(inputs, output):
        Path(output).write_bytes(b"partial")
        raise ValueError("bad fragments")

    monkeypatch.setattr(md, "download_media", fake_dl)
    monkeypatch.setattr(md.mp4mux, "mux", fake_mux)
    dest = tmp_path / "clip.mp4"
    with pytest.raises(RuntimeError, match="could not merge video and audio"):
        asyncio.run(md.download_video_stream("https://v/", "https://a/", str(dest)))
    assert list(tmp_path.iterdir()) == [], "no temp parts or partial output left"


def test_download_video_stream_keeps_a_preexisting_file_when_mux_fails(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    async def fake_dl(url, dest, **kwargs):
        await asyncio.to_thread(Path(dest).write_bytes, b"data")
        return 4, dest

    def fake_mux(inputs, output):
        raise ValueError("bad fragments")

    monkeypatch.setattr(md, "download_media", fake_dl)
    monkeypatch.setattr(md.mp4mux, "mux", fake_mux)
    dest = tmp_path / "clip.mp4"
    dest.write_bytes(b"KEEP")
    with pytest.raises(RuntimeError, match="could not merge video and audio"):
        asyncio.run(md.download_video_stream("https://v/", "https://a/", str(dest)))
    assert dest.read_bytes() == b"KEEP"
    assert [p.name for p in tmp_path.iterdir()] == ["clip.mp4"]


class _RangeResponse:
    def __init__(self, status_code: int, headers: dict, body: bytes = b"") -> None:
        self.status_code = status_code
        self.headers = headers
        self._body = body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise _FakeStatus(self.status_code)

    async def aiter_bytes(self, size: int):
        step = max(size, 1)
        for i in range(0, len(self._body), step):
            yield self._body[i : i + step]

    async def aclose(self) -> None:
        return None


class _RangeClient:
    def __init__(self, total: int, body: bytes, reject_first: bool = False) -> None:
        self.total = total
        self.body = body
        self.reject_first = reject_first
        self.ranges: list[tuple[int, int]] = []

    async def get(self, _url, *, headers=None, stream=False, follow_redirects=True):
        span = (headers or {})["Range"][6:]
        start_text, end_text = span.split("-", 1)
        start = int(start_text)
        end = min(int(end_text), self.total - 1)
        self.ranges.append((start, end))
        if self.reject_first:
            self.reject_first = False
            return _RangeResponse(403, {"content-type": "text/html"}, b"")
        body = self.body[start : end + 1]
        return _RangeResponse(
            206,
            {
                "content-type": "video/mp4",
                "content-range": f"bytes {start}-{end}/{self.total}",
            },
            body,
        )


def test_ranged_chunk_download_uses_bounded_ranges_and_content_range(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    monkeypatch.setattr(md, "_YT_RANGE_CHUNK", 4)
    body = b"0123456789"
    client = _RangeClient(10, body)
    progress: list[tuple[int, int | None]] = []
    url = "https://rr1---sn.googlevideo.com/videoplayback?clen=10"
    written, final = asyncio.run(
        md._download_ranged_stream(
            client,
            url,
            str(tmp_path / "clip.mp4"),
            headers={},
            expect_media=True,
            chunk_size=3,
            cancel_event=None,
            on_progress=lambda w, t: progress.append((w, t)),
        )
    )
    assert client.ranges == [(0, 3), (4, 7), (8, 9)]
    assert written == len(body)
    assert final == str(tmp_path / "clip.mp4")
    assert (tmp_path / "clip.mp4").read_bytes() == body
    assert progress[-1] == (10, 10)


def test_ranged_chunk_download_retries_a_403_then_succeeds(monkeypatch, tmp_path):
    from services import media_downloader as md

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(md.asyncio, "sleep", _no_sleep)
    client = _RangeClient(4, b"ABCD", reject_first=True)
    dest = tmp_path / "clip.mp4"
    written, final = asyncio.run(
        md._download_ranged_stream(
            client,
            "https://rr1---sn.googlevideo.com/videoplayback?clen=4",
            str(dest),
            headers={},
            expect_media=True,
            chunk_size=4,
            cancel_event=None,
            on_progress=None,
        )
    )
    assert client.ranges == [(0, 3), (0, 3)]
    assert written == 4
    assert final == str(dest)
    assert dest.read_bytes() == b"ABCD"


def test_download_video_stream_refreshes_urls_after_403(monkeypatch, tmp_path):
    from services import media_downloader as md

    calls: list[str] = []
    refreshes = 0

    async def fake_dl(url, dest, **kwargs):
        calls.append(url)
        if url == "https://v1":
            raise RuntimeError("the server refused the download (HTTP 403)")
        data = url.encode()
        await asyncio.to_thread(Path(dest).write_bytes, data)
        return len(data), dest

    def fake_mux(inputs, output):
        Path(output).write_bytes(b"".join(Path(path).read_bytes() for path in inputs))

    async def refresh():
        nonlocal refreshes
        refreshes += 1
        return "https://v2", "https://a2"

    monkeypatch.setattr(md, "download_media", fake_dl)
    monkeypatch.setattr(md.mp4mux, "mux", fake_mux)
    dest = tmp_path / "clip.mp4"
    written, final = asyncio.run(
        md.download_video_stream(
            "https://v1", "https://a1", str(dest), refresh=refresh
        )
    )
    assert calls == ["https://v1", "https://v2", "https://a2"]
    assert refreshes == 1
    assert written == len("https://v2") + len("https://a2")
    assert final == str(dest)
    assert dest.read_bytes() == b"https://v2https://a2"
    assert [p.name for p in tmp_path.iterdir()] == ["clip.mp4"]


def test_download_video_stream_refreshes_progressive_url_after_403(
    monkeypatch, tmp_path
):
    from services import media_downloader as md

    calls: list[str] = []

    async def fake_dl(url, dest, **kwargs):
        calls.append(url)
        if url == "https://v1":
            raise RuntimeError("the server refused the download (HTTP 403)")
        data = b"fresh"
        await asyncio.to_thread(Path(dest).write_bytes, data)
        return len(data), dest

    async def refresh():
        return "https://v2", ""

    monkeypatch.setattr(md, "download_media", fake_dl)
    dest = tmp_path / "clip.mp4"
    written, final = asyncio.run(
        md.download_video_stream(
            "https://v1", "", str(dest), refresh=refresh
        )
    )
    assert calls == ["https://v1", "https://v2"]
    assert written == 5
    assert final == str(dest)
    assert dest.read_bytes() == b"fresh"
    assert [p.name for p in tmp_path.iterdir()] == ["clip.mp4"]
