-- fails if the gold daily rollup loses or duplicates items
select 1
where (select coalesce(sum(photos + videos), 0) from {{ ref('daily_life_summary') }})
   <> (select count(*) from {{ ref('silver_photos') }}
       where not has_suspect_date and media_type in ('image', 'video'))
