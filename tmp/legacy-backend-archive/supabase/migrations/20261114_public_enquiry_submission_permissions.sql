-- Restore public enquiry form submissions without exposing enquiry contents.
-- Existing rows are not modified.

alter table public.inquiries
  add column if not exists subject text not null default '',
  add column if not exists status text not null default 'New',
  add column if not exists status_before_archive text,
  add column if not exists replied_at timestamptz,
  add column if not exists archived_at timestamptz,
  add column if not exists submission_id uuid;

create unique index if not exists inquiries_submission_id_unique_idx
  on public.inquiries (submission_id);

alter table public.inquiries enable row level security;

drop policy if exists "visitors submit inquiries" on public.inquiries;
create policy "visitors submit inquiries" on public.inquiries
  for insert to anon, authenticated
  with check (
    length(trim(name)) between 2 and 120
    and length(trim(phone)) between 8 and 30
    and (email is null or (length(email) <= 254 and position('@' in email) > 1))
    and length(trim(subject)) <= 160
    and length(trim(message)) between 10 and 2000
    and status = 'New'
    and status_before_archive is null
    and replied_at is null
    and archived_at is null
  );

-- Anonymous visitors can submit only the customer-entered fields. Generated
-- identifiers, timestamps, and admin workflow fields remain database-owned.
revoke all on public.inquiries from anon, authenticated;
grant insert (name, phone, email, subject, message, submission_id)
  on public.inquiries to anon, authenticated;
grant select on public.inquiries to authenticated;

do $$
declare
  sequence_name text := pg_get_serial_sequence('public.inquiries', 'id');
begin
  if sequence_name is not null then
    execute format('grant usage, select on sequence %s to anon, authenticated', sequence_name);
  end if;
end;
$$;

-- Admin inboxes already open receive new rows live when Supabase Realtime is
-- available. Failure to enable the publication does not affect form inserts.
do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
    and not exists (
      select 1 from pg_publication_tables
      where pubname = 'supabase_realtime'
        and schemaname = 'public'
        and tablename = 'inquiries'
    ) then
    alter publication supabase_realtime add table public.inquiries;
  end if;
end;
$$;
