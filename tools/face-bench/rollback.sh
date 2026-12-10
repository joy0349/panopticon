#!/bin/bash
# On the Immich host, as root. Back to buffalo_l with the embeddings, settings and .env saved before the swap.
set -euo pipefail
B=${1:-/root/immich-bak/pre-facemodel-20261204}
DB=${DB:-immich} # another name rehearses the database part on a copy, leaving the services alone
live() { [ "$DB" = immich ]; }
(cd $B && sha256sum -c SHA256SUMS)
if live; then
  systemctl stop immich-web
  cp -a $B/immich.env /opt/immich/.env
fi
# only the embeddings are restored; faces added since the swap lose theirs and need face detection again
install -d -m 700 -o postgres /tmp/face-rollback
pg_restore -a -t face_search -f /tmp/face-rollback/face_search.sql $B/face-tables.dump
sed -i 's/^COPY public\.face_search /COPY old_face_search /' /tmp/face-rollback/face_search.sql
chown postgres /tmp/face-rollback/face_search.sql
(cd /tmp && runuser -u postgres -- psql -d "$DB" -v ON_ERROR_STOP=1 -v saved="$(cat $B/system-config.json)" <<'SQL'
begin;
create temporary table old_face_search (like public.face_search) on commit drop;
\i /tmp/face-rollback/face_search.sql
set search_path = public, pg_temp;
update face_search f set embedding = o.embedding from old_face_search o where o."faceId" = f."faceId";
update system_metadata set value = :'saved'::jsonb where key = 'system-config';
commit;
reindex index face_index;
SQL
)
rm -rf /tmp/face-rollback
if live; then
  systemctl restart immich-ml
  systemctl start immich-web
fi
