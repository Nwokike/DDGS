from __future__ import annotations

import re
from dataclasses import dataclass

_VIDEO_ID_RE = re.compile(r"(?:v=|youtu\.be/|embed/|shorts/)([\w-]{11})")
_QUALITY_RE = re.compile(r"(\d{3,4})p")

_AUDIO_RANK = {
    "AUDIO_QUALITY_ULTRALOW": 0,
    "AUDIO_QUALITY_LOW": 1,
    "AUDIO_QUALITY_MEDIUM": 2,
    "AUDIO_QUALITY_HIGH": 3,
}


@dataclass
class VideoStream:
    """A resolved, directly-downloadable video stream."""

    url: str
    mime_type: str
    ext: str
    quality_label: str
    itag: int
    height: int
    # Set when YouTube serves video and audio as separate streams; the
    # downloader fetches both and mp4mux joins them into one MP4.
    audio_url: str = ""


def extract_video_id(url: str) -> str | None:
    """Extracts the 11-character YouTube video ID from a URL."""
    match = _VIDEO_ID_RE.search(url)
    return match.group(1) if match else None


def is_youtube_url(url: str) -> bool:
    """Returns True if the URL points at YouTube (watch / short / embed / youtu.be)."""
    u = (url or "").lower()
    return "youtube.com" in u or "youtu.be" in u or "youtube-nocookie.com" in u


def quality_height(label: str) -> int:
    """Numeric height from a quality string such as '1080p', '1080p60' or '720p'."""
    match = _QUALITY_RE.search((label or "").lower())
    return int(match.group(1)) if match else 0


def _ext_from_mime(mime_type: str) -> str:
    mt = (mime_type or "").lower()
    if "webm" in mt:
        return "webm"
    if "mp4" in mt or "m4v" in mt:
        return "mp4"
    if "ogg" in mt or "theora" in mt:
        return "ogv"
    if "3gp" in mt:
        return "3gp"
    return "mp4"


def _norm_height(fmt: dict) -> int:
    h = fmt.get("height")
    if isinstance(h, int):
        return h
    return quality_height(fmt.get("qualityLabel", "") or "")


def _normalize_format(f: dict) -> dict:
    return {
        "fmt": f,
        "itag": f.get("itag"),
        "mime": f.get("mimeType", ""),
        "height": _norm_height(f),
        "fps": f.get("fps") or 0,
        "quality_label": f.get("qualityLabel", "") or f.get("quality", ""),
        "has_url": bool(f.get("url")),
        "has_cipher": bool(f.get("signatureCipher") or f.get("cipher")),
        "ext": _ext_from_mime(f.get("mimeType", "")),
        "bitrate": f.get("bitrate") or 0,
        "audio_quality": f.get("audioQuality") or "",
        "channels": f.get("audioChannels") or 0,
    }


def _pick_quality(usable: list[dict], preferred_quality: str):
    def mp4_first(items):
        mp4 = [n for n in items if n["ext"] == "mp4"]
        return mp4 + [n for n in items if n["ext"] != "mp4"]

    def by_height_desc(items):
        return sorted(items, key=lambda n: n["height"], reverse=True)

    def by_height_asc(items):
        return sorted(items, key=lambda n: n["height"])

    if not preferred_quality or preferred_quality.lower() == "best":
        for itag in (22, 18):
            for n in mp4_first(usable):
                if n["itag"] == itag:
                    return n
        return by_height_desc(mp4_first(usable))[0]

    target = quality_height(preferred_quality)
    if not target:
        return _pick_quality(usable, "best")

    le = [n for n in usable if n["height"] and n["height"] <= target]
    if le:
        exact = [n for n in le if n["height"] == target]
        pool = (
            mp4_first(by_height_desc(exact)) if exact else mp4_first(by_height_desc(le))
        )
        return pool[0]
    # Nothing at or below the ask: take the smallest stream above it
    # (close to the request) rather than failing on a dead exact match.
    above = [n for n in usable if n["height"]]
    if above:
        return mp4_first(by_height_asc(above))[0]
    return mp4_first(usable)[0]


def _pick_format(player_response: dict, preferred_quality: str):
    """Pick the best muxed (video + audio) format for the requested quality.

    ``streamingData.formats`` are the single-file progressive streams. A
    requested height with no muxed candidate downgrades to the best muxed
    stream instead of failing. When YouTube returns none, ``_pick_adaptive``
    supplies a video + audio pair for remuxing instead.
    """
    streaming = player_response.get("streamingData", {})
    muxed = streaming.get("formats", [])
    if not muxed:
        return None

    # A stream we can neither fetch nor decipher is dead weight: excluding
    # it here is what stops the caller from selecting it and then failing.
    usable = [
        n
        for n in (_normalize_format(f) for f in muxed)
        if n["has_url"] or n["has_cipher"]
    ]
    if not usable:
        return None
    return _pick_quality(usable, preferred_quality)


def _codec_rank(mime: str) -> int:
    m = (mime or "").lower()
    if "avc1" in m:
        return 3
    if "av01" in m:
        return 2
    if "vp9" in m or "vp09" in m:
        return 1
    return 0


def _video_rank(n: dict) -> tuple:
    # mp4 container first so mp4mux can remux it, then frame rate, codec and
    # bitrate. High resolutions (1440p/2160p) are often AV1 in mp4.
    return (
        1 if n["ext"] == "mp4" else 0,
        n["fps"],
        _codec_rank(n["mime"]),
        int(n["bitrate"] or 0),
    )


def _quality_bucket(n: dict) -> int:
    return quality_height(n["quality_label"]) or n["height"]


def _best_audio(audios: list[dict]):
    """Highest-quality m4a audio, preferring stereo AAC-LC for compatibility.

    Some videos also carry 5.1 AAC (itag 258) with a "high" audioQuality
    label; that is not the right default for phones or headphones, so a
    stereo AAC-LC track wins whenever one exists.
    """
    mp4 = [a for a in audios if a["ext"] == "mp4"]
    pool = mp4 or audios
    return max(
        pool,
        key=lambda n: (
            1 if n["ext"] == "mp4" else 0,
            1 if n["channels"] == 2 else 0,
            1 if "mp4a.40.2" in n["mime"].lower() else 0,
            _AUDIO_RANK.get(n["audio_quality"], 0),
            int(n["bitrate"] or 0),
        ),
    )


def _option_label(video: dict) -> str:
    label = (video["quality_label"] or "").strip()
    return label or (f"{video['height']}p" if video["height"] else "")


def _option_sort_key(video: dict) -> tuple:
    label = _option_label(video).lower()
    return (
        _quality_bucket(video),
        video["fps"],
        0 if "hdr" in label else 1,
        _codec_rank(video["mime"]),
        int(video["bitrate"] or 0),
    )


def _unique_options(formats: list[dict]) -> list[dict]:
    """One best stream per distinct quality label, best quality first.

    Bucketing by the label YouTube reports keeps 60fps and HDR variants
    visible as their own choices instead of collapsing them into a height
    bucket, while duplicate codecs for the same label keep the best one.
    """
    buckets: dict[str, dict] = {}
    for video in formats:
        label = _option_label(video)
        if not label or _quality_bucket(video) <= 0:
            continue
        key = label.lower()
        current = buckets.get(key)
        if current is None or _video_rank(video) > _video_rank(current):
            buckets[key] = video
    return sorted(buckets.values(), key=_option_sort_key, reverse=True)


def _adaptive_pairs(player_response: dict) -> list[tuple[dict, dict]]:
    """Best mp4 video + mp4 audio pair for every quality the video offers.

    Returned highest quality first; each distinct quality label keeps its
    best available codec and bitrate. Only mp4/MP4-media entries qualify
    because mp4mux remuxes fragmented MP4 into one MP4.
    """
    adaptive = player_response.get("streamingData", {}).get("adaptiveFormats", [])
    usable = [
        n
        for n in (_normalize_format(f) for f in adaptive)
        if n["has_url"] or n["has_cipher"]
    ]
    videos = [
        n
        for n in usable
        if n["mime"].lower().startswith("video/") and n["ext"] == "mp4"
    ]
    audios = [
        n
        for n in usable
        if n["mime"].lower().startswith("audio/") and n["ext"] == "mp4"
    ]
    if not videos or not audios:
        return []

    audio = _best_audio(audios)
    return [(video, audio) for video in _unique_options(videos)]


def _format_options(player_response: dict) -> list[tuple[dict, dict | None]]:
    """Every selectable quality: adaptive pairs first, else muxed formats."""
    pairs: list[tuple[dict, dict | None]] = list(_adaptive_pairs(player_response))
    if pairs:
        return pairs
    streaming = player_response.get("streamingData", {})
    muxed = streaming.get("formats", [])
    usable = [
        n
        for n in (_normalize_format(f) for f in muxed)
        if n["has_url"] or n["has_cipher"]
    ]
    return [(fmt, None) for fmt in _unique_options(usable)]


def _select_option(
    options: list[tuple[dict, dict | None]], preferred_quality: str
):
    if not options:
        return None
    wanted = (preferred_quality or "best").strip().lower()
    if wanted == "best":
        return options[0]
    for video, _audio in options:
        if (video["quality_label"] or "").lower() == wanted:
            return video, _audio
    target = quality_height(wanted)
    if not target:
        return options[0]
    at_or_below = [o for o in options if _quality_bucket(o[0]) <= target]
    if at_or_below:
        return at_or_below[0]
    above = [o for o in options if _quality_bucket(o[0]) > target]
    if above:
        return above[-1]
    return options[0]


def _pick_adaptive(player_response: dict, preferred_quality: str):
    """Pick a video-only + audio-only pair from ``adaptiveFormats``.

    Supports every quality the video offers (144p through 2160p and
    beyond); VISIONOS and IOS_PRODUCER return separate direct-URL
    fragmented MP4 streams that the downloader remuxes with mp4mux.
    """
    return _select_option(_adaptive_pairs(player_response), preferred_quality)


def select_stream(
    streams: list[VideoStream], preferred_quality: str
) -> VideoStream | None:
    """Pick one resolved stream by its exact quality label or nearest height."""
    if not streams:
        return None
    wanted = (preferred_quality or "best").strip().lower()
    if wanted == "best":
        return streams[0]
    for stream in streams:
        if (stream.quality_label or "").lower() == wanted:
            return stream
    target = quality_height(wanted)
    if not target:
        return streams[0]
    at_or_below = [
        stream
        for stream in streams
        if (quality_height(stream.quality_label) or stream.height) <= target
    ]
    if at_or_below:
        return at_or_below[0]
    above = [
        stream
        for stream in streams
        if (quality_height(stream.quality_label) or stream.height) > target
    ]
    return above[-1] if above else streams[0]
