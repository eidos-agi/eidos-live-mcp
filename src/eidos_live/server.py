"""eidos-live FastMCP server.

Exposes tools for logging session events and benchmark telemetry to the
live.eidosagi.com dashboard. The MCP runs over stdio; all persistence flows
through the website's HTTP ingest API (SQLite on a Railway volume).

Hard constraints:
    * No LLM imports. This file never calls anthropic/openai/etc.
    * Soft deletes only -- enforced on the server side.
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import db
from .schema import VALID_ACTORS, VALID_EVENT_KINDS

mcp = FastMCP("eidos-live")


def _default_session_id() -> str:
    """Resolve a session id from env when a caller doesn't pass one.

    Order: EIDOS_SESSION_ID, CLAUDE_SESSION_ID, else 'ambient'.
    """
    return (
        os.environ.get("EIDOS_SESSION_ID")
        or os.environ.get("CLAUDE_SESSION_ID")
        or "ambient"
    )


def _normalize_kind(kind: str) -> str:
    k = (kind or "").strip().lower()
    if k not in VALID_EVENT_KINDS:
        raise ValueError(
            f"kind must be one of {sorted(VALID_EVENT_KINDS)}, got {kind!r}"
        )
    return k


def _normalize_actor(actor: str) -> str:
    a = (actor or "").strip().lower()
    if a not in VALID_ACTORS:
        raise ValueError(
            f"actor must be one of {sorted(VALID_ACTORS)}, got {actor!r}"
        )
    return a


def _trim_summary(summary: str) -> str:
    if not summary or not summary.strip():
        raise ValueError("summary is required and must be non-empty")
    s = summary.strip()
    # Dashboard feed expects a one-liner; soft-cap at 200 chars.
    if len(s) > 200:
        s = s[:197].rstrip() + "..."
    # Collapse newlines so a single event stays one line in the feed.
    return " ".join(s.splitlines())


# ---------------------------------------------------------------------------
# Tool: log_event
# ---------------------------------------------------------------------------


@mcp.tool()
def log_event(
    summary: str,
    kind: str = "action",
    actor: str = "claude",
    details: dict[str, Any] | None = None,
    icon: str | None = None,
    related_run: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Append a single event to the live activity feed.

    Args:
        summary: One-line description (< 200 chars, auto-trimmed).
        kind: 'action' | 'decision' | 'observation' | 'milestone'.
        actor: 'claude' | 'human' | 'system' | 'github' | 'thunder' | 'benchmark'.
        details: Optional structured payload, forwarded to the server.
        icon: Optional icon hint (e.g. 'rocket', 'flame', 'check').
        related_run: Optional run id linking this event to a benchmark run.
        session_id: Overrides env-derived session id if provided.

    Returns:
        Response envelope from the ingest API, typically {ok, id, kind}.
    """
    payload: dict[str, Any] = {
        "sessionId": session_id or _default_session_id(),
        "actor": _normalize_actor(actor),
        "kind": _normalize_kind(kind),
        "summary": _trim_summary(summary),
        "details": details or {},
    }
    if icon:
        payload["icon"] = icon
    if related_run:
        payload["relatedRun"] = related_run
    return db.post_event(payload)


# ---------------------------------------------------------------------------
# Tool: run_start
# ---------------------------------------------------------------------------


@mcp.tool()
def run_start(
    run_id: str,
    gpus: list[dict[str, Any]],
    models: list[str],
    prompt_label: str | None = None,
    note: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Record the start of a benchmark run and emit a milestone event.

    Args:
        run_id: Stable identifier for the run (caller chosen).
        gpus: List of GPU specs, e.g. [{'name': 'A100', 'vramGB': 80, ...}].
        models: Model ids being benchmarked, e.g. ['llama3.2:1b'].
        prompt_label: Optional human label for the prompt / suite.
        note: Free-form note stored with the run.
        session_id: Optional session id; otherwise env-derived.

    Returns:
        {ok, run, event}
    """
    if not run_id or not run_id.strip():
        raise ValueError("run_id is required")
    if not isinstance(gpus, list):
        raise ValueError("gpus must be a list of dicts")
    if not isinstance(models, list):
        raise ValueError("models must be a list of strings")

    sid = session_id or _default_session_id()
    run_payload: dict[str, Any] = {
        "runId": run_id,
        "gpus": gpus,
        "models": models,
        "sessionId": sid,
    }
    if prompt_label:
        run_payload["promptLabel"] = prompt_label
    if note:
        run_payload["note"] = note

    run_resp = db.post_run_start(run_payload)

    event_resp = db.post_event(
        {
            "sessionId": sid,
            "actor": "system",
            "kind": "milestone",
            "summary": _trim_summary(
                f"Run {run_id} started ({len(models)} models x {len(gpus)} gpus)"
            ),
            "details": {
                "run_id": run_id,
                "prompt_label": prompt_label,
                "gpus": gpus,
                "models": models,
            },
            "icon": "rocket",
            "relatedRun": run_id,
        }
    )
    return {"ok": True, "run": run_resp, "event": event_resp}


# ---------------------------------------------------------------------------
# Tool: run_end
# ---------------------------------------------------------------------------


@mcp.tool()
def run_end(
    run_id: str,
    status: str = "completed",
    note: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Mark a run as finished and emit a milestone event.

    Args:
        run_id: The run id started via ``run_start``.
        status: 'completed' | 'failed' | 'aborted' (or any caller-defined value).
        note: Optional closing note (appended to the run's note).
        session_id: Optional; falls back to env.

    Returns:
        {ok, run, event}
    """
    if not run_id or not run_id.strip():
        raise ValueError("run_id is required")

    run_payload: dict[str, Any] = {"runId": run_id, "status": status}
    if note:
        run_payload["note"] = note

    run_resp = db.post_run_end(run_payload)

    sid = session_id or _default_session_id()
    icon = "check" if status == "completed" else "flame"
    event_resp = db.post_event(
        {
            "sessionId": sid,
            "actor": "system",
            "kind": "milestone",
            "summary": _trim_summary(f"Run {run_id} ended ({status})"),
            "details": {"run_id": run_id, "status": status, "note": note},
            "icon": icon,
            "relatedRun": run_id,
        }
    )
    return {"ok": True, "run": run_resp, "event": event_resp}


# ---------------------------------------------------------------------------
# Tool: log_progress
# ---------------------------------------------------------------------------


@mcp.tool()
def log_progress(
    run_id: str,
    gpu_id: str,
    model: str,
    tok_per_sec: float,
    use_case: str | None = None,
    latency_ms: float | None = None,
    vram_used_mb: float | None = None,
    eval_idx: int | None = None,
    eval_total: int | None = None,
) -> dict[str, Any]:
    """Insert a single progress sample (time-series telemetry).

    Intended for frequent calls during a benchmark run. Returns the ingest
    API response envelope.
    """
    if not run_id or not gpu_id or not model:
        raise ValueError("run_id, gpu_id, and model are required")

    payload: dict[str, Any] = {
        "runId": run_id,
        "gpuId": gpu_id,
        "model": model,
        "tokPerSec": tok_per_sec,
    }
    if use_case is not None:
        payload["useCase"] = use_case
    if latency_ms is not None:
        payload["latencyMs"] = latency_ms
    if vram_used_mb is not None:
        payload["vramUsedMb"] = vram_used_mb
    if eval_idx is not None:
        payload["evalIdx"] = eval_idx
    if eval_total is not None:
        payload["evalTotal"] = eval_total

    return db.post_progress(payload)


# ---------------------------------------------------------------------------
# Tool: log_score
# ---------------------------------------------------------------------------


@mcp.tool()
def log_score(
    run_id: str,
    gpu_id: str,
    model: str,
    use_case: str,
    composite: float,
    dimensions: dict[str, Any] | None = None,
    test_case_id: str | None = None,
    tok_per_sec: float | None = None,
) -> dict[str, Any]:
    """Insert a final eval score for (run, gpu, model, use_case)."""
    if not run_id or not gpu_id or not model or not use_case:
        raise ValueError("run_id, gpu_id, model, and use_case are required")

    payload: dict[str, Any] = {
        "runId": run_id,
        "gpuId": gpu_id,
        "model": model,
        "useCase": use_case,
        "composite": composite,
    }
    if dimensions is not None:
        payload["dimensions"] = dimensions
    if test_case_id is not None:
        payload["testCaseId"] = test_case_id
    if tok_per_sec is not None:
        payload["tokPerSec"] = tok_per_sec

    return db.post_score(payload)


# ---------------------------------------------------------------------------
# Tool: recent_events
# ---------------------------------------------------------------------------


@mcp.tool()
def recent_events(
    limit: int = 50, session_id: str | None = None
) -> list[dict[str, Any]]:
    """Return the most recent events (newest first), optionally scoped to a session."""
    limit = max(1, min(int(limit), 500))
    return db.get_events(limit=limit, session_id=session_id)


# ---------------------------------------------------------------------------
# Tool: list_runs
# ---------------------------------------------------------------------------


@mcp.tool()
def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    """Return the most recent runs (newest first).

    ``limit`` is accepted for API compatibility; the server returns its
    configured page (currently 500 runs). Clients may slice the result.
    """
    _ = max(1, min(int(limit), 200))
    return db.get_runs()


# ---------------------------------------------------------------------------
# Tool: run_detail
# ---------------------------------------------------------------------------


@mcp.tool()
def run_detail(run_id: str) -> dict[str, Any]:
    """Return a run along with its scores and recent progress events.

    Shape:
        {
          "ok": True,
          "run": {...},
          "scores": [...],
          "progress": [...],
          "summary": {
              "progress_count": int,
              "score_count": int,
              "models": [...],
              "gpus":   [...],
          }
        }
    """
    if not run_id or not run_id.strip():
        raise ValueError("run_id is required")

    detail = db.get_run(run_id)
    if detail is None:
        return {"ok": False, "error": f"run {run_id!r} not found"}

    run = detail.get("run")
    scores = detail.get("scores", []) or []
    progress = db.get_run_events(run_id)

    models = sorted(
        {p.get("model", "") for p in progress}
        | {s.get("model", "") for s in scores}
    )
    gpus = sorted(
        {p.get("gpuId", "") for p in progress}
        | {s.get("gpuId", "") for s in scores}
    )

    return {
        "ok": True,
        "run": run,
        "progress": progress,
        "scores": scores,
        "summary": {
            "progress_count": len(progress),
            "score_count": len(scores),
            "models": [m for m in models if m],
            "gpus": [g for g in gpus if g],
        },
    }


# ---------------------------------------------------------------------------
# Tool: health
# ---------------------------------------------------------------------------


@mcp.tool()
def health() -> dict[str, Any]:
    """Check the dashboard API is reachable and the token works on reads."""
    try:
        info = db.ping()
        # Also do a trivial read to confirm the API is happy.
        events = db.get_events(limit=1)
        return {
            "ok": True,
            "url": info.get("url"),
            "status": info.get("status"),
            "latest_event_ts": events[0]["ts"] if events else None,
        }
    except Exception as exc:  # noqa: BLE001 - surface the error to the caller
        return {"ok": False, "error": str(exc)}


__all__ = [
    "mcp",
    "log_event",
    "run_start",
    "run_end",
    "log_progress",
    "log_score",
    "recent_events",
    "list_runs",
    "run_detail",
    "health",
]
