-- Let an authenticated store admin permanently delete explicitly selected
-- enquiries from the simplified inbox. No rows are deleted by this migration.
create or replace function public.admin_delete_inquiries(p_ids bigint[])
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  deleted integer := 0;
begin
  if not coalesce(public.is_store_admin(), false) then
    raise exception 'You do not have permission to delete enquiries.' using errcode = '42501';
  end if;
  if coalesce(cardinality(p_ids), 0) < 1 or cardinality(p_ids) > 100 then
    raise exception 'Select between 1 and 100 enquiries.' using errcode = '22023';
  end if;

  delete from public.inquiries where id = any(p_ids);
  get diagnostics deleted = row_count;
  return jsonb_build_object('deleted_count', deleted);
end;
$$;

revoke all on function public.admin_delete_inquiries(bigint[]) from public, anon;
grant execute on function public.admin_delete_inquiries(bigint[]) to authenticated;
