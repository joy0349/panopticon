-- Category precedence: your override, then the merchant code, then the generic rules.
-- Patterns are regular expressions tested against lower-cased "payee description".
with t as (
    select *, lower(coalesce(payee, '') || ' ' || coalesce(description, '')) as match_text
    from {{ ref('silver_transactions') }}
),
mine as (
    select t.txn_key, o.category
    from t
    join {{ ref('silver_category_overrides') }} o on regexp_matches(t.match_text, o.pattern)
    qualify row_number() over (partition by t.txn_key order by length(o.pattern) desc, o.pattern) = 1
),
generic as (
    select t.txn_key, r.category
    from t
    join {{ ref('category_rules') }} r on regexp_matches(t.match_text, r.pattern)
    qualify row_number() over (partition by t.txn_key order by r.priority) = 1
)
select
    t.* exclude (match_text),
    coalesce(mine.category,
             case when t.mcc is not null then {{ spend_category('t.mcc') }} end,
             generic.category,
             'uncategorized')                       as category,
    case when mine.category is not null then 'override'
         when t.mcc is not null then 'merchant code'
         when generic.category is not null then 'rule'
         else 'none' end                            as category_source
from t
left join mine using (txn_key)
left join generic using (txn_key)
