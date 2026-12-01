-- Remove the bucket-specific 8 MB restriction. Supabase's project-wide
-- Storage limit still applies according to the project's plan/settings.
update storage.buckets
set file_size_limit = null
where id = 'product-images';
