"""eidos-live FastMCP server.

Exposes tools for logging session events and benchmark telemetry to Postgres.
The MCP runs over stdio; a separate dashboard service reads from Postgres.

Hard constraints:
    * No LLM imports. This file never calls anthropic/openai/etc.
    * Soft deletes only — reads filter on deleted_at IS NULL.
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
        actor: 'claude' | 'human' | 'system'.
        details: Optional structured payload stored as jsonb.
        icon: Optional icon hint (e.g. 'rocket', 'flame', 'check').
        related_run: Optional run id linking this event to a benchmark run.
        session_id: Overrides env-derived session id if provided.

    Returns:
        The inserted event row as a dict.
    """
    row = db.insert_event(
        session_id=session_id or _default_session_id(),
        actor=_normalize_actor(actor),
        kind=_normalize_kind(kind),
        summary=_trim_summary(summary),
        details=details or {},
        icon=icon,
        related_run=related_run,
    )
    return {"ok": True, "event": row}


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
        gpus: List of GPU specs, e.g. [{'name': 'A100', 'vram_gb': 80, ...}].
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
    run = db.insert_run(
        run_id=run_id,
        gpus=gpus,
        models=models,
        session_id=sid,
        prompt_label=prompt_label,
        note=note,
    )
    event = db.insert_event(
        session_id=sid,
        actor="system",
        kind="milestone",
        summary=f"Run {run_id} started ({len(models)} models x {len(gpus)} gpus)",
        details={
            "run_id": run_id,
            "prompt_label": prompt_label,
            "gpus": gpus,
            "models": models,
        },
        icon="rocket",
        related_run=run_id,
    )
    return {"ok": True, "run": run, "event": event}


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
        {ok, run, event} — or {ok: False} if run not found.
    """
    if not run_id or not run_id.strip():
        raise ValueError("run_id is required")

    updated = db.update_run_end(run_id=run_id, status=status, note=note)
    if updated is None:
        return {"ok": False, "error": f"run {run_id!r} not found or soft-deleted"}

    sid = session_id or updated.get("session_id") or _default_session_id()
    icon = "check" if status == "completed" else "flame"
    event = db.insert_event(
        session_id=sid,
        actor="system",
        kind="milestone",
        summary=f"Run {run_id} ended ({status})",
        details={"run_id": run_id, "status": status, "note": note},
        icon=icon,
        related_run=run_id,
    )
    return {"ok": True, "run": updated, "event": event}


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

    Intended for frequent calls during a benchmark run. Returns the inserted row.
    """
    if not run_id or not gpu_id or not model:
        raise ValueError("run_id, gpu_id, and model are required")

    row = db.insert_progress(
        run_id=run_id,
        gpu_id=gpu_id,
        model=model,
        tok_per_sec=tok_per_sec,
        use_case=use_case,
        latency_ms=latency_ms,
        vram_used_mb=vram_used_mb,
        eval_idx=eval_idx,
        eval_total=eval_total,
    )
    return {"ok": True, "progress": row}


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
    """Insert a final eval score for (run, gpu, model, use_case).

    ``dimensions`` is the freeform per-dimension breakdown, e.g.
    ``{"correctness": 0.9, "completeness": 0.8, "format_quality": 1.0, "conciseness": 0.7}``.
    """
    if not run_id or not gpu_id or not model or not use_case:
        raise ValueError("run_id, gpu_id, model, and use_case are required")

    row = db.insert_score(
        run_id=run_id,
        gpu_id=gpu_id,
        model=model,
        use_case=use_case,
        composite=composite,
        dimensions=dimensions,
        test_case_id=test_case_id,
        tok_per_sec=tok_per_sec,
    )
    return {"ok": True, "score": row}


# ---------------------------------------------------------------------------
# Tool: recent_events
# ---------------------------------------------------------------------------


@mcp.tool()
def recent_events(
    limit: int = 50, session_id: str | None = None
) -> list[dict[str, Any]]:
    """Return the most recent events (newest first), optionally scoped to a session."""
    limit = max(1, min(int(limit), 500))
    return db.select_recent_events(limit=limit, session_id=session_id)


# ---------------------------------------------------------------------------
# Tool: list_runs
# ---------------------------------------------------------------------------


@mcp.tool()
def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    """Return the most recent runs (newest first)."""
    limit = max(1, min(int(limit), 200))
    return db.select_recent_runs(limit=limit)


# ---------------------------------------------------------------------------
# Tool: run_detail
# ---------------------------------------------------------------------------


@mcp.tool()
def run_detail(run_id: str) -> dict[str, Any]:
    """Return a run along with its aggregated progress + scores.

    Shape:
        {
          "run": {...},
          "progress": [{...}, ...],   # chronological
          "scores":   [{...}, ...],   # chronological
          "summary":  {
              "progress_count": int,
              "score_count": int,
              "models": [str, ...],
              "gpus":   [str, ...],
          }
        }
    """
    if not run_id or not run_id.strip():
        raise ValueError("run_id is required")

    run = db.select_run(run_id)
    if run is None:
        return {"ok": False, "error": f"run {run_id!r} not found"}

    progress = db.select_progress_for_run(run_id)
    scores = db.select_scores_for_run(run_id)

    models = sorted({p["model"] for p in progress} | {s["model"] for s in scores})
    gpus = sorted({p["gpu_id"] for p in progress} | {s["gpu_id"] for s in scores})

    return {
        "ok": True,
        "run": run,
        "progress": progress,
        "scores": scores,
        "summary": {
            "progress_count": len(progress),
            "score_count": len(scores),
            "models": models,
            "gpus": gpus,
        },
    }


# ---------------------------------------------------------------------------
# Tool: health
# ---------------------------------------------------------------------------


@mcp.tool()
def health() -> dict[str, Any]:
    """Check DB connectivity and return current event count."""
    try:
        ok = db.ping()
        count = db.count_active_events()
        return {
            "ok": bool(ok),
            "db": "connected" if ok else "error",
            "event_count": count,
        }
    except Exception as exc:  # noqa: BLE001 - surface the error to the caller
        return {"ok": False, "db": "error", "error": str(exc)}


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
