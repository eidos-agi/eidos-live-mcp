#!/usr/bin/env bash
# Apply all SQL migrations in order against $DATABASE_URL.
set -euo pipefail

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is not set." >&2
  echo "Example: export DATABASE_URL=postgresql://user:pass@host:5432/eidos_live" >&2
  exit 1
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MIG_DIR="$ROOT_DIR/migrations"

if [[ ! -d "$MIG_DIR" ]]; then
  echo "migrations directory not found at $MIG_DIR" >&2
  exit 1
fi

shopt -s nullglob
files=("$MIG_DIR"/*.sql)
if [[ ${#files[@]} -eq 0 ]]; then
  echo "No SQL migrations found in $MIG_DIR" >&2
  exit 0
fi

for f in "${files[@]}"; do
  echo "==> Applying $(basename "$f")"
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"
done

echo "All migrations applied."
