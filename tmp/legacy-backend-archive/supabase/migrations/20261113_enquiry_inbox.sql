-- Paged, private enquiry management with reversible archive and optional cron.
-- Existing enquiry text and contact details are preserved.

alter table public.inquiries
  add column if not exists subject text not null default '',
  add column if not exists status text not null default 'New',
  add column if not exists status_before_archive text,
  add column if not exists replied_at timestamptz,
  add column if not exists archived_at timestamptz;

do $$ begin
  alter table public.inquiries add constraint inquiries_status_valid
    check (status in ('New','Pending','Replied','Archived'));
exception when duplicate_object then null; end $$;

do $$ begin
  alter table public.inquiries add constraint inquiries_archive_status_valid
    check (status_before_archive is null or status_before_archive in ('New','Pending','Replied'));
exception when duplicate_object then null; end $$;

create index if not exists inquiries_status_created_id_idx
  on public.inquiries (status, created_at desc, id desc);
create index if not exists inquiries_created_id_idx
  on public.inquiries (created_at desc, id desc);
create index if not exists inquiries_replied_at_idx
  on public.inquiries (replied_at)
  where status = 'Replied';
create extension if not exists pg_trgm;
do $$
declare operator_schema text;
begin
  select namespace.nspname into operator_schema
  from pg_catalog.pg_opclass as opclass
  join pg_catalog.pg_namespace as namespace on namespace.oid=opclass.opcnamespace
  join pg_catalog.pg_am as access_method on access_method.oid=opclass.opcmethod
  where opclass.opcname='gin_trgm_ops' and access_method.amname='gin'
  limit 1;
  if operator_schema is null then raise exception 'The pg_trgm search index is unavailable.'; end if;
  execute pg_catalog.format('create index if not exists inquiries_name_search_idx on public.inquiries using gin (lower(name) %I.gin_trgm_ops)',operator_schema);
  execute pg_catalog.format('create index if not exists inquiries_email_search_idx on public.inquiries using gin (lower(coalesce(email, %L)) %I.gin_trgm_ops)','',operator_schema);
  execute pg_catalog.format('create index if not exists inquiries_phone_search_idx on public.inquiries using gin (lower(phone) %I.gin_trgm_ops)',operator_schema);
  execute pg_catalog.format('create index if not exists inquiries_subject_search_idx on public.inquiries using gin (lower(subject) %I.gin_trgm_ops)',operator_schema);
end $$;

insert into public.site_settings (key,value) values
  ('auto_archive_resolved_enabled','false'::jsonb),
  ('auto_archive_resolved_days','30'::jsonb)
on conflict (key) do nothing;

drop policy if exists "visitors read site settings" on public.site_settings;
create policy "visitors read site settings" on public.site_settings
  for select to anon, authenticated
  using (key not in ('auto_archive_resolved_enabled','auto_archive_resolved_days'));

create or replace function public.admin_inquiries_page(
  p_statuses text[], p_search text, p_from date, p_to date, p_page integer
)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  page_number integer := greatest(coalesce(p_page,1),1);
  search_value text := lower(left(trim(coalesce(p_search,'')),160));
  result_value jsonb;
begin
  if not coalesce(public.is_store_admin(),false) then
    raise exception 'You do not have permission to view enquiries.' using errcode='42501';
  end if;
  if page_number > 100000 then
    raise exception 'Choose a valid enquiry page.' using errcode='22023';
  end if;
  if p_from is not null and p_to is not null and p_from > p_to then
    raise exception 'The start date must be before the end date.' using errcode='22023';
  end if;
  if coalesce(cardinality(p_statuses),0) < 1
    or not (p_statuses <@ array['New','Pending','Replied','Archived']::text[]) then
    raise exception 'Choose a valid enquiry status.' using errcode='22023';
  end if;

  with base as materialized (
    select id, created_at, name, phone, email, subject, message, status,
      status_before_archive, replied_at, archived_at
    from public.inquiries
    where (p_from is null or created_at >= p_from::timestamptz)
      and (p_to is null or created_at < (p_to + 1)::timestamptz)
      and (search_value = '' or
        lower(name) like '%' || search_value || '%' or
        lower(coalesce(email,'')) like '%' || search_value || '%' or
        lower(phone) like '%' || search_value || '%' or
        lower(subject) like '%' || search_value || '%')
  ), filtered as materialized (
    select * from base where status = any(p_statuses)
  )
  select jsonb_build_object(
    'items', coalesce((
      select jsonb_agg(to_jsonb(page_row) order by page_row.created_at desc, page_row.id desc)
      from (
        select * from filtered
        order by created_at desc, id desc
        limit 20 offset ((page_number - 1) * 20)
      ) as page_row
    ), '[]'::jsonb),
    'total', (select count(*) from filtered),
    'page', page_number,
    'page_size', 20,
    'counts', (select jsonb_build_object(
      'New', count(*) filter (where status='New'),
      'Pending', count(*) filter (where status='Pending'),
      'Replied', count(*) filter (where status='Replied'),
      'Archived', count(*) filter (where status='Archived')
    ) from base)
  ) into result_value;
  return result_value;
end;
$$;

create or replace function public.admin_update_inquiries(p_ids bigint[], p_action text)
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  changed integer := 0;
begin
  if not coalesce(public.is_store_admin(),false) then
    raise exception 'You do not have permission to update enquiries.' using errcode='42501';
  end if;
  if coalesce(cardinality(p_ids),0) < 1 or cardinality(p_ids) > 100 then
    raise exception 'Select between 1 and 100 enquiries.' using errcode='22023';
  end if;
  if p_action is null or p_action not in ('Pending','Replied','Archived','Restore') then
    raise exception 'Choose a valid enquiry action.' using errcode='22023';
  end if;

  if p_action = 'Archived' then
    update public.inquiries set
      status_before_archive = case when status <> 'Archived' then status else status_before_archive end,
      status = 'Archived', archived_at = coalesce(archived_at,now())
    where id = any(p_ids) and status <> 'Archived';
  elsif p_action = 'Restore' then
    update public.inquiries set
      status = coalesce(status_before_archive,'Pending'), status_before_archive = null,
      archived_at = null
    where id = any(p_ids) and status = 'Archived';
  elsif p_action = 'Pending' then
    update public.inquiries set
      status = 'Pending', replied_at = null, status_before_archive = null, archived_at = null
    where id = any(p_ids) and status <> 'Archived' and status <> 'Pending';
  else
    update public.inquiries set
      status = 'Replied', replied_at = coalesce(replied_at,now()),
      status_before_archive = null, archived_at = null
    where id = any(p_ids) and status <> 'Archived' and status <> 'Replied';
  end if;
  get diagnostics changed = row_count;
  return jsonb_build_object('updated_count',changed);
end;
$$;

create or replace function public.admin_delete_archived_inquiries(p_ids bigint[])
returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  deleted integer := 0;
begin
  if not coalesce(public.is_store_admin(),false) then
    raise exception 'You do not have permission to delete enquiries.' using errcode='42501';
  end if;
  if coalesce(cardinality(p_ids),0) < 1 or cardinality(p_ids) > 100 then
    raise exception 'Select between 1 and 100 archived enquiries.' using errcode='22023';
  end if;
  delete from public.inquiries where id = any(p_ids) and status = 'Archived';
  get diagnostics deleted = row_count;
  return jsonb_build_object('deleted_count',deleted);
end;
$$;

create or replace function public.archive_resolved_inquiries()
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
  archive_enabled boolean;
  archive_days integer;
  changed integer := 0;
begin
  select coalesce((value #>> '{}')::boolean,false) into archive_enabled
    from public.site_settings where key='auto_archive_resolved_enabled';
  if not coalesce(archive_enabled,false) then return 0; end if;
  select coalesce((value #>> '{}')::integer,30) into archive_days
    from public.site_settings where key='auto_archive_resolved_days';
  archive_days := greatest(30,least(coalesce(archive_days,30),90));
  update public.inquiries set
    status_before_archive = 'Replied', status = 'Archived', archived_at = now()
  where status = 'Replied' and replied_at is not null
    and replied_at < now() - pg_catalog.make_interval(days => archive_days);
  get diagnostics changed = row_count;
  return changed;
end;
$$;

revoke all on function public.admin_inquiries_page(text[],text,date,date,integer) from public, anon;
revoke all on function public.admin_update_inquiries(bigint[],text) from public, anon;
revoke all on function public.admin_delete_archived_inquiries(bigint[]) from public, anon;
revoke all on function public.archive_resolved_inquiries() from public, anon, authenticated;
grant execute on function public.admin_inquiries_page(text[],text,date,date,integer) to authenticated;
grant execute on function public.admin_update_inquiries(bigint[],text) to authenticated;
grant execute on function public.admin_delete_archived_inquiries(bigint[]) to authenticated;

-- Supabase Cron runs this database function once daily. Only replied messages
-- older than the owner's selected period are eligible; new/pending are untouched.
create extension if not exists pg_cron with schema pg_catalog;
do $$
declare existing_job bigint;
begin
  for existing_job in select jobid from cron.job where jobname='archive-resolved-inquiries-daily' loop
    perform cron.unschedule(existing_job);
  end loop;
  perform cron.schedule('archive-resolved-inquiries-daily','17 2 * * *',
    'select public.archive_resolved_inquiries();');
end $$;

notify pgrst, 'reload schema';
