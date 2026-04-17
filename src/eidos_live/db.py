"""Postgres connection pool + query helpers for eidos-live.

All writes respect the soft-delete convention. Reads filter out rows where
``deleted_at IS NOT NULL``. Connection strings come from ``DATABASE_URL``.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_POOL: ConnectionPool | None = None


def _dsn() -> str:
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError(
            "DATABASE_URL is not set. Point it at your Postgres instance, "
            "e.g. postgresql://user:pass@host:5432/eidos_live"
        )
    return dsn


def get_pool() -> ConnectionPool:
    """Return (lazily creating) the module-level connection pool."""
    global _POOL
    if _POOL is None:
        _POOL = ConnectionPool(
            conninfo=_dsn(),
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=True,
        )
    return _POOL


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    """Yield a pooled connection; commit on success, rollback on error."""
    pool = get_pool()
    with pool.connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def _json(value: Any) -> str:
    """Serialize dicts/lists to JSON text for jsonb columns."""
    return json.dumps(value, default=_json_default)


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def _row_to_jsonable(row: dict[str, Any]) -> dict[str, Any]:
    """Convert datetimes to ISO strings so the row can be returned via MCP JSON."""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


# ---- events ----------------------------------------------------------------


def insert_event(
    *,
    session_id: str,
    actor: str,
    kind: str,
    summary: str,
    details: dict[str, Any] | None = None,
    icon: str | None = None,
    related_run: str | None = None,
) -> dict[str, Any]:
    sql = """
        INSERT INTO events (session_id, actor, kind, summary, details, icon, related_run)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
        RETURNING id, ts, session_id, actor, kind, summary, details, icon, related_run
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                session_id,
                actor,
                kind,
                summary,
                _json(details or {}),
                icon,
                related_run,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return _row_to_jsonable(row)


def select_recent_events(
    *, limit: int = 50, session_id: str | None = None
) -> list[dict[str, Any]]:
    if session_id:
        sql = """
            SELECT id, ts, session_id, actor, kind, summary, details, icon, related_run
            FROM events
            WHERE deleted_at IS NULL AND session_id = %s
            ORDER BY ts DESC
            LIMIT %s
        """
        params: tuple[Any, ...] = (session_id, limit)
    else:
        sql = """
            SELECT id, ts, session_id, actor, kind, summary, details, icon, related_run
            FROM events
            WHERE deleted_at IS NULL
            ORDER BY ts DESC
            LIMIT %s
        """
        params = (limit,)

    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return [_row_to_jsonable(r) for r in cur.fetchall()]


# ---- runs ------------------------------------------------------------------


def insert_run(
    *,
    run_id: str,
    gpus: list[dict[str, Any]],
    models: list[str],
    session_id: str | None = None,
    prompt_label: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    sql = """
        INSERT INTO runs (id, session_id, prompt_label, gpus, models, note)
        VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
        RETURNING id, started_at, ended_at, status, session_id, prompt_label, gpus, models, note
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (run_id, session_id, prompt_label, _json(gpus), _json(models), note),
        )
        row = cur.fetchone()
        assert row is not None
        return _row_to_jsonable(row)


def update_run_end(
    *, run_id: str, status: str = "completed", note: str | None = None
) -> dict[str, Any] | None:
    # If a note is provided we append with a separator; otherwise leave as-is.
    if note is None:
        sql = """
            UPDATE runs
            SET ended_at = now(), status = %s
            WHERE id = %s AND deleted_at IS NULL
            RETURNING id, started_at, ended_at, status, session_id, prompt_label, gpus, models, note
        """
        params: tuple[Any, ...] = (status, run_id)
    else:
        sql = """
            UPDATE runs
            SET ended_at = now(),
                status = %s,
                note = CASE
                    WHEN note IS NULL OR note = '' THEN %s
                    ELSE note || E'\n' || %s
                END
            WHERE id = %s AND deleted_at IS NULL
            RETURNING id, started_at, ended_at, status, session_id, prompt_label, gpus, models, note
        """
        params = (status, note, note, run_id)

    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return _row_to_jsonable(row) if row else None


def select_recent_runs(limit: int = 20) -> list[dict[str, Any]]:
    sql = """
        SELECT id, started_at, ended_at, status, session_id, prompt_label, gpus, models, note
        FROM runs
        WHERE deleted_at IS NULL
        ORDER BY started_at DESC
        LIMIT %s
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, (limit,))
        return [_row_to_jsonable(r) for r in cur.fetchall()]


def select_run(run_id: str) -> dict[str, Any] | None:
    sql = """
        SELECT id, started_at, ended_at, status, session_id, prompt_label, gpus, models, note
        FROM runs
        WHERE id = %s AND deleted_at IS NULL
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, (run_id,))
        row = cur.fetchone()
        return _row_to_jsonable(row) if row else None


# ---- progress --------------------------------------------------------------


def insert_progress(
    *,
    run_id: str,
    gpu_id: str,
    model: str,
    tok_per_sec: float | None,
    use_case: str | None = None,
    latency_ms: float | None = None,
    vram_used_mb: float | None = None,
    eval_idx: int | None = None,
    eval_total: int | None = None,
) -> dict[str, Any]:
    sql = """
        INSERT INTO progress
            (run_id, gpu_id, model, use_case, tok_per_sec, latency_ms,
             vram_used_mb, eval_idx, eval_total)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id, ts, run_id, gpu_id, model, use_case, tok_per_sec,
                  latency_ms, vram_used_mb, eval_idx, eval_total
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                run_id,
                gpu_id,
                model,
                use_case,
                tok_per_sec,
                latency_ms,
                vram_used_mb,
                eval_idx,
                eval_total,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return _row_to_jsonable(row)


def select_progress_for_run(run_id: str, limit: int = 1000) -> list[dict[str, Any]]:
    sql = """
        SELECT id, ts, run_id, gpu_id, model, use_case, tok_per_sec,
               latency_ms, vram_used_mb, eval_idx, eval_total
        FROM progress
        WHERE run_id = %s
        ORDER BY ts ASC
        LIMIT %s
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, (run_id, limit))
        return [_row_to_jsonable(r) for r in cur.fetchall()]


# ---- scores ----------------------------------------------------------------


def insert_score(
    *,
    run_id: str,
    gpu_id: str,
    model: str,
    use_case: str,
    composite: float | None,
    dimensions: dict[str, Any] | None = None,
    test_case_id: str | None = None,
    tok_per_sec: float | None = None,
) -> dict[str, Any]:
    sql = """
        INSERT INTO scores
            (run_id, gpu_id, model, use_case, test_case_id, composite,
             dimensions, tok_per_sec)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        RETURNING id, run_id, gpu_id, model, use_case, test_case_id,
                  composite, dimensions, tok_per_sec, recorded_at
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                run_id,
                gpu_id,
                model,
                use_case,
                test_case_id,
                composite,
                _json(dimensions) if dimensions is not None else None,
                tok_per_sec,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return _row_to_jsonable(row)


def select_scores_for_run(run_id: str) -> list[dict[str, Any]]:
    sql = """
        SELECT id, run_id, gpu_id, model, use_case, test_case_id, composite,
               dimensions, tok_per_sec, recorded_at
        FROM scores
        WHERE run_id = %s
        ORDER BY recorded_at ASC
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, (run_id,))
        return [_row_to_jsonable(r) for r in cur.fetchall()]


# ---- health ----------------------------------------------------------------


def count_active_events() -> int:
    sql = "SELECT COUNT(*)::bigint AS n FROM events WHERE deleted_at IS NULL"
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql)
        row = cur.fetchone()
        return int(row["n"]) if row else 0


def ping() -> bool:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 AS ok")
        row = cur.fetchone()
        return bool(row and row.get("ok") == 1)
