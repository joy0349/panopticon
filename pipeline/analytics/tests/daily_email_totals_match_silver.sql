select 1
where (select coalesce(sum(emails_received + emails_sent), 0) from {{ ref('daily_life_summary') }})
   <> (select count(*) from {{ ref('silver_emails') }} where not is_spam and not is_trash)
