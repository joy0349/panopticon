select
    local_date, country, state, city,
    count(*)           as items,
    avg(latitude)      as latitude,
    avg(longitude)     as longitude,
    min(timestamp_utc) as first_seen_utc,
    max(timestamp_utc) as last_seen_utc
from {{ ref('silver_photos') }}
where not has_suspect_date and city is not null
group by all
