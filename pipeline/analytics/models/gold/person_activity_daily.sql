-- One row per person and day: shared photos (face matches) and email exchanged.
with ids as (select * from {{ ref('person_identifiers') }}),
photos as (
    select i.person_id, f.local_date, count(distinct f.asset_id) as photos
    from {{ ref('silver_photo_faces') }} f
    join ids i on i.identifier_type = 'immich_person_uuid' and i.identifier_value = lower(f.immich_person_uuid)
    where not f.has_suspect_date
    group by 1, 2
),
mail_pairs as (
    select message_id, local_date, from_addr as address
    from {{ ref('silver_emails') }}
    where direction = 'received' and not is_spam and not is_trash
    union all
    select message_id, local_date, unnest(to_addrs)
    from {{ ref('silver_emails') }}
    where direction = 'sent' and not is_trash
),
mail as (
    select i.person_id, m.local_date, count(distinct m.message_id) as emails
    from mail_pairs m
    join ids i on i.identifier_type = 'email' and i.identifier_value = lower(m.address)
    group by 1, 2
)
select person_id, local_date, coalesce(photos.photos, 0) as photos, coalesce(mail.emails, 0) as emails
from photos
full join mail using (person_id, local_date)
