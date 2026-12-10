-- Photos, email and spending; activity joins here once Timelinize has data.
with days as (
    select
        local_date,
        count(*) filter (where media_type = 'image')        as photos,
        count(*) filter (where media_type = 'video')        as videos,
        count(*) filter (where is_favorite)                 as favorites,
        count(*) filter (where latitude is not null)        as geotagged_items,
        count(distinct city)                                as cities,
        string_agg(distinct city, ', ' order by city)       as city_list
    from {{ ref('silver_photos') }}
    where not has_suspect_date
    group by 1
),
mail as (
    select
        local_date,
        sum(emails) filter (where direction = 'received')  as emails_received,
        sum(emails) filter (where direction = 'sent')      as emails_sent
    from {{ ref('communication_volume') }}
    group by 1
),
money as (
    select local_date, count(*) as purchases, sum(-amount) as spend
    from {{ ref('silver_transactions') }}
    where amount < 0 and not is_transfer and not is_investment
    group by 1
),
faces as (
    select local_date, count(distinct immich_person_uuid) as people_seen
    from {{ ref('silver_photo_faces') }}
    where not has_suspect_date
    group by 1
),
spine as (
    select local_date from days
    union
    select local_date from mail
    union
    select local_date from money
)
select
    local_date,
    coalesce(days.photos, 0)                as photos,
    coalesce(days.videos, 0)                as videos,
    coalesce(days.favorites, 0)             as favorites,
    coalesce(days.geotagged_items, 0)       as geotagged_items,
    coalesce(days.cities, 0)                as cities,
    days.city_list,
    coalesce(faces.people_seen, 0)          as people_seen,
    coalesce(mail.emails_received, 0)       as emails_received,
    coalesce(mail.emails_sent, 0)           as emails_sent,
    -- null before bank data begins, so "no data" is not read as "spent nothing"
    case when local_date >= (select min(local_date) from money) then coalesce(money.purchases, 0) end as purchases,
    case when local_date >= (select min(local_date) from money) then coalesce(money.spend, 0) end     as spend
from spine
left join days using (local_date)
left join mail using (local_date)
left join money using (local_date)
left join faces using (local_date)
