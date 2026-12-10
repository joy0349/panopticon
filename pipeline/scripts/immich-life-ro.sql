-- Run on the Immich database host as postgres: psql -d immich -v ON_ERROR_STOP=1 -f immich-life-ro.sql
-- Then set the password interactively with  \password life_ro  and store it in Infisical.
CREATE ROLE life_ro LOGIN;
ALTER ROLE life_ro SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE immich TO life_ro;
GRANT USAGE ON SCHEMA public TO life_ro;
GRANT SELECT ON asset, asset_exif, album, album_asset, person, asset_face TO life_ro;
-- face embeddings, for the portal's face search (added 2026-12-04)
GRANT SELECT ON face_search TO life_ro;
