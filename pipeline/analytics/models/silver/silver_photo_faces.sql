{{ config(location=var('silver_dir') ~ '/photo_faces.parquet') }}
-- One row per (asset, face cluster). personGroupId is the Immich person identifier.
select distinct
    p.asset_id,
    p.local_date,
    p.has_suspect_date,
    f."personGroupId"::varchar as immich_person_uuid
from {{ source('immich', 'asset_face') }} f
join {{ ref('silver_photos') }} p on p.asset_id = f."assetId"::varchar
where f."deletedAt" is null
  and f."isVisible"
  and f."personGroupId" is not null
