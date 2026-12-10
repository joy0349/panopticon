{% macro spend_category(col) -%}
case
    when {{ col }} is null then 'uncategorized'
    when try_cast({{ col }} as int) in (5411, 5422, 5441, 5451, 5462, 5499) then 'groceries'
    when try_cast({{ col }} as int) in (5812, 5813, 5814) then 'dining'
    when try_cast({{ col }} as int) in (5541, 5542, 4111, 4121, 4131, 4784, 7523) then 'transport'
    when try_cast({{ col }} as int) between 3000 and 3999
      or try_cast({{ col }} as int) in (4511, 4722, 7011, 7512) then 'travel'
    when try_cast({{ col }} as int) in (4812, 4814, 4816, 4899, 4900) then 'utilities'
    when try_cast({{ col }} as int) in (5912, 8011, 8021, 8043, 8062, 8099) then 'health'
    when try_cast({{ col }} as int) in (5815, 5816, 5817, 5818, 5968, 7832, 7841) then 'media & subscriptions'
    when try_cast({{ col }} as int) between 5000 and 5999 then 'shopping'
    else 'other'
end
{%- endmacro %}
