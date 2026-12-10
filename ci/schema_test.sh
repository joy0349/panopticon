#!/usr/bin/env bash
# Schema checks against a real PostgreSQL 17 with PostGIS and pgvector.
#   schema_test.sh start         install and start PostgreSQL (Ubuntu runner, needs sudo)
#   schema_test.sh apply-twice   create the database, apply sql/schema.sql twice (idempotence), dump ask-view columns
# PSQL / CREATEDB can be set to use another server (default: the system one, as the postgres user).
set -euo pipefail
cd "$(dirname "$0")/.."
# The runner image already has an older PostgreSQL on 5432, so the new 17 cluster may sit on another port:
# "start" makes its own cluster on port 5442 and exports PGPORT through GITHUB_ENV for the next step.
PORT=${PGPORT:-5432}
PSQL=${PSQL:-"sudo -u postgres psql -p $PORT"}
CREATEDB=${CREATEDB:-"sudo -u postgres createdb -p $PORT"}

case "${1:-}" in
start)
  sudo apt-get update -qq
  sudo apt-get install -y -qq postgresql-common
  sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
  sudo apt-get install -y -qq postgresql-17 postgresql-17-postgis-3 postgresql-17-pgvector
  # Make our own cluster instead of relying on what the package created: the runner image has an older
  # PostgreSQL, so the packaged "main" cluster may be missing or on another port.
  sudo pg_dropcluster --stop 17 main 2>/dev/null || true
  sudo pg_createcluster 17 ci -p 5442 --start
  pg_lsclusters
  [ -z "${GITHUB_ENV:-}" ] || echo "PGPORT=5442" >> "$GITHUB_ENV"
  sudo -u postgres psql -p 5442 -c "select version()"
  ;;
apply-twice)
  $CREATEDB panopticon
  for pass in 1 2; do
    echo "== schema.sql, pass $pass"
    $PSQL -d panopticon -v ON_ERROR_STOP=1 -q -f sql/schema.sql
  done
  # the roles the portal runs as must exist
  $PSQL -d panopticon -tA -c "select rolname from pg_roles where rolname in ('collector','portal','panopticon_ask') order by 1" | tee /tmp/roles.txt
  [ "$(wc -l < /tmp/roles.txt)" = 3 ]
  # the ask views are what the model may read; their columns are part of the public surface (sql/ask-surface.txt).
  # Refresh the snapshot with ASK_SURFACE_OUT=sql/ask-surface.txt after a deliberate change.
  out=${ASK_SURFACE_OUT:-$(mktemp)}
  $PSQL -d panopticon -tA -c "select s from (select table_name || '.' || column_name || ' ' || data_type as s from information_schema.columns where table_schema = 'ask') t order by s collate \"C\"" > "$out"
  echo "ask surface: $(wc -l < "$out") columns"
  if [ -z "${ASK_SURFACE_OUT:-}" ]; then
    diff -u sql/ask-surface.txt "$out" || { echo "the ask views changed: review, then refresh sql/ask-surface.txt" >&2; exit 1; }
  fi
  ;;
*) echo "usage: $0 start|apply-twice" >&2; exit 2;;
esac
