# Export the current store data safely

Keep the Supabase project running during this migration. Use its SQL Editor to create a single JSON export, then save the result outside the website folder. Do not paste customer data, Admin credentials, or recovery codes into this repository or chat.

Run this read-only query as the project owner. It exports the existing store tables only; it does not include Auth users or password hashes:

```sql
select jsonb_build_object(
  'products', coalesce((select jsonb_agg(to_jsonb(p) order by p.id) from public.products p), '[]'::jsonb),
  'site_settings', coalesce((select jsonb_agg(jsonb_build_object('key', s.key, 'value', s.value) order by s.key) from public.site_settings s), '[]'::jsonb),
  'orders', coalesce((select jsonb_agg(to_jsonb(o) order by o.id) from public.orders o), '[]'::jsonb),
  'inquiries', coalesce((select jsonb_agg(to_jsonb(i) order by i.id) from public.inquiries i), '[]'::jsonb)
) as store_export;
```

Copy the `store_export` JSON value into a private file such as `C:\private\store-export.json`. If there are no enquiries, the export still includes an empty `inquiries` array. Keep a second encrypted backup of this export.

From the project PowerShell window with dependencies installed, preview the number of records first:

```powershell
.\.venv\Scripts\python.exe migrate_store_data.py "C:\private\store-export.json"
```

Check those counts against the Supabase tables. Then apply:

```powershell
.\.venv\Scripts\python.exe migrate_store_data.py "C:\private\store-export.json" --apply
```

The import creates `.bak` copies of existing JSON files before replacing them. It downloads photos from public Supabase Storage URLs into the persistent local uploads folder. If the bucket has private objects, export/download those files through Supabase Storage first and update their JSON paths before import. The migration tool does not copy or change anything in Supabase.

After importing, start the Python service and verify public product count, each photo, settings, all order totals/statuses, and enquiry messages against the export. Keep the original project and export until the Python site has passed the full checkout/Admin test on its final persistent-disk host.
