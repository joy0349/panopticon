{{ config(location=var('silver_dir') ~ '/transactions_base.parquet') }}
-- Latest version of each transaction. A pending item survives only while the newest
-- snapshot of its account still lists it: otherwise it posted (possibly under a new
-- id) or was cancelled.
with latest_account as (
    select account_id, max(snapshot_at) as snapshot_at
    from {{ source('simplefin', 'accounts') }}
    group by 1
),
versions as (
    select * from {{ source('simplefin', 'txns') }}
    qualify row_number() over (partition by account_id, txn_id order by snapshot_at desc) = 1
)
select
    md5(v.account_id || '|' || v.txn_id)                       as txn_key,
    v.account_id,
    timezone('UTC', coalesce(v.transacted_at, v.posted_at, v.snapshot_at))   as timestamp_utc,
    '{{ var("home_tz") }}'                                     as local_tz,
    timezone('{{ var("home_tz") }}', coalesce(v.transacted_at, v.posted_at, v.snapshot_at))::date as local_date,
    timezone('UTC', v.posted_at)                               as posted_utc,
    v.amount,
    v.pending                                                  as is_pending,
    nullif(trim(v.payee), '')                                  as payee,
    -- long digit runs in bank descriptions are usually account or reference numbers
    regexp_replace(v.description, '[0-9]{5,}', '#', 'g')       as description,
    v.mcc,
    a.institution,
    a.is_investment
from versions v
join latest_account l using (account_id)
join {{ ref('silver_accounts') }} a using (account_id)
where not v.pending or v.snapshot_at = l.snapshot_at
