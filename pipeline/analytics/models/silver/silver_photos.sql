{{ config(location=var('silver_dir') ~ '/photos.parquet') }}
-- One row per photo/video that is visible in Immich (timeline or archive).
-- Immich localDateTime is the local wall-clock time stored with a UTC label,
-- so reading it as UTC gives the local calendar date.
select
    a.id::varchar                                   as asset_id,
    a."ownerId"::varchar                            as owner_id,
    lower(a.type)                                   as media_type,
    a.visibility::varchar                           as visibility,
    timezone('UTC', a."fileCreatedAt")              as timestamp_utc,
    timezone('UTC', a."localDateTime")              as local_timestamp,
    timezone('UTC', a."localDateTime")::date        as local_date,
    coalesce(nullif(e."timeZone", ''), '{{ var("home_tz") }}') as local_tz,
    nullif(e."timeZone", '') is null                as local_tz_is_default,
    timezone('UTC', a."localDateTime")::date < date '{{ var("min_plausible_date") }}'
        or a."localDateTime" > now() + interval 2 day as has_suspect_date,
    e.latitude,
    e.longitude,
    nullif(e.city, '')                              as city,
    nullif(e.state, '')                             as state,
    nullif(e.country, '')                           as country,
    nullif(e.make, '')                              as camera_make,
    nullif(e.model, '')                             as camera_model,
    a."isFavorite"                                  as is_favorite,
    timezone('UTC', a."createdAt")                  as ingested_at_utc
from {{ source('immich', 'asset') }} a
left join {{ source('immich', 'asset_exif') }} e on e."assetId" = a.id
where a."deletedAt" is null
  and a.status::varchar = 'active'
  and a.visibility::varchar in ('timeline', 'archive')   -- not hidden or locked
