-- Leave public contact email blank until the store owner adds one in Admin > Store Details.
-- This changes only the previous preset contact address, not Supabase Auth accounts.
update public.site_settings
set value = to_jsonb(''::text)
where key = 'email'
  and value = to_jsonb('sumit@gmail.com'::text);
