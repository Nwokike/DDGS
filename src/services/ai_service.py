"""AI service - embedded Kiri Router: discovery, catalog, credits, prompts.

Model choice is a client-ranked walk: `auto` in the picker means "the
ranked best right now" - the turn tries the active high/medium pool in
tier-then-latency order and only falls back to the router's literal
`auto` last, because its in-request failover is invisible to the app (a
dead upstream comes back as HTTP 200 with an empty stream and an
embedded error body, which used to cost every turn 1-3s of dead air).
A model that just failed is circuit-breakered out of the walk for five
minutes. The picker still shows the same catalog; an explicit pick is
always tried first, verbatim.

- Router discovery attaches to ANY Kiri router already listening in
  8082-8092 (the user's own instance) before starting our own from the
  live engine (run.py fetched from router.kiri.ng on every cold start,
  cached to user storage, never vendored: owner directive); embed
  only when none exists.
- The router is the ONLY AI source (owner: gateway dropped - "router
  only"). kani speaks its OpenAI wire through services.kani_backend;
  this module keeps discovery, the catalog, prompt builders, the credit
  exceptions and the streaming credit wrapper - no SSE parsing of its
  own.

Manual search/scraping never imports this module, so it can never spend
credits."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime

import httpx

from core.state import state
from services.engine import EngineUnavailable, load_engine

logger = logging.getLogger(__name__)

# ── Embedded/attached router ──────────────────────────────────────────────
ROUTER_HOST = "127.0.0.1"
ROUTER_BASE_PORT = 8082
ROUTER_SPAN = 10  # scan 8082..8092 for a running Kiri router before embedding
ROUTER_STICKY_COOLDOWN = 60.0  # cool-off after a router failure before retrying
# A full port-scan miss is remembered this long: the status watchdog ticks
# every 3s, and each miss would otherwise pay a serial 11-port scan.
PROBE_MISS_TTL = 30.0

# 1400 was an arbitrary ceiling on '2-6 sentences unless asked for more'
# answers; 2048 leaves room for the 'answer in detail' asks, and the
# empty-retry doubles it to 4096. Free models - the cost is latency only.
ANSWER_MAX_TOKENS = 2048
TEMPERATURE = 0.4


class AIUnavailable(Exception):
    """No AI source could answer - callers degrade silently."""


class AIMidStream(Exception):
    """The source died after tokens were delivered - partial answer, no retry."""


class NotEnoughCredits(Exception):
    """Raised before any call when the local reserve fails."""

    def __init__(self, balance: int):
        self.balance = balance
        super().__init__(f"AI credits exhausted ({balance} left)")


# ── Router lifecycle: discover-and-attach, else embed ─────────────────────

_router_server = None  # only set when WE embedded it
_router_port: int | None = None
_router_lock = threading.Lock()
_router_failed_until = 0.0
_catalog: list[dict] = []  # snapshot of models ACTIVE at fetch/attach time
_catalog_fetched_at: float = 0.0  # 0 until the first successful /v1/models
_probe_miss_until = 0.0  # monotonic deadline of the last full-miss scan
_router_ensure_lock: asyncio.Lock | None = None
_router_ensure_loop: asyncio.AbstractEventLoop | None = None


def _hint(entry: dict) -> str:
    """Human hint: latency + rate-limit info from the router catalog."""
    parts: list[str] = []
    latency = entry.get("latency_ms")
    if isinstance(latency, int) and latency >= 0:
        parts.append(f"{latency}ms" if latency < 1000 else f"{latency / 1000:.1f}s")
    rate = entry.get("rate_hint") or {}
    if isinstance(rate, dict) and rate.get("label"):
        parts.append(str(rate["label"]))
    status = str(entry.get("status") or "active")
    if status == "rate limited":
        parts.append("rate limited right now")
    elif status == "failed":
        parts.append("failing right now")
    if entry.get("id") == "auto" and not parts:
        parts.append("Rotates across available models")
    return " · ".join(parts) or "free tier"


# Tiers the picker is allowed to show or try. "low"/"minimal" exist in
# the catalog but are too flaky to spend a turn on; they stay out of
# both the picker and the fallback pool.
PICKABLE_TIERS = ("high", "medium")


def _tier(entry: dict) -> str:
    rate = entry.get("rate_hint") or {}
    tier = str(rate.get("tier") or "").lower() if isinstance(rate, dict) else ""
    return tier or "low"


def snapshot_models() -> list[dict]:
    """Pickable models only: auto first, then active high/medium by latency.

    The catalog keeps everything the router reports; this is what the
    picker and any other chooser may offer. Low/minimal tiers stay out
    of both display and fallback, so the app never proposes (or walks
    to) a model it would refuse to bill a turn on.
    """
    return [
        {
            "id": m.get("id"),
            "hint": _hint(m),
            "status": m.get("status", "active"),
            "tier": _tier(m),
        }
        for m in pickable_models()
    ]


def pickable_models() -> list[dict]:
    """Models the picker may offer: auto, plus active high/medium tiers.
    Falls back to low/minimal if no high/medium models are available."""
    out: list[dict] = []
    for m in _catalog:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        if mid.lower() == "auto":
            out.append(m)
            continue
        if str(m.get("status") or "active") != "active":
            continue
        if _tier(m) in PICKABLE_TIERS:
            out.append(m)
    
    # Fallback: if no high/medium models found, include active low/minimal models
    if len(out) <= 1:  # only "auto" or empty
        for m in _catalog:
            mid = str(m.get("id") or "")
            if not mid or mid.lower() == "auto":
                continue
            if str(m.get("status") or "active") != "active":
                continue
            if _tier(m) not in PICKABLE_TIERS:
                out.append(m)
    return out


def candidate_models(*, exclude: tuple[str, ...] = ()) -> list[str]:
    """Fallback order: high tier first, then medium, each by latency.

    "auto" is the router's own pick, never a fallback candidate. An
    explicit exclude skips models that just failed this turn, and an
    open circuit breaker (mark_model_failed) skips a model that failed
    recently - one sick upstream must not be re-tried on every turn.
    When all high and medium candidates are exhausted or failed, falls
    back to low and minimal tiers at the tail so turns can still succeed.
    """
    skipped = {str(e) for e in exclude}
    ranked: list[tuple[int, int, str]] = []
    for m in _catalog:
        mid = str(m.get("id") or "")
        if not mid or mid.lower() == "auto" or mid in skipped:
            continue
        if str(m.get("status") or "active") != "active":
            continue
        if model_circuit_open(mid):
            continue
        tier = _tier(m)
        if tier not in PICKABLE_TIERS:
            continue
        lat = m.get("latency_ms")
        ranked.append(
            (
                0 if tier == "high" else 1,
                lat if isinstance(lat, int) else 10**9,
                mid,
            )
        )
    ranked.sort()
    result = [mid for _, _, mid in ranked]

    # LAST RESORT: when every high/medium model is rate-limited, failed, or
    # absent, the retry walk must still have somewhere to go - append the
    # low/minimal tier at the END (never ahead of a healthy high/medium).
    tail: list[tuple[int, int, str]] = []
    for m in _catalog:
        mid = str(m.get("id") or "")
        if not mid or mid.lower() == "auto" or mid in skipped:
            continue
        if str(m.get("status") or "active") != "active":
            continue
        if _tier(m) in PICKABLE_TIERS or mid in result:
            continue
        # If we have healthy high/medium models, respect circuit breaker on low models.
        # If we have NO high/medium models at all, bypass breaker to give the turn a chance.
        if result and model_circuit_open(mid):
            continue
        tier = _tier(m)
        lat = m.get("latency_ms")
        tail.append(
            (
                2 if tier == "low" else 3,
                lat if isinstance(lat, int) else 10**9,
                mid,
            )
        )
    tail.sort()
    result.extend(mid for _, _, mid in tail)
    return result


def serving_model() -> str:
    """The model that will actually answer right now.

    The user's pick when the router still offers it, otherwise the ranked
    head of the pool - tier first, then gateway latency.
    """
    chosen = str(getattr(state, "ai_model", "") or "").strip()
    if chosen.lower() == "auto":
        chosen = ""
    pool = candidate_models()
    if chosen and any(m.lower() == chosen.lower() for m in pool):
        return chosen
    if pool:
        return pool[0]
    return ""


def adopt_default_model() -> str:
    """Make `serving_model()` the saved pick when nothing valid is saved.

    Returns the id now in force.
    """
    model = serving_model()
    if model and model != str(getattr(state, "ai_model", "") or ""):
        state.ai_model = model
    return model


# Per-model circuit breaker: a model that just failed (429/5xx/timeout/
# empty output) is skipped by the fallback pool for this long. The
# user's explicit pick is always honored first - only the WALK skips
# open breakers - and the router's `auto` is never breakered (it is the
# last resort and the router rotates it server-side).
MODEL_CIRCUIT_TTL = 300.0
_model_failed_until: dict[str, float] = {}


def mark_model_failed(model_id: str) -> None:
    """Open the circuit for one model after a walk-worthy failure."""
    if model_id and model_id.lower() != "auto":
        _model_failed_until[model_id] = time.monotonic() + MODEL_CIRCUIT_TTL


def model_circuit_open(model_id: str) -> bool:
    """True while a recent failure keeps this model out of the walk."""
    return _model_failed_until.get(model_id, 0.0) > time.monotonic()


def turn_candidates(chosen: str) -> list[str]:
    """The order a turn walks its candidates.

    An explicit pick goes first, verbatim. `auto` means "the ranked best
    right now": the tier-then-latency pool leads and the router's own
    `auto` rides last as the final resort - it may still reach a model
    the catalog missed, but it no longer gets the first 1-3s of every
    turn to return an empty 200.
    """
    pool = candidate_models()
    if str(chosen or "").strip().lower() == "auto":
        return [*pool, "auto"]
    return [chosen, *[m for m in pool if m != chosen]]


def model_hint(model_id: str) -> str:
    for entry in _catalog:
        if entry.get("id") == model_id:
            return _hint(entry)
    return ""


async def _probe_existing_router() -> int | None:
    """Scan 8082..8092 for a live Kiri router (ours or the user's own).

    A full miss is remembered for PROBE_MISS_TTL so the 3-second status
    watchdog stops paying a serial 11-port scan (up to ~5.5s of refused
    sockets) on every tick while nothing is listening.
    """
    global _probe_miss_until
    if time.monotonic() < _probe_miss_until:
        return None
    try:
        async with httpx.AsyncClient(http2=False) as client:
            for port in range(ROUTER_BASE_PORT, ROUTER_BASE_PORT + ROUTER_SPAN + 1):
                try:
                    resp = await client.get(
                        f"http://{ROUTER_HOST}:{port}/health", timeout=0.5
                    )
                    if (
                        resp.status_code == 200
                        and resp.json().get("adapter") == "kiri-router"
                    ):
                        _probe_miss_until = 0.0
                        return port
                except Exception:
                    pass  # closed port or not a router - keep scanning
    except Exception as exc:
        # A broken probe (client construction: the Android CA crash escaped
        # here and killed the picker callback) is NOT a miss. Never poison
        # the miss-TTL from one and never let it reach the caller.
        logger.debug("router scan failed: %r", exc)
        return None
    _probe_miss_until = time.monotonic() + PROBE_MISS_TTL
    return None


async def probe_router() -> tuple[str, int | None]:
    """Report the router's live status without starting anything.

    Returns (status, port) where status is one of:
      ready        attached and answering /health
      stopped      a port was known but nothing is answering now
      unavailable  no router, and none is embedded
      starting     embedded server is coming up but not yet healthy

    The picker turns this into an honest label, so an empty list during
    discovery reads as "still starting" rather than as a broken app.
    """
    with _router_lock:
        port = _router_port
    if port is None:
        # Cheap probe only: never embed a server just to report status.
        found = await _probe_existing_router()
        if found is None:
            return ("unavailable", None)
        return ("ready", found)
    try:
        async with httpx.AsyncClient(http2=False) as client:
            resp = await client.get(f"http://{ROUTER_HOST}:{port}/health", timeout=2.0)
        if resp.status_code == 200:
            return ("ready", port)
    except Exception as exc:
        logger.debug("router health probe failed on %s: %r", port, exc)
    return ("stopped", port)


def _router_ensure_guard() -> asyncio.Lock:
    """One lock per running event loop: concurrent callers embed once."""
    global _router_ensure_lock, _router_ensure_loop
    loop = asyncio.get_running_loop()
    if _router_ensure_lock is None or _router_ensure_loop is not loop:
        _router_ensure_lock = asyncio.Lock()
        _router_ensure_loop = loop
    return _router_ensure_lock


async def ensure_router(*, verify: bool = False) -> int | None:
    """Attach to a running Kiri router, or embed one. Returns its port.

    `verify=True` health-checks the port we already hold before trusting
    it. Without it a stale port is returned forever, which made the
    picker's "Start router" action look like it did nothing. The picker
    calls it with verify=True; the normal request path does not, because
    paying a 2s probe on every turn is not worth it.

    Serialized per event loop: startup catalog refresh, the watchdog and a
    turn can call this at once; without the lock both pass the probe before
    either embeds and a second listener lands on the next port.
    """
    async with _router_ensure_guard():
        return await _ensure_router(verify=verify)


async def _ensure_router(verify: bool) -> int | None:
    global _router_server, _router_port, _probe_miss_until
    with _router_lock:
        if _router_port is not None:
            known = _router_port
        else:
            known = None
    if known is not None:
        if not verify:
            return known
        status, _port = await probe_router()
        if status == "ready":
            return known
        # The port is dead. Forget it so the normal attach path runs again.
        with _router_lock:
            if _router_port == known:
                _router_port = None
        # A just-forgotten port must be rescanned for real: our own server
        # may still be listening, and a stale miss-TTL shortcut returning
        # None here is what double-embedded 8082 and 8083 in the field log.
        _probe_miss_until = 0.0
        logger.info("AI router on %s is gone; re-attaching", known)

    # Publish "starting" before the slow parts so the picker can say so.
    _publish_status("starting", None)

    existing = await _probe_existing_router()
    if existing is None:
        # The full scan found nobody: if we still hold an embedded server
        # object it is genuinely dead. Close it before starting a new one
        # so a re-embed can never leak the previous listener.
        stop_router()
    if existing is not None:
        _router_port = existing
        _publish_status("ready", existing)
        logger.info("AI router: attached to existing instance on %d", existing)
        return existing

    try:
        engine, how = await load_engine()
        logger.info("AI router: engine %s", how)
        server, port = engine.acquire_server(ROUTER_BASE_PORT, ROUTER_SPAN)
        if server is None:
            # Raced with another Kiri instance on the wanted port - attach.
            _router_port = port
            _probe_miss_until = 0.0  # someone is listening: rescan live
            _publish_status("ready", port)
            logger.info("AI router: attached to instance on %d", port)
            return port
        server.access_log = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with _router_lock:
            _router_server, _router_port = server, port
        _probe_miss_until = 0.0  # our own server now listens: rescan live
        _publish_status("ready", port)
        logger.info("AI router: embedded on %s:%d", ROUTER_HOST, port)
        return port
    except EngineUnavailable as exc:
        # No engine and no cache: honest label. The next turn then reports
        # unavailable - there is no second source (owner: router only).
        logger.warning("AI router: %s", exc)
        _publish_status("unavailable", None)
        return None
    except SystemExit:
        logger.warning(
            "AI router: no free port in %d..%d",
            ROUTER_BASE_PORT,
            ROUTER_BASE_PORT + ROUTER_SPAN,
        )
        _publish_status("unavailable", None)
        return None
    except Exception as exc:
        logger.warning("AI router: failed to start: %r", exc)
        _publish_status("unavailable", None)
        return None


def _publish_status(status: str, port: int | None) -> None:
    """Write router lifecycle to observable state, only on a real change.

    The watchdog ticks every 3 seconds; assigning unconditionally would
    repaint the whole UI on every tick for no reason.
    """
    from core.state import state

    if getattr(state, "ai_router_status", None) != status or (
        getattr(state, "ai_router_port", None) != port
    ):
        state.ai_router_status = status
        state.ai_router_port = port


def stop_router() -> None:
    """Stop ONLY an embedded router (never the user's own instance)."""
    global _router_server, _router_port
    with _router_lock:
        server, _router_server = _router_server, None
        _router_port = None
    if server is not None:
        try:
            server.shutdown()
            server.server_close()
            logger.info("AI router: stopped embedded instance")
        except Exception:
            pass
        _publish_status("stopped", None)


def shutdown() -> None:
    stop_router()


def _mark_router_failed() -> None:
    global _router_failed_until
    _router_failed_until = time.monotonic() + ROUTER_STICKY_COOLDOWN
    # The picker must not keep saying "ready" while the loopback that
    # just died cools down.
    with _router_lock:
        port = _router_port
    _publish_status("starting", port)


_hot_calls = 0


async def _router_base() -> str | None:
    global _router_failed_until, _hot_calls
    if time.monotonic() < _router_failed_until:
        # The blackout is for a dead loopback. If the router answers a
        # health check right now, the blackout ends immediately instead
        # of blocking a restarted router for the rest of the 60s.
        with _router_lock:
            port = _router_port
        if port is None:
            return None
        try:
            async with httpx.AsyncClient(http2=False) as client:
                resp = await client.get(
                    f"http://{ROUTER_HOST}:{port}/health", timeout=1.0
                )
            if resp.status_code != 200:
                return None
        except Exception:
            return None
        _router_failed_until = 0.0
        logger.info("AI router recovered; blackout lifted early")
    # The hot path trusts the remembered port with no probe: the 3s
    # watchdog owns liveness, and a dead port surfaces as a request
    # failure, which invalidates it through _mark_router_failed. Probing
    # here stacked a burst of health checks onto every turn.
    _hot_calls += 1
    port = await ensure_router()
    if port is None:
        return None
    return f"http://{ROUTER_HOST}:{port}/v1"


# ── Model catalog (picker display only - never used to pick) ──────────────


async def _fetch_catalog(client: httpx.AsyncClient, base: str) -> list[dict]:
    """Refresh the picker's snapshot of ACTIVE chat-completion models.

    This feeds snapshot_models() for the model picker and nothing else.
    The request path never consults it: model choice belongs to the router.
    """
    global _catalog, _catalog_fetched_at
    data: list[dict] = []
    for attempt in range(2):
        try:
            resp = await client.get(f"{base}/models", timeout=30.0)
            data = resp.json().get("data", [])
            break
        except Exception as exc:
            logger.warning(
                "AI router: model catalog failed (attempt %d): %r", attempt + 1, exc
            )
            if attempt == 0:
                await asyncio.sleep(1.0)
    if not data:
        return _catalog
    # Recorded even when nothing is chat-eligible, so the picker can tell
    # "not fetched yet" from "fetched, and there are no chat models".
    _catalog_fetched_at = time.monotonic()
    _catalog = [
        m
        for m in data
        if m.get("id")
        and str(m.get("status") or "active") == "active"
        and "chat.completion" in str(m.get("endpoint_type") or "")
    ]
    _catalog.sort(
        key=lambda m: (
            0 if str(m.get("id")).lower() == "auto" else 1,
            m.get("latency_ms") if isinstance(m.get("latency_ms"), int) else 10**9,
        )
    )
    adopt_default_model()
    return _catalog


async def refresh_catalog() -> list[dict]:
    """Attach if needed, then pull a fresh active-model snapshot (picker)."""
    try:
        port = await ensure_router()
        if port is None:
            return snapshot_models()
        async with httpx.AsyncClient(http2=False) as client:
            await _fetch_catalog(client, f"http://{ROUTER_HOST}:{port}/v1")
    except Exception as exc:
        logger.warning("catalog refresh failed: %r", exc)
    return snapshot_models()


def catalog_age() -> float:
    return 0.0 if not _catalog_fetched_at else time.monotonic() - _catalog_fetched_at


def catalog_stale() -> bool:
    return catalog_age() >= 300.0


# ── SSE consumption with tool_calls assembly ──────────────────────────────


async def stream_chat(
    messages: list[dict],
    cost: int,
    on_token: Callable[[str], None],
    model: str | None = None,
    max_tokens: int | None = None,
) -> dict:
    """Single-shot metered call (cost 0 = free passive; >0 = reserve/settle).

    The engine is kani_backend (imported here, not at module top: it
    imports this module for the router base and the shared exceptions).
    """
    from services import kani_backend

    credits = getattr(state, "credit_service", None)
    if cost <= 0:
        # Free passive calls (search overview, page summary) skip credits.
        return await kani_backend.complete(
            messages, on_token, model=model, max_tokens=max_tokens
        )
    if credits is None:
        raise AIUnavailable("Assistant credits are unavailable right now.")
    tx_id = await credits.reserve(cost)
    if tx_id is None:
        raise NotEnoughCredits(await credits.get_balance())
    try:
        result = await kani_backend.complete(
            messages, on_token, model=model, max_tokens=max_tokens
        )
        await credits.commit(tx_id)
    except AIMidStream:
        # Tokens were delivered - charge fairly.
        await credits.commit(tx_id)
        raise
    except BaseException:
        try:
            await credits.rollback(tx_id)
        except Exception:
            logger.exception("credit rollback failed (tx=%s)", tx_id)
        raise
    return {"served_by": result.get("served_by", "router")}


# ── Prompt builders + response parsing ────────────────────────────────────


def _clock_line() -> str:
    """What day it is, as a human would say it.

    The model's training data ends well before today, so a prompt asking
    what happened "this week" was answered from its knowledge cutoff and
    confidently returned last year's news. One line at the top of the
    system prompt removes the whole class of stale-date answers.
    """
    moment = datetime.now().astimezone()
    offset = moment.strftime("%z")
    if len(offset) == 5:  # +0100 -> +01:00
        offset = f"{offset[:3]}:{offset[3:]}"
    zone = moment.tzname() or "local"
    return (
        f"Current date and time: {moment.strftime('%Y-%m-%d %H:%M:%S')} "
        f"({offset} {zone}, {moment.strftime('%A')}). "
        "Treat 'today', 'this week' and 'recently' relative to THIS "
        "timestamp, never your training data."
    )


def with_clock(system_prompt: str) -> str:
    """Prepend the clock line to a system prompt."""
    base = (system_prompt or "").strip()
    return _clock_line() + "\n\n" + base


def build_overview_messages(query: str, sources: list[dict]) -> list[dict]:
    """Passive answer-over-snippets prompt for the search-results overview."""
    numbered = "\n".join(
        f"[{i + 1}] {s.get('title', '')} - {s.get('url', '')}\n    {s.get('snippet', '')}"
        for i, s in enumerate(sources[:8])
    )
    system = (
        "You are DDGS AI. Answer the question ONLY from the numbered sources. "
        "Cite claims with [n] matching the source numbers. 2-5 direct sentences. "
        "End with a final line exactly in this form:\n"
        "RELATED: query one | query two | query three"
    )
    return [
        {"role": "system", "content": with_clock(system)},
        {"role": "user", "content": f"Sources:\n{numbered}\n\nQuestion: {query}"},
    ]


def build_summary_messages(title: str, content: str) -> list[dict]:
    """Page summarization prompt (content already extracted locally)."""
    system = (
        "You are DDGS AI. Summarize the page below in at most 5 tight bullets, "
        "then one short takeaway line. Facts only, no preamble, no citations."
    )
    # 24k chars: a long article keeps its tail before '5 bullets' is asked.
    body = content[:24000]
    return [
        {"role": "system", "content": with_clock(system)},
        {"role": "user", "content": f"Title: {title}\n\n{body}"},
    ]


_RELATED_RE = re.compile(r"\n?\s*RELATED:\s*(.+)\s*$", re.IGNORECASE | re.DOTALL)
_CITE_RE = re.compile(r"\[(\d{1,2})\]")


def parse_related(text: str) -> tuple[str, list[str]]:
    """Split the trailing RELATED: line off an answer. Returns (clean, queries)."""
    match = _RELATED_RE.search(text)
    if not match:
        return text.strip(), []
    clean = text[: match.start()].strip()
    queries = [q.strip() for q in match.group(1).split("|") if q.strip()][:4]
    return clean, queries


def link_citations(text: str, urls: list[str]) -> str:
    """Rewrite bare [n] citations into markdown links so they tap through."""

    def _sub(match: re.Match) -> str:
        idx = int(match.group(1))
        if 1 <= idx <= len(urls) and urls[idx - 1]:
            return f"[{idx}]({urls[idx - 1]})"
        return match.group(0)

    return _CITE_RE.sub(_sub, text)
