#!/usr/bin/env bash
# Schema checks against a real PostgreSQL 17 with PostGIS and pgvector.
#   schema_test.sh start         install and start PostgreSQL (Ubuntu runner, needs sudo)
#   schema_test.sh apply-twice   create the database, apply sql/schema.sql twice (idempotence), dump ask-view columns
# PSQL / CREATEDB can be set to use another server (default: the system one, as the postgres user).
set -euo pipefail
cd "$(dirname "$0")/.."
PSQL=${PSQL:-"sudo -u postgres psql"}
CREATEDB=${CREATEDB:-"sudo -u postgres createdb"}

case "${1:-}" in
start)
  sudo apt-get update -qq
  sudo apt-get install -y -qq postgresql-common
  sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
  sudo apt-get install -y -qq postgresql-17 postgresql-17-postgis-3 postgresql-17-pgvector
  sudo pg_ctlcluster 17 main start || true
  sudo -u postgres psql -c "select version()"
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
