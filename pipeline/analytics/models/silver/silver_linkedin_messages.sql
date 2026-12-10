{{ config(location=var('silver_dir') ~ '/linkedin_messages.parquet', enabled=var('linkedin_enabled', false)) }}
-- One row per message across all parsed exports. Message text stays in encrypted bronze;
-- silver only carries what the marts need. Disabled until the first export is parsed.
with keyed as (
    select
        *,
        md5(concat_ws('|', conversation_id, cast(sent_at as varchar),
                      coalesce(from_handle, ''), coalesce(content, ''))) as message_key
    from {{ source('linkedin', 'messages') }}
    where sent_at is not null
),
one as (
    select * from keyed
    qualify row_number() over (partition by message_key order by conversation_id) = 1
)
select
    message_key,
    conversation_id,
    timezone('UTC', sent_at)                          as timestamp_utc,
    '{{ var("home_tz") }}'                            as local_tz,
    timezone('{{ var("home_tz") }}', sent_at)::date   as local_date,
    from_name,
    from_handle,
    to_handles,
    folder,
    attachment_count,
    length(content)                                   as body_chars
from one
