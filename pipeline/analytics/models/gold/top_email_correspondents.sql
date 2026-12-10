-- Addresses ranked by volume, excluding bulk mail; used to curate the identity crosswalk.
with pairs as (
    select from_addr as address, 'received' as direction, local_date
    from {{ ref('silver_emails') }}
    where direction = 'received' and not is_spam and not is_trash and not is_list_mail
    union all
    select unnest(to_addrs), 'sent', local_date
    from {{ ref('silver_emails') }}
    where direction = 'sent' and not is_trash
)
select
    address,
    count(*) filter (where direction = 'received')  as received,
    count(*) filter (where direction = 'sent')      as sent,
    min(local_date)                                 as first_seen,
    max(local_date)                                 as last_seen
from pairs
where address is not null
group by 1
