select
    local_date,
    direction,
    count(*)                                    as emails,
    count(*) filter (where is_list_mail)        as list_emails,
    count(distinct thread_id)                   as threads
from {{ ref('silver_emails') }}
where not is_spam and not is_trash
group by all
