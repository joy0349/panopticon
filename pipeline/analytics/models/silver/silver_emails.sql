{{ config(location=var('silver_dir') ~ '/emails.parquet') }}
-- One row per message. Bodies stay in the encrypted bronze/parsed layer; silver
-- lives on local disk and only carries what the marts need.
with raw as (
    select * from {{ source('mail', 'parsed') }}
),
flags as (
    select
        message_id,
        bool_or(folder = 'Sent')  as is_sent,
        bool_or(folder = 'Spam')  as is_spam,
        bool_or(folder = 'Trash') as is_trash
    from raw
    group by 1
),
one as (
    select * from raw
    qualify row_number() over (
        partition by message_id
        order by (folder = 'All Mail') desc, parsed_at, file_key
    ) = 1
)
select
    o.message_id,
    o.thread_id,
    timezone('UTC', o.sent_at)                          as timestamp_utc,
    '{{ var("home_tz") }}'                              as local_tz,
    timezone('{{ var("home_tz") }}', o.sent_at)::date   as local_date,
    o.sent_at_is_arrival,
    case when f.is_sent then 'sent' else 'received' end as direction,
    f.is_spam,
    f.is_trash,
    o.is_list_mail,
    o.from_addr,
    o.from_name,
    o.to_addrs,
    o.cc_addrs,
    o.subject,
    o.attachment_count,
    o.size_bytes,
    length(o.body_text)                                 as body_chars,
    o.parse_error is not null                           as has_parse_error
from one o
join flags f using (message_id)
