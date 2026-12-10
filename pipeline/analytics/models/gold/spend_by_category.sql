-- Spend excludes internal transfers and investment accounts.
select
    date_trunc('month', local_date)::date          as month,
    category,
    count(*)                                       as transactions,
    sum(-amount)                                   as spend
from {{ ref('transactions_categorized') }}
where amount < 0 and not is_transfer and not is_investment
group by all
