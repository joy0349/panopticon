select 1
where (select coalesce(sum(spend), 0) from {{ ref('daily_life_summary') }})
   <> (select coalesce(sum(-amount), 0) from {{ ref('silver_transactions') }}
       where amount < 0 and not is_transfer and not is_investment)
