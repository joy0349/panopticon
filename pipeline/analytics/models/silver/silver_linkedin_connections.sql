{{ config(location=var('silver_dir') ~ '/linkedin_connections.parquet', enabled=var('linkedin_enabled', false)) }}
-- One row per connection across all parsed exports. Feeds the identity crosswalk
-- (collectors/identity: --linkedin), so it keeps names, handle and email.
-- Disabled until the first export is parsed: the source glob matches nothing before that.
select
    handle,
    first_name,
    last_name,
    nullif(trim(coalesce(first_name, '') || ' ' || coalesce(last_name, '')), '') as display_name,
    email,
    company,
    position,
    connected_on
from {{ source('linkedin', 'connections') }}
where handle is not null
qualify row_number() over (partition by handle order by connected_on desc nulls last) = 1
