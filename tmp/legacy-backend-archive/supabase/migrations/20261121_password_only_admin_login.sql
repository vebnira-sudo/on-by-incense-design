-- Return the one approved Admin's Auth email so the login screen needs only a password.
-- The email is an identifier, not an authentication secret. Password verification,
-- sessions, and admin authorization continue to use Supabase Auth and RLS.
create or replace function public.get_store_admin_login_email()
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select case when count(*) = 1 then max(auth_user.email) else null end
  from public.store_admins as approved_admin
  join auth.users as auth_user on auth_user.id = approved_admin.user_id
  where auth_user.email is not null and auth_user.email <> '';
$$;

revoke all on function public.get_store_admin_login_email() from public;
grant execute on function public.get_store_admin_login_email() to anon, authenticated;

notify pgrst, 'reload schema';
