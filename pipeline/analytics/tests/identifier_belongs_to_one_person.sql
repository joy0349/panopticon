select identifier_type, identifier_value
from {{ ref('person_identifiers') }}
group by 1, 2
having count(distinct person_id) > 1
