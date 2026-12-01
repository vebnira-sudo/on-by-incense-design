-- Improve only the original default copy. Keep any text the store owner has edited.
update public.site_settings
set value = to_jsonb('Furniture for your home and workspace · Visit our Kirti Nagar showroom'::text)
where key = 'announcement'
  and value in (
    to_jsonb('A considered collection of imported and Indian furniture'::text),
    to_jsonb('A considered collection of imported and Indian furniture · Visit our showroom for current pricing'::text)
  );

update public.site_settings
set value = to_jsonb('Explore imported and Indian furniture for your home, office, or interior design project.'::text)
where key = 'hero_description'
  and value in (
    to_jsonb('Discover premium imported and Indian furniture crafted for beautiful homes and professional spaces.'::text),
    to_jsonb('Discover premium imported and Indian furniture for beautiful homes and professional spaces.'::text)
  );

update public.products
set description = 'Contact us for dimensions, materials, and other product details.'
where description = 'Product details are available from our showroom.';
