{{ config(location=var('silver_dir') ~ '/transactions.parquet') }}
-- Internal transfers: equal and opposite amounts on two different owned accounts
-- within transfer_window_days. Each transaction pairs at most once. A pair whose
-- wording points at the other side wins, then the closest dates; repeated identical
-- amounts are matched over several rounds. A card payment is a transfer even when the
-- other side is not in the data (it can fall just outside the first window pulled).
-- A debit card purchase is never one side of a transfer, whatever else matches its amount.
{% set rounds = 6 %}
with t as (
    select *,
        lower(coalesce(payee, '') || ' ' || coalesce(description, ''))   as words,
        regexp_replace(lower(coalesce(institution, '')), ' bank$', '')    as bank
    from {{ ref('silver_transactions_base') }}
),
candidates as (
    select
        o.txn_key as out_key,
        i.txn_key as in_key,
        abs(date_diff('day', o.local_date, i.local_date)) as gap,
        case when (o.bank <> '' and o.bank = i.bank and o.words like 'to %' and i.words like 'from %')
               or (i.bank <> o.bank and i.bank <> '' and contains(o.words, i.bank))
               or (o.bank <> i.bank and o.bank <> '' and contains(i.words, o.bank))
             then 0 else 1 end                              as doubt
    from t o
    join t i
      on i.amount = -o.amount
     and i.account_id <> o.account_id
     and abs(date_diff('day', o.local_date, i.local_date)) <= {{ var('transfer_window_days') }}
    where o.amount < 0
      and not regexp_matches(o.words, 'purchase +authorized on')
),
{% for n in range(1, rounds + 1) %}
open{{ n }} as (
    select * from candidates c
    {% if n > 1 %}
    where c.out_key not in (select out_key from {% for m in range(1, n) %}(select out_key from match{{ m }}){% if not loop.last %} union all select out_key from {% endif %}{% endfor %})
      and c.in_key not in (select in_key from {% for m in range(1, n) %}(select in_key from match{{ m }}){% if not loop.last %} union all select in_key from {% endif %}{% endfor %})
    {% endif %}
),
match{{ n }} as (
    select out_key, in_key, gap from (
        select *,
            row_number() over (partition by out_key order by doubt, gap, in_key) as r_out,
            row_number() over (partition by in_key order by doubt, gap, out_key) as r_in
        from open{{ n }}
    ) where r_out = 1 and r_in = 1
),
{% endfor %}
matches as (
    {% for n in range(1, rounds + 1) %}
    select * from match{{ n }}{% if not loop.last %} union all{% endif %}
    {% endfor %}
),
sides as (
    select out_key as txn_key, out_key as transfer_pair, gap from matches
    union all
    select in_key, out_key, gap from matches
)
,
-- paying a card: the card's side says so; the bank's side names a card issuer that is connected
card_payments as (
    select txn_key from t
    where (amount > 0 and regexp_matches(words, 'payment thank you|online/mobile payment|autopay payment'))
       or (amount < 0 and regexp_matches(words, 'credit cr?d|credit card')
           and exists (select 1 from t c where c.bank <> '' and c.account_id <> t.account_id and contains(t.words, c.bank)))
)
select
    t.* exclude (words, bank),
    s.transfer_pair is not null or t.txn_key in (select txn_key from card_payments) as is_transfer,
    s.transfer_pair,
    s.gap                       as transfer_gap_days
from t
left join sides s using (txn_key)
