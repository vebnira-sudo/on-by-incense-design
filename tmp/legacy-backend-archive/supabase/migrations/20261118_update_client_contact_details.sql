-- Set the client's preferred public contact details in the shared settings.
insert into public.site_settings (key, value) values
  ('whatsapp_number', to_jsonb('919217299927'::text)),
  ('email', to_jsonb('sumit@gmail.com'::text))
on conflict (key) do update set value = excluded.value;
