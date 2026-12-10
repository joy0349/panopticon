{{ config(location=var('silver_dir') ~ '/accounts.parquet') }}
-- Digit runs are removed from names so partial account numbers stay out of silver.
select
    account_id,
    institution,
    trim(regexp_replace(account_name, '[(\[]?[xX*.•#-]*[0-9]{3,}[)\]]?', '', 'g')) as account_name,
    currency,
    has_holdings                          as is_investment,
    timezone('UTC', snapshot_at)          as last_snapshot_utc
from {{ source('simplefin', 'accounts') }}
qualify row_number() over (partition by account_id order by snapshot_at desc) = 1
