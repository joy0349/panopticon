select 1
where (select count(*) from {{ ref('transactions_categorized') }})
   <> (select count(*) from {{ ref('silver_transactions') }})
