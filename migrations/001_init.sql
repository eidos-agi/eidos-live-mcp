-- eidos-live initial schema
-- Soft-delete convention: never DELETE, always set deleted_at and filter reads.

-- events: the agent activity feed
CREATE TABLE IF NOT EXISTS events (
  id           bigserial PRIMARY KEY,
  ts           timestamptz NOT NULL DEFAULT now(),
  session_id   text NOT NULL,
  actor        text NOT NULL,  -- 'claude', 'human', 'system'
  kind         text NOT NULL,  -- 'action' | 'decision' | 'observation' | 'milestone'
  summary      text NOT NULL,  -- one-line, < 200 chars, displayed in the feed
  details      jsonb NOT NULL DEFAULT '{}'::jsonb,
  icon         text,           -- e.g. 'rocket', 'flame', 'check', 'search'
  related_run  text,           -- optional FK-ish pointer to a run
  deleted_at   timestamptz
);
CREATE INDEX IF NOT EXISTS events_ts_idx ON events (ts DESC);
CREATE INDEX IF NOT EXISTS events_session_idx ON events (session_id, ts DESC);
CREATE INDEX IF NOT EXISTS events_related_run_idx ON events (related_run) WHERE related_run IS NOT NULL;
CREATE INDEX IF NOT EXISTS events_active_idx ON events (ts DESC) WHERE deleted_at IS NULL;

-- runs: a benchmark run
CREATE TABLE IF NOT EXISTS runs (
  id            text PRIMARY KEY,
  started_at    timestamptz NOT NULL DEFAULT now(),
  ended_at      timestamptz,
  status        text NOT NULL DEFAULT 'running',
  session_id    text,
  prompt_label  text,
  gpus          jsonb NOT NULL,   -- [{name, type, vram_gb, cost_per_hour}, ...]
  models        jsonb NOT NULL,   -- ['llama3.2:1b', ...]
  note          text,
  deleted_at    timestamptz
);
CREATE INDEX IF NOT EXISTS runs_started_idx ON runs (started_at DESC);
CREATE INDEX IF NOT EXISTS runs_status_idx ON runs (status) WHERE deleted_at IS NULL;

-- progress: time-series benchmark telemetry (one row per sample)
CREATE TABLE IF NOT EXISTS progress (
  id            bigserial PRIMARY KEY,
  ts            timestamptz NOT NULL DEFAULT now(),
  run_id        text NOT NULL REFERENCES runs(id),
  gpu_id        text NOT NULL,
  model         text NOT NULL,
  use_case      text,
  tok_per_sec   double precision,
  latency_ms    double precision,
  vram_used_mb  double precision,
  eval_idx      integer,
  eval_total    integer
);
CREATE INDEX IF NOT EXISTS progress_run_ts_idx ON progress (run_id, ts);
CREATE INDEX IF NOT EXISTS progress_gpu_model_idx ON progress (run_id, gpu_id, model);

-- scores: final eval scores
CREATE TABLE IF NOT EXISTS scores (
  id              bigserial PRIMARY KEY,
  run_id          text NOT NULL REFERENCES runs(id),
  gpu_id          text NOT NULL,
  model           text NOT NULL,
  use_case        text NOT NULL,
  test_case_id    text,
  composite       double precision,
  dimensions      jsonb,           -- {correctness, completeness, format_quality, conciseness}
  tok_per_sec     double precision,
  recorded_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS scores_run_idx ON scores (run_id);
CREATE INDEX IF NOT EXISTS scores_run_model_idx ON scores (run_id, gpu_id, model);
