"""Lightweight dataclasses mirroring the Postgres tables.

These are documentation + helpers for constructing payloads; the MCP tools
accept plain dicts/primitives so the wire format stays trivial.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


# ---- events ----------------------------------------------------------------

EventKind = str  # 'action' | 'decision' | 'observation' | 'milestone'
EventActor = str  # 'claude' | 'human' | 'system'


@dataclass
class Event:
    id: int | None = None
    ts: datetime | None = None
    session_id: str = ""
    actor: EventActor = "claude"
    kind: EventKind = "action"
    summary: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    icon: str | None = None
    related_run: str | None = None
    deleted_at: datetime | None = None


# ---- runs ------------------------------------------------------------------


@dataclass
class GpuSpec:
    name: str
    type: str | None = None
    vram_gb: float | None = None
    cost_per_hour: float | None = None


@dataclass
class Run:
    id: str = ""
    started_at: datetime | None = None
    ended_at: datetime | None = None
    status: str = "running"  # 'running' | 'completed' | 'failed' | 'aborted'
    session_id: str | None = None
    prompt_label: str | None = None
    gpus: list[dict[str, Any]] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    note: str | None = None
    deleted_at: datetime | None = None


# ---- progress --------------------------------------------------------------


@dataclass
class Progress:
    id: int | None = None
    ts: datetime | None = None
    run_id: str = ""
    gpu_id: str = ""
    model: str = ""
    use_case: str | None = None
    tok_per_sec: float | None = None
    latency_ms: float | None = None
    vram_used_mb: float | None = None
    eval_idx: int | None = None
    eval_total: int | None = None


# ---- scores ----------------------------------------------------------------


@dataclass
class Score:
    id: int | None = None
    run_id: str = ""
    gpu_id: str = ""
    model: str = ""
    use_case: str = ""
    test_case_id: str | None = None
    composite: float | None = None
    dimensions: dict[str, Any] | None = None
    tok_per_sec: float | None = None
    recorded_at: datetime | None = None


VALID_EVENT_KINDS = {"action", "decision", "observation", "milestone"}
VALID_ACTORS = {"claude", "human", "system"}
