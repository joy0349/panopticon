-- Run on the Immich database host as postgres: psql -d immich -v ON_ERROR_STOP=1 -f immich-panopticon-ro.sql
-- Then set the password interactively with  \password panopticon_ro  and store it in Infisical.
CREATE ROLE panopticon_ro LOGIN;
ALTER ROLE panopticon_ro SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE immich TO panopticon_ro;
GRANT USAGE ON SCHEMA public TO panopticon_ro;
GRANT SELECT ON asset, asset_exif, album, album_asset, person, asset_face TO panopticon_ro;
-- face embeddings, for the portal's face search (added 2026-12-04)
GRANT SELECT ON face_search TO panopticon_ro;
