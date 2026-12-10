-- The ten busiest unmapped email addresses and face clusters, for periodic grooming.
with mapped as (select identifier_type, identifier_value from {{ ref('person_identifiers') }}),
actors as (
    select 'email' as identifier_type, lower(address) as identifier_value, received + sent as volume, last_seen
    from {{ ref('top_email_correspondents') }}
    union all
    select 'immich_person_uuid', lower(immich_person_uuid), appearances, last_seen
    from {{ ref('top_face_clusters') }}
)
select a.*
from actors a
anti join mapped m using (identifier_type, identifier_value)
qualify row_number() over (partition by identifier_type order by volume desc, identifier_value) <= 10
