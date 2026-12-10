-- Face clusters ranked by appearances, for curating the identity crosswalk.
select
    f.immich_person_uuid,
    p.immich_name,
    count(*)           as appearances,
    min(f.local_date)  as first_seen,
    max(f.local_date)  as last_seen
from {{ ref('silver_photo_faces') }} f
left join {{ ref('silver_people') }} p using (immich_person_uuid)
where not f.has_suspect_date and not coalesce(p.is_hidden, false)
group by 1, 2
