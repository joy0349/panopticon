{{ config(materialized='table') }}
select trim(person_id) as person_id, trim(display_name) as display_name,
       nullif(trim(category), '') as category
from {{ source('identity', 'dim_people') }}
where nullif(trim(person_id), '') is not null
