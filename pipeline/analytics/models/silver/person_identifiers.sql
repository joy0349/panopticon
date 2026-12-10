{{ config(materialized='table') }}
select distinct trim(person_id) as person_id, trim(source) as source,
       lower(trim(identifier_type)) as identifier_type,
       lower(trim(identifier_value)) as identifier_value
from {{ source('identity', 'person_identifiers') }}
where nullif(trim(identifier_value), '') is not null
