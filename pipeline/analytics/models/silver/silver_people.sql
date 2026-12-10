{{ config(location=var('silver_dir') ~ '/immich_people.parquet') }}
select
    "personGroupId"::varchar as immich_person_uuid,
    max(nullif(name, ''))    as immich_name,
    bool_or("isHidden")      as is_hidden
from {{ source('immich', 'person') }}
group by 1
