select transfer_pair
from {{ ref('silver_transactions') }}
where is_transfer and transfer_pair is not null  -- a lone card payment has no pair
group by 1
having count(*) <> 2 or sum(amount) <> 0 or count(distinct account_id) <> 2
