-- Keep existing enquiry records private, but disable the enquiry feature.
-- Public visitors can no longer create new records through PostgREST.
drop policy if exists "visitors submit inquiries" on public.inquiries;
drop policy if exists "admins read inquiries" on public.inquiries;
revoke insert, select on public.inquiries from anon, authenticated;

do $$
declare
  insertable_columns text;
  target_function regprocedure;
  existing_job bigint;
begin
  select string_agg(pg_catalog.quote_ident(attname), ', ' order by attnum)
    into insertable_columns
    from pg_catalog.pg_attribute
   where attrelid = 'public.inquiries'::regclass
     and attnum > 0 and not attisdropped
     and attname in ('name','phone','email','subject','message','submission_id');
  if insertable_columns is not null then
    execute pg_catalog.format(
      'revoke insert (%s) on public.inquiries from anon, authenticated', insertable_columns
    );
  end if;

  -- Disable the old auto-archive job and admin enquiry RPCs without deleting
  -- any customer message.
  if pg_catalog.to_regclass('cron.job') is not null then
    for existing_job in execute
      'select jobid from cron.job where jobname = ''archive-resolved-inquiries-daily'''
    loop
      execute 'select cron.unschedule($1)' using existing_job;
    end loop;
  end if;

  foreach target_function in array array[
    pg_catalog.to_regprocedure('public.admin_inquiries_page(text[],text,date,date,integer)'),
    pg_catalog.to_regprocedure('public.admin_update_inquiries(bigint[],text)'),
    pg_catalog.to_regprocedure('public.admin_delete_archived_inquiries(bigint[])'),
    pg_catalog.to_regprocedure('public.admin_delete_inquiries(bigint[])'),
    pg_catalog.to_regprocedure('public.archive_resolved_inquiries()')
  ] loop
    if target_function is not null then
      execute pg_catalog.format(
        'revoke all on function %s from public, anon, authenticated', target_function
      );
    end if;
  end loop;

  if exists (select 1 from pg_catalog.pg_publication where pubname = 'supabase_realtime')
     and exists (
       select 1 from pg_catalog.pg_publication_tables
       where pubname = 'supabase_realtime'
         and schemaname = 'public' and tablename = 'inquiries'
     ) then
    alter publication supabase_realtime drop table public.inquiries;
  end if;
end;
$$;
