-- Private, rolling rate limit for the public contact-email Edge Function.
-- It stores only a one-way SHA-256 IP hash, not a raw IP address.
create schema if not exists private;

create table if not exists private.contact_email_rate_limits (
  ip_hash text not null,
  window_start timestamptz not null,
  attempt_count integer not null default 0 check (attempt_count > 0),
  primary key (ip_hash, window_start)
);

revoke all on schema private from public, anon, authenticated;
revoke all on private.contact_email_rate_limits from public, anon, authenticated;
grant usage on schema private to service_role;
grant all on private.contact_email_rate_limits to service_role;

create or replace function public.consume_contact_email_slot(p_ip_hash text)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  current_bucket timestamptz := date_trunc('minute', clock_timestamp());
  recent_count integer;
begin
  if p_ip_hash is null or p_ip_hash !~ '^[0-9a-f]{64}$' then
    return false;
  end if;

  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext(p_ip_hash));

  delete from private.contact_email_rate_limits
  where window_start < current_bucket - interval '10 minutes';

  select coalesce(sum(attempt_count), 0)::integer
    into recent_count
    from private.contact_email_rate_limits
    where ip_hash = p_ip_hash
      and window_start >= current_bucket - interval '9 minutes';

  if recent_count >= 5 then
    return false;
  end if;

  insert into private.contact_email_rate_limits (ip_hash, window_start, attempt_count)
  values (p_ip_hash, current_bucket, 1)
  on conflict (ip_hash, window_start)
  do update set attempt_count = private.contact_email_rate_limits.attempt_count + 1;

  return true;
end;
$$;

revoke all on function public.consume_contact_email_slot(text) from public, anon, authenticated;
grant execute on function public.consume_contact_email_slot(text) to service_role;

create or replace function public.contact_email_service_ready()
returns boolean
language sql
security definer
set search_path = ''
as $$
  select to_regprocedure('public.consume_contact_email_slot(text)') is not null
$$;

revoke all on function public.contact_email_service_ready() from public, anon, authenticated;
grant execute on function public.contact_email_service_ready() to service_role;
