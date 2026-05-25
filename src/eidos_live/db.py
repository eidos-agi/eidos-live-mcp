"""HTTP client for the live.eidosagi.com ingestion + read API.

Replaces the previous direct-Postgres module. All reads and writes flow
through the website's public API, which persists to a SQLite database on a
Railway persistent volume.

Environment:
    EIDOS_LIVE_URL          Base URL (default ``https://live.eidosagi.com``).
    EIDOS_LIVE_INGEST_TOKEN Shared secret; sent as ``X-Ingest-Token`` on writes.

This module is intentionally a thin facade over the HTTP endpoints. The server
module (:mod:`eidos_live.server`) validates and normalizes inputs; this file
cares only about the wire call.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://live.eidosagi.com"
_HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=15.0, write=15.0, pool=5.0)

_CLIENT: httpx.Client | None = None


def _base_url() -> str:
    return os.environ.get("EIDOS_LIVE_URL", DEFAULT_BASE_URL).rstrip("/")


def _ingest_token() -> str | None:
    return os.environ.get("EIDOS_LIVE_INGEST_TOKEN") or None


def get_client() -> httpx.Client:
    """Return a process-scoped httpx.Client.

    We keep a single synchronous client so keep-alive connections get reused
    across frequent ``log_progress`` calls during a benchmark.
    """
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.Client(timeout=_HTTP_TIMEOUT)
    return _CLIENT


def _url(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return _base_url() + path


def _ingest(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """POST {kind, payload} to /api/ingest."""
    token = _ingest_token()
    if not token:
        raise RuntimeError(
            "EIDOS_LIVE_INGEST_TOKEN is not set. Set it to the same value as "
            "the website's INGEST_TOKEN."
        )
    client = get_client()
    resp = client.post(
        _url("/api/ingest"),
        json={"kind": kind, "payload": payload},
        headers={"X-Ingest-Token": token, "Content-Type": "application/json"},
    )
    resp.raise_for_status()
    data = resp.json() if resp.content else {}
    if not isinstance(data, dict):
        return {"ok": True, "raw": data}
    return data


def _get(path: str, params: dict[str, Any] | None = None) -> Any:
    client = get_client()
    resp = client.get(_url(path), params=params or {})
    resp.raise_for_status()
    return resp.json() if resp.content else None


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def post_event(payload: dict[str, Any]) -> dict[str, Any]:
    return _ingest("event", payload)


def post_run_start(payload: dict[str, Any]) -> dict[str, Any]:
    return _ingest("run_start", payload)


def post_run_end(payload: dict[str, Any]) -> dict[str, Any]:
    return _ingest("run_end", payload)


def post_progress(payload: dict[str, Any]) -> dict[str, Any]:
    return _ingest("progress", payload)


def post_score(payload: dict[str, Any]) -> dict[str, Any]:
    return _ingest("score", payload)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_events(
    limit: int = 50, session_id: str | None = None
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"limit": limit}
    if session_id:
        params["session"] = session_id
    data = _get("/api/events", params=params)
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return data["events"]
    return []


def get_runs() -> list[dict[str, Any]]:
    data = _get("/api/runs")
    if isinstance(data, dict) and isinstance(data.get("runs"), list):
        return data["runs"]
    return []


def get_run(run_id: str) -> dict[str, Any] | None:
    try:
        data = _get(f"/api/runs/{run_id}")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise
    if isinstance(data, dict):
        return data
    return None


def get_run_events(run_id: str) -> list[dict[str, Any]]:
    data = _get(f"/api/runs/{run_id}/events")
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return data["events"]
    return []


def ping() -> dict[str, Any]:
    """Health check: a cheap GET against /api/events?limit=1."""
    client = get_client()
    url = _url("/api/events")
    resp = client.get(url, params={"limit": 1})
    resp.raise_for_status()
    return {
        "ok": True,
        "url": _base_url(),
        "status": resp.status_code,
    }
