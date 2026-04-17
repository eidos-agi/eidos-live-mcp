# eidos-live PROTOCOL

Payload shapes for every MCP tool. The dashboard team (live.eidosagi.com) can
consume this without reading source. All timestamps are ISO 8601 strings in
responses; columns typed `jsonb` in Postgres are plain JSON objects/arrays on
the wire.

All reads respect the soft-delete convention (`deleted_at IS NULL`).

---

## Entity shapes

### Event

```json
{
  "id": 1234,
  "ts": "2026-04-17T14:22:08.501Z",
  "session_id": "claude-session-abc",
  "actor": "claude",
  "kind": "action",
  "summary": "Opened pull request #42 on eidos-infra",
  "details": { "pr": 42, "repo": "eidos-infra" },
  "icon": "rocket",
  "related_run": null
}
```

- `actor` ∈ `{"claude", "human", "system"}`
- `kind` ∈ `{"action", "decision", "observation", "milestone"}`
- `summary` is trimmed to <= 200 chars on insert; newlines collapsed to spaces
- `details` is always a JSON object (never null)
- `related_run` is a run id or `null`

### GPU spec (element inside `runs.gpus`)

```json
{
  "name": "A100",
  "type": "hopper",
  "vram_gb": 80,
  "cost_per_hour": 2.10
}
```

All fields are optional except `name`. Extra fields are allowed.

### Run

```json
{
  "id": "bench-2026-04-17-a",
  "started_at": "2026-04-17T14:00:00Z",
  "ended_at": null,
  "status": "running",
  "session_id": "claude-session-abc",
  "prompt_label": "reasoning-suite-v2",
  "gpus": [ { "name": "A100", "vram_gb": 80 } ],
  "models": ["llama3.2:1b", "llama3.2:3b"],
  "note": null
}
```

- `status` starts as `"running"`, typically transitions to `"completed"`,
  `"failed"`, or `"aborted"` via `run_end`.

### Progress sample

```json
{
  "id": 98765,
  "ts": "2026-04-17T14:05:31.204Z",
  "run_id": "bench-2026-04-17-a",
  "gpu_id": "A100#0",
  "model": "llama3.2:1b",
  "use_case": "code-gen",
  "tok_per_sec": 184.5,
  "latency_ms": 42.1,
  "vram_used_mb": 5120.0,
  "eval_idx": 4,
  "eval_total": 20
}
```

All numeric fields are optional except `tok_per_sec` (allowed to be `null` only
if the caller omits it).

### Score

```json
{
  "id": 321,
  "run_id": "bench-2026-04-17-a",
  "gpu_id": "A100#0",
  "model": "llama3.2:1b",
  "use_case": "code-gen",
  "test_case_id": "tc-007",
  "composite": 0.87,
  "dimensions": {
    "correctness": 0.9,
    "completeness": 0.85,
    "format_quality": 0.9,
    "conciseness": 0.82
  },
  "tok_per_sec": 184.5,
  "recorded_at": "2026-04-17T14:12:47.001Z"
}
```

`dimensions` is an open-ended JSON object. Recommended keys:
`correctness`, `completeness`, `format_quality`, `conciseness`.

---

## Tool inputs and outputs

### `log_event`

**Input**
```json
{
  "summary": "string (required, <= 200 chars, newlines collapsed)",
  "kind": "action | decision | observation | milestone (default: action)",
  "actor": "claude | human | system (default: claude)",
  "details": { "optional": "any json object" },
  "icon": "optional string hint",
  "related_run": "optional run id",
  "session_id": "optional; defaults to env EIDOS_SESSION_ID/CLAUDE_SESSION_ID/'ambient'"
}
```

**Output**
```json
{ "ok": true, "event": { "...": "Event shape" } }
```

### `run_start`

**Input**
```json
{
  "run_id": "string (required, caller-chosen stable id)",
  "gpus": [ { "...": "GPU spec" } ],
  "models": ["string", "..."],
  "prompt_label": "optional string",
  "note": "optional string",
  "session_id": "optional string"
}
```

**Output**
```json
{
  "ok": true,
  "run": { "...": "Run shape" },
  "event": { "...": "milestone Event linked via related_run" }
}
```

### `run_end`

**Input**
```json
{
  "run_id": "string (required)",
  "status": "completed | failed | aborted | ... (default: completed)",
  "note": "optional string appended to run.note",
  "session_id": "optional string"
}
```

**Output**
```json
{
  "ok": true,
  "run": { "...": "Run shape with ended_at set" },
  "event": { "...": "milestone Event" }
}
```

Returns `{"ok": false, "error": "run <id> not found or soft-deleted"}` when the
run doesn't exist.

### `log_progress`

**Input**
```json
{
  "run_id": "string (required)",
  "gpu_id": "string (required)",
  "model": "string (required)",
  "tok_per_sec": "number (required)",
  "use_case": "optional string",
  "latency_ms": "optional number",
  "vram_used_mb": "optional number",
  "eval_idx": "optional integer",
  "eval_total": "optional integer"
}
```

**Output**
```json
{ "ok": true, "progress": { "...": "Progress sample shape" } }
```

### `log_score`

**Input**
```json
{
  "run_id": "string (required)",
  "gpu_id": "string (required)",
  "model": "string (required)",
  "use_case": "string (required)",
  "composite": "number (required)",
  "dimensions": { "optional": "jsonb" },
  "test_case_id": "optional string",
  "tok_per_sec": "optional number"
}
```

**Output**
```json
{ "ok": true, "score": { "...": "Score shape" } }
```

### `recent_events`

**Input**
```json
{ "limit": 50, "session_id": "optional string" }
```

- `limit` is clamped to `[1, 500]`.

**Output**
```json
[ { "...": "Event shape" }, "..." ]   // newest first
```

### `list_runs`

**Input**
```json
{ "limit": 20 }
```

- `limit` is clamped to `[1, 200]`.

**Output**
```json
[ { "...": "Run shape" }, "..." ]     // newest first
```

### `run_detail`

**Input**
```json
{ "run_id": "string (required)" }
```

**Output**
```json
{
  "ok": true,
  "run": { "...": "Run shape" },
  "progress": [ { "...": "Progress sample" } ],
  "scores":   [ { "...": "Score" } ],
  "summary": {
    "progress_count": 123,
    "score_count": 12,
    "models": ["llama3.2:1b", "llama3.2:3b"],
    "gpus":   ["A100#0", "A100#1"]
  }
}
```

Returns `{"ok": false, "error": "run <id> not found"}` when the run doesn't
exist.

### `health`

**Input**: none.

**Output**
```json
{ "ok": true, "db": "connected", "event_count": 4211 }
```

On failure:
```json
{ "ok": false, "db": "error", "error": "<message>" }
```

---

## Notes for dashboard consumers

- Poll `recent_events` for the main activity feed.
- Poll `list_runs` for run cards; click-through to `run_detail` for a single
  run's time-series and scores.
- `progress.ts` is monotonic within a run (server-assigned `now()`), so plotting
  `tok_per_sec` over `ts` yields a valid throughput chart.
- Groups for charts: `(run_id, gpu_id, model)` for throughput, `(gpu_id, model,
  use_case)` for final scores.
