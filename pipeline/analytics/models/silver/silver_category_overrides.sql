{{ config(materialized='table') }}
-- Your own rules, kept on encrypted storage because they name your payees.
select lower(trim(pattern)) as pattern, trim(category) as category
from {{ source('config', 'category_overrides') }}
where nullif(trim(pattern), '') is not null and nullif(trim(category), '') is not null
