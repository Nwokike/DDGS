from __future__ import annotations

import base64
import json
import logging
import re
import urllib.parse

import primp

from services.net_clients import primp_kwargs
from services.youtube.cipher_solver import _ALGO_CACHE, parse_decipher_algo
from services.youtube.format_parser import (
    VideoStream,
    _format_options,
    extract_video_id,
    select_stream,
)

logger = logging.getLogger(__name__)

_DEFAULT_API_KEY = base64.b64decode(
    "QUl6YVN5QU9fRkosU2xxVThRNFNURUhMR0NpbHdfWTlfMTFxY1c4"
).decode("utf-8")

# VISIONOS returns every adaptive quality (144p through 2160p/60fps/HDR)
# with direct URLs and accepts bounded Range requests for the whole file.
# IOS_PRODUCER is the fallback: H.264 video and AAC audio up to 1080p,
# also with range-friendly direct URLs. ANDROID 20.10.38 was dropped
# because YouTube's CDN now 403s larger ranges on its signed URLs.
_PLAYER_CLIENTS = (
    {
        "client": {
            "clientName": "VISIONOS",
            "clientVersion": "1.02",
            "deviceMake": "Apple",
            "deviceModel": "RealityDevice17,1",
            "osName": "visionOS",
            "osVersion": "26.5.23O471",
        },
        "headers": {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15",
            "X-YouTube-Client-Name": "101",
            "X-YouTube-Client-Version": "1.02",
        },
    },
    {
        "client": {
            "clientName": "IOS_PRODUCER",
            "clientVersion": "0.147.945",
            "deviceMake": "Apple",
            "deviceModel": "iPhone16,2",
            "osName": "iPhone",
            "osVersion": "18.3.2.22D82",
        },
        "headers": {
            "User-Agent": "com.google.ios.youtubeproducer/0.147.945 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)",
            "X-YouTube-Client-Name": "92",
            "X-YouTube-Client-Version": "0.147.945",
        },
    },
)

_NETWORK_ERRORS = (
    ValueError,
    TypeError,
    OSError,
    RuntimeError,
    ConnectionError,
    ImportError,
    primp.PrimpError,
)


async def _fetch_player_response(
    client: primp.AsyncClient,
    video_id: str,
    api_key: str,
    visitor_data: str | None,
    spec: dict,
) -> dict | None:
    context = dict(spec["client"])
    if visitor_data:
        context["visitorData"] = visitor_data
    payload = {
        "videoId": video_id,
        "context": {"client": context},
        "contentCheckOk": True,
        "racyCheckOk": True,
        "playbackContext": {
            "contentPlaybackContext": {"html5Preference": "HTML5_PREF_WANTS"}
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        **spec["headers"],
    }
    logger.info(
        "Calling InnerTube player API with %s client...",
        spec["client"]["clientName"],
    )
    res = await client.post(
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}",
        json=payload,
        headers=headers,
        follow_redirects=True,
    )
    if res.status_code != 200:
        logger.warning(
            "InnerTube %s returned HTTP %s",
            spec["client"]["clientName"],
            res.status_code,
        )
        return None
    return res.json()


async def list_youtube_streams(url: str) -> list[VideoStream]:
    """Return every downloadable quality a YouTube video offers.

    Streams are ordered highest quality first. Each carries direct
    video/audio URLs; when the video and audio are separate fragmented
    MP4 tracks, ``audio_url`` is set and the downloader remuxes them.
    Raises RuntimeError with YouTube's own reason when the video cannot
    be played or has no downloadable stream.
    """
    video_id = extract_video_id(url)
    if not video_id:
        logger.info("No YouTube video ID found in URL: %s", url)
        return []

    logger.info("Listing YouTube streams for video ID: %s", video_id)
    api_key = _DEFAULT_API_KEY
    visitor_data = None
    js_url = None
    html_player_response = None
    page_headers = {"Accept-Language": "en-US,en;q=0.9"}

    client_kwargs: dict = {
        "timeout": 10,
        "follow_redirects": True,
        "impersonate": "chrome_153",
        "impersonate_os": "random",
    }
    client_kwargs.update(primp_kwargs())
    async with primp.AsyncClient(**client_kwargs) as client:
        try:
            r = await client.get(
                f"https://www.youtube.com/watch?v={video_id}",
                headers=page_headers,
                follow_redirects=True,
            )
            if r.status_code == 200:
                html = r.text

                key_match = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"', html)
                if key_match:
                    api_key = key_match.group(1)

                visitor_match = re.search(r'"visitorData"\s*:\s*"([^"]+)"', html)
                if visitor_match:
                    visitor_data = visitor_match.group(1)

                js_match = re.search(r'src="([^"]+/base\.js)"', html)
                if not js_match:
                    js_match = re.search(r'"jsUrl"\s*:\s*"([^"]+)"', html)
                if not js_match:
                    js_match = re.search(
                        r"\/s\/player\/[\w-]+\/player_ias.vflset\/[\w-]+\/base\.js",
                        html,
                    )
                    if js_match:
                        js_url = f"https://www.youtube.com{js_match.group(0)}"
                else:
                    js_url = js_match.group(1)
                    if js_url.startswith("//"):
                        js_url = "https:" + js_url
                    elif js_url.startswith("/"):
                        js_url = "https://www.youtube.com" + js_url

                json_match = re.search(
                    r"ytInitialPlayerResponse\s*=\s*({.+?})\s*;", html
                )
                if not json_match:
                    json_match = re.search(
                        r"var\s+ytInitialPlayerResponse\s*=\s*({.+?});", html
                    )
                if json_match:
                    html_player_response = json.loads(json_match.group(1))
        except _NETWORK_ERRORS as e:
            logger.warning("Failed to extract details from watch page: %s", e)

        async def _resolve_format_url(fmt: dict) -> str | None:
            direct_url = fmt.get("url")
            if direct_url:
                return direct_url

            cipher = fmt.get("signatureCipher") or fmt.get("cipher")
            if not cipher:
                logger.error("Format has neither url nor signatureCipher")
                return None

            params = urllib.parse.parse_qs(cipher)
            scrambled_sig = params.get("s", [""])[0]
            base_url = params.get("url", [""])[0]
            sig_param = params.get("sp", ["sig"])[0]

            if not scrambled_sig or not base_url:
                logger.error("Failed to parse signatureCipher parameters")
                return None

            if not js_url:
                logger.error("base.js URL is missing, cannot decrypt signature")
                return None

            algo = _ALGO_CACHE.get(js_url)
            if not algo:
                try:
                    logger.info(
                        "Downloading base.js to compile decipher algorithm: %s",
                        js_url,
                    )
                    js_res = await client.get(
                        js_url, headers=page_headers, follow_redirects=True
                    )
                    if js_res.status_code == 200:
                        algo = parse_decipher_algo(js_res.text)
                        _ALGO_CACHE[js_url] = algo
                except _NETWORK_ERRORS:
                    logger.exception("Failed to compile decipher algorithm from base.js")

            if not algo:
                logger.error("Decipher algorithm is None, cannot resolve")
                return None

            logger.info("Deciphering signature cipher...")
            decrypted_sig = algo.run(scrambled_sig)
            parsed_url = urllib.parse.urlparse(base_url)
            query = urllib.parse.parse_qsl(parsed_url.query)
            query.append((sig_param, decrypted_sig))
            if not any(k == "ratebypass" for k, _ in query):
                query.append(("ratebypass", "yes"))
            return parsed_url._replace(query=urllib.parse.urlencode(query)).geturl()

        async def _streams_from_player(player_response: dict) -> list[VideoStream]:
            options = _format_options(player_response)
            if not options:
                return []
            streams: list[VideoStream] = []
            for video, audio in options:
                video_url = await _resolve_format_url(video["fmt"])
                if not video_url:
                    continue
                audio_url = ""
                if audio is not None:
                    audio_url = await _resolve_format_url(audio["fmt"]) or ""
                    if not audio_url:
                        continue
                streams.append(
                    VideoStream(
                        url=video_url,
                        mime_type=video["mime"],
                        ext=video["ext"],
                        quality_label=video["quality_label"]
                        or f"{video['height']}p",
                        itag=video["itag"],
                        height=video["height"],
                        audio_url=audio_url,
                    )
                )
            return streams

        last_reason = ""
        for spec in _PLAYER_CLIENTS:
            client_name = spec["client"]["clientName"]
            player_response = None
            try:
                player_response = await _fetch_player_response(
                    client, video_id, api_key, visitor_data, spec
                )
            except _NETWORK_ERRORS as e:
                logger.warning("InnerTube %s player request failed: %s", client_name, e)
            if not player_response:
                player_response = html_player_response
            if not player_response:
                continue

            playability = player_response.get("playabilityStatus", {})
            if playability.get("status") not in (None, "OK"):
                logger.warning(
                    "Playability warning (%s): %s - %s",
                    client_name,
                    playability.get("status"),
                    playability.get("reason"),
                )
                last_reason = playability.get("reason") or last_reason

            streams = await _streams_from_player(player_response)
            if streams:
                labels = ", ".join(stream.quality_label for stream in streams)
                logger.info(
                    "%s returned %d quality options: %s",
                    client_name,
                    len(streams),
                    labels,
                )
                return streams

        if last_reason:
            raise RuntimeError(f"YouTube: {last_reason}")
        raise RuntimeError("YouTube has no downloadable stream for this video")


async def resolve_youtube(
    url: str, preferred_quality: str = "best"
) -> VideoStream | None:
    """Resolve a YouTube URL to one direct, playable media stream."""
    streams = await list_youtube_streams(url)
    if not streams:
        return None
    stream = select_stream(streams, preferred_quality)
    if stream is not None:
        logger.info(
            "Selected format: quality=%s itag=%s%s",
            stream.quality_label,
            stream.itag,
            " + separate audio" if stream.audio_url else "",
        )
    return stream
