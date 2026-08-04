> **[RETIRED]** 2026-08-04. See [RETIRED.md](./RETIRED.md).

# eidos-live

MCP server that lets Claude (and other agents) log session events and benchmark
telemetry to a Postgres database. The database backs a live dashboard at
**live.eidosagi.com**.

This MCP is pure event logging. It never calls an LLM.

## Features

- Append session events (`action` / `decision` / `observation` / `milestone`) to a live feed
- Start / end benchmark runs with GPU + model metadata
- Stream progress samples (tok/s, latency, VRAM, eval index) during a run
- Record final eval scores with per-dimension breakdowns
- Read back recent events, recent runs, and full run detail
- Soft-delete convention enforced on reads

## Install

```bash
# from a checkout
pip install -e .

# or as a dependency
pip install "eidos-live @ git+https://github.com/eidos-agi/eidos-live-mcp"
```

Python 3.12+ required. Depends on the official `mcp` SDK and `psycopg[binary]`.

## Environment

```
DATABASE_URL=postgresql://user:password@host:5432/eidos_live
# optional
EIDOS_SESSION_ID=my-session
CLAUDE_SESSION_ID=claude-session-abc123
```

See [`.env.example`](.env.example).

## Database

Run the migration once per database:

```bash
export DATABASE_URL=postgresql://user:password@host:5432/eidos_live
./scripts/apply-migrations.sh
```

The schema lives in [`migrations/001_init.sql`](migrations/001_init.sql) and
creates four tables: `events`, `runs`, `progress`, `scores`. All tables use the
`deleted_at timestamptz` soft-delete pattern.

## Run the MCP (stdio)

```bash
eidos-live
# or
python -m eidos_live
```

Register with Claude Code (or any MCP-compatible client) as a stdio server.
Example snippet for a client config:

```json
{
  "mcpServers": {
    "eidos-live": {
      "command": "eidos-live",
      "env": {
        "DATABASE_URL": "postgresql://user:password@host:5432/eidos_live"
      }
    }
  }
}
```

## Tools

| Tool | Purpose |
|------|---------|
| `log_event` | Append one event to the activity feed. |
| `run_start` | Insert a run row + emit a milestone event. |
| `run_end` | Close out a run + emit a milestone event. |
| `log_progress` | Insert a single progress sample. |
| `log_score` | Insert a final eval score. |
| `recent_events` | List recent events, optionally by session. |
| `list_runs` | List recent runs. |
| `run_detail` | Run + aggregated progress + scores. |
| `health` | DB connectivity + event count. |

Payload shapes are documented in [`PROTOCOL.md`](PROTOCOL.md) so the dashboard
team can consume without reading source.

## Example usage

```python
# Inside an MCP session, the agent can call:
log_event(summary="Started capital.eidosagi.com dashboard migration", kind="milestone", icon="rocket")

run_start(
    run_id="bench-2026-04-17-a",
    gpus=[{"name": "A100", "type": "hopper", "vram_gb": 80, "cost_per_hour": 2.10}],
    models=["llama3.2:1b", "llama3.2:3b"],
    prompt_label="reasoning-suite-v2",
)

log_progress(
    run_id="bench-2026-04-17-a",
    gpu_id="A100#0",
    model="llama3.2:1b",
    tok_per_sec=184.5,
    latency_ms=42.1,
    vram_used_mb=5120.0,
    eval_idx=4,
    eval_total=20,
)

log_score(
    run_id="bench-2026-04-17-a",
    gpu_id="A100#0",
    model="llama3.2:1b",
    use_case="code-gen",
    composite=0.87,
    dimensions={"correctness": 0.9, "completeness": 0.85, "format_quality": 0.9, "conciseness": 0.82},
    tok_per_sec=184.5,
)

run_end(run_id="bench-2026-04-17-a", status="completed")
```

## Repo layout

```
eidos-live-mcp/
├── migrations/001_init.sql
├── scripts/apply-migrations.sh
├── src/eidos_live/
│   ├── __init__.py
│   ├── __main__.py
│   ├── server.py
│   ├── db.py
│   └── schema.py
├── pyproject.toml
├── PROTOCOL.md
├── LICENSE
├── .env.example
└── README.md
```

## Conventions

- **Soft deletes only.** Never `DELETE FROM`. Writers always set `deleted_at`
  when removing rows; readers filter `WHERE deleted_at IS NULL`.
- **No LLM imports.** This server is telemetry only.
- **stdio only.** No HTTP/SSE is exposed from the MCP. The dashboard reads from
  Postgres via its own service.

## License

MIT — see [LICENSE](LICENSE).
