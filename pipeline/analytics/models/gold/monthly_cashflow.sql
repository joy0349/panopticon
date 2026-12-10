select
    date_trunc('month', local_date)::date                    as month,
    coalesce(sum(amount) filter (where amount > 0), 0)       as inflow,
    coalesce(sum(-amount) filter (where amount < 0), 0)      as outflow,
    sum(amount)                                              as net
from {{ ref('silver_transactions') }}
where not is_transfer and not is_investment
group by 1
