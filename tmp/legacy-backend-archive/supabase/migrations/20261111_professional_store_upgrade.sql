-- Incremental upgrade. Run after the original setup.sql; existing records are preserved.
alter table public.products
  add column if not exists sale_price_paise bigint,
  add column if not exists sale_active boolean not null default false,
  add column if not exists sale_start_at timestamptz,
  add column if not exists sale_end_at timestamptz,
  add column if not exists sale_stack_discounts boolean not null default false,
  add column if not exists is_demo boolean not null default false,
  add column if not exists demo_approved boolean not null default true;

do $$ begin
  alter table public.products add constraint products_sale_price_valid
    check (sale_price_paise is null or (sale_price_paise > 0 and sale_price_paise < price_paise));
exception when duplicate_object then null; end $$;

drop policy if exists "visitors read active products" on public.products;
create policy "visitors read published products" on public.products
  for select to anon, authenticated
  using ((active and (not is_demo or demo_approved)) or (select public.is_store_admin()));

insert into public.site_settings (key, value) values
  ('hero_description', to_jsonb('Explore imported and Indian furniture for your home, office, or interior design project.'::text)),
  ('hero_image', to_jsonb('/assets/images/WhatsApp Image 2026-11-11 at 10.19.58 AM.jpeg'::text)),
  ('hero_cta_text', to_jsonb('Shop Furniture'::text)),
  ('hero_cta_url', to_jsonb('/shop.html'::text)),
  ('promotional_heading', to_jsonb('Buy More. Save More.'::text)),
  ('special_offers_enabled', 'true'::jsonb),
  ('new_arrivals_enabled', 'true'::jsonb)
on conflict (key) do nothing;

-- Replace only the original seed heading; keep any heading already customized by the owner.
update public.site_settings
set value = to_jsonb('Furniture That Defines Your Space'::text)
where key = 'homepage_heading'
  and value = to_jsonb('Make room for the remarkable.'::text);

-- Hidden illustrative listings for owner preview only. No real features, stock,
-- imagery, or client inventory are claimed. All remain unpublished and unapproved.
with sample_catalog(slug,name,category,price_paise,description,images,in_stock,availability_confirmed,
  featured,bestseller,new_arrival,discount_eligible,active,is_demo,demo_approved) as (values
  ('sample-velvet-accent-chair','Sample Velvet Accent Chair','Chairs',2199900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-mid-century-lounge-chair','Sample Mid-Century Lounge Chair','Chairs',2799900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-wishbone-dining-chair','Sample Wishbone Dining Chair','Chairs',1299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-cane-back-chair','Sample Cane Back Chair','Chairs',1599900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-upholstered-dining-chair','Sample Upholstered Dining Chair','Chairs',899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-wingback-chair','Sample Wingback Chair','Chairs',3299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-rocking-chair','Sample Rocking Chair','Chairs',1899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-swivel-lounge-chair','Sample Swivel Lounge Chair','Chairs',2499900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-folding-balcony-chair','Sample Folding Balcony Chair','Chairs',749900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-tufted-lounge-chair','Sample Tufted Lounge Chair','Chairs',2999900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-metal-frame-chair','Sample Metal Frame Chair','Chairs',1199900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-contemporary-2-seater-sofa','Sample Contemporary 2-Seater Sofa','Sofas',6899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-linen-loveseat','Sample Linen Loveseat','Sofas',7499900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-curved-lounge-sofa','Sample Curved Lounge Sofa','Sofas',10999900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-modular-corner-sofa','Sample Modular Corner Sofa','Sofas',13999900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-compact-sofa-bed','Sample Compact Sofa Bed','Sofas',6199900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-buttoned-3-seater-sofa','Sample Buttoned 3-Seater Sofa','Sofas',9999900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-outdoor-loveseat','Sample Outdoor Loveseat','Sofas',5799900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-chaise-lounge-sofa','Sample Chaise Lounge Sofa','Sofas',11499900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-compact-2-seater-sofa','Sample Compact 2-Seater Sofa','Sofas',5599900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-round-pedestal-table','Sample Round Pedestal Table','Tables',2899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-solid-wood-dining-table','Sample Solid Wood Dining Table','Tables',6299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-nesting-side-tables','Sample Nesting Side Tables','Tables',1699900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-rectangular-coffee-table','Sample Rectangular Coffee Table','Tables',2499900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-glass-top-console-table','Sample Glass Top Console Table','Tables',3199900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-extendable-dining-table','Sample Extendable Dining Table','Tables',7299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-marble-effect-side-table','Sample Marble Effect Side Table','Tables',1399900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-writing-desk-table','Sample Writing Desk Table','Tables',3899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-narrow-entry-table','Sample Narrow Entry Table','Tables',2099900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-compact-work-desk','Sample Compact Work Desk','Office',2799900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-height-adjustable-desk','Sample Height Adjustable Desk','Office',6299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-ergonomic-task-chair','Sample Ergonomic Task Chair','Office',1899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-executive-office-chair','Sample Executive Office Chair','Office',3499900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-two-person-office-desk','Sample Two-Person Office Desk','Office',5899900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-office-storage-cabinet','Sample Office Storage Cabinet','Office',2599900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-meeting-room-table','Sample Meeting Room Table','Office',8999900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-reception-lounge-chair','Sample Reception Lounge Chair','Office',2299900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false),
  ('sample-compact-office-workstation','Sample Compact Office Workstation','Office',3199900,'Illustrative sample listing for owner preview. Replace with verified product details before publishing.','{}',false,false,false,false,false,true,false,true,false)
), existing_counts as (
  select category, count(*)::integer as product_count from public.products group by category
), ranked_samples as (
  select sample_catalog.*,
    row_number() over (partition by category order by slug) as category_rank,
    row_number() over (order by case category when 'Chairs' then 1 when 'Sofas' then 2 when 'Tables' then 3 else 4 end, slug) as overall_rank
  from sample_catalog
  where not exists (select 1 from public.products where products.slug = sample_catalog.slug)
), catalog_capacity as (
  select greatest(0, 50 - count(*))::bigint as slots_remaining from public.products
)
insert into public.products
  (slug,name,category,price_paise,description,images,in_stock,availability_confirmed,
   featured,bestseller,new_arrival,discount_eligible,active,is_demo,demo_approved)
select sample.slug,sample.name,sample.category,sample.price_paise,sample.description,array[]::text[],
  sample.in_stock,sample.availability_confirmed,sample.featured,sample.bestseller,sample.new_arrival,
  sample.discount_eligible,sample.active,sample.is_demo,sample.demo_approved
from ranked_samples as sample
cross join catalog_capacity as capacity
left join existing_counts as current on current.category=sample.category
where sample.category_rank <= greatest(0,
    case sample.category when 'Chairs' then 15 when 'Sofas' then 12 when 'Tables' then 12 when 'Office' then 11 else 0 end
    - coalesce(current.product_count,0))
  and sample.overall_rank <= capacity.slots_remaining
on conflict (slug) do nothing;

create or replace function public.quote_store_cart(p_items jsonb)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare
  cart_item record;
  product_row public.products%rowtype;
  line_items jsonb := '[]'::jsonb;
  tiers_value jsonb;
  tier jsonb;
  next_tier jsonb := null;
  subtotal bigint := 0;
  eligible_subtotal bigint := 0;
  eligible_units integer := 0;
  discount_percent integer := 0;
  discount_value bigint := 0;
  max_percent integer := 15;
  max_discount bigint := 0;
  discounts_on boolean := true;
  free_delivery boolean := false;
  min_price bigint := 0;
  unit_price bigint;
  sale_is_valid boolean;
  line_eligible boolean;
begin
  if jsonb_typeof(p_items) <> 'array' or jsonb_array_length(p_items) = 0 then
    raise exception 'Your bag is empty.' using errcode = '22023';
  end if;
  select value into tiers_value from public.site_settings where key = 'tiers';
  select coalesce((select (value #>> '{}')::integer from public.site_settings where key='max_discount_percent'),15) into max_percent;
  select coalesce((select (value #>> '{}')::bigint from public.site_settings where key='max_discount_paise'),0) into max_discount;
  select coalesce((select (value #>> '{}')::boolean from public.site_settings where key='discounts_enabled'),true) into discounts_on;
  select coalesce((select (value #>> '{}')::boolean from public.site_settings where key='free_delivery_enabled'),false) into free_delivery;
  select coalesce((select (value #>> '{}')::bigint from public.site_settings where key='min_eligible_price_paise'),0) into min_price;
  for cart_item in select (cart.item->>'product_id')::bigint as product_id, (cart.item->>'quantity')::integer as quantity from jsonb_array_elements(p_items) as cart(item) loop
    if cart_item.quantity < 1 or cart_item.quantity > 99 then raise exception 'Choose a quantity between 1 and 99.' using errcode='22023'; end if;
    select * into product_row from public.products
      where id=cart_item.product_id and active=true and (not is_demo or demo_approved);
    if not found then raise exception 'A product in your bag is no longer available.' using errcode='22023'; end if;
    if product_row.availability_confirmed and not product_row.in_stock then raise exception '% is currently out of stock.', product_row.name using errcode='22023'; end if;
    if product_row.stock_quantity is not null and cart_item.quantity > product_row.stock_quantity then raise exception 'Only % of % are available.', product_row.stock_quantity, product_row.name using errcode='22023'; end if;
    sale_is_valid := coalesce(product_row.sale_active,false)
      and product_row.sale_price_paise is not null
      and product_row.sale_price_paise > 0 and product_row.sale_price_paise < product_row.price_paise
      and (product_row.sale_start_at is null or product_row.sale_start_at <= now())
      and (product_row.sale_end_at is null or product_row.sale_end_at > now());
    unit_price := case when sale_is_valid then product_row.sale_price_paise else product_row.price_paise end;
    line_eligible := product_row.discount_eligible
      and (not sale_is_valid or product_row.sale_stack_discounts)
      and unit_price >= min_price;
    subtotal := subtotal + unit_price * cart_item.quantity;
    if line_eligible then
      eligible_units := eligible_units + cart_item.quantity;
      eligible_subtotal := eligible_subtotal + unit_price * cart_item.quantity;
    end if;
    line_items := line_items || jsonb_build_array(jsonb_build_object(
      'product_id',product_row.id,'name',product_row.name,'slug',product_row.slug,
      'quantity',cart_item.quantity,'price_paise',unit_price,'regular_price_paise',product_row.price_paise,
      'line_total_paise',unit_price * cart_item.quantity,'image',product_row.images[1],
      'on_sale',sale_is_valid,'sale_saving_paise',case when sale_is_valid then (product_row.price_paise-unit_price)*cart_item.quantity else 0 end,
      'discount_eligible',line_eligible
    ));
  end loop;
  if discounts_on then
    for tier in select t.item from jsonb_array_elements(coalesce(tiers_value,'[]'::jsonb)) as t(item) loop
      if eligible_units >= coalesce((tier->>'min_items')::integer,0) then discount_percent := greatest(discount_percent,coalesce((tier->>'percent')::integer,0)); end if;
    end loop;
  end if;
  discount_percent := least(discount_percent,greatest(max_percent,0),100);
  discount_value := round(eligible_subtotal * discount_percent / 100.0)::bigint;
  if max_discount > 0 then discount_value := least(discount_value,max_discount); end if;
  discount_value := least(discount_value,eligible_subtotal,subtotal);
  if discounts_on and (max_discount=0 or discount_value < max_discount) then
    select t.item into next_tier from jsonb_array_elements(coalesce(tiers_value,'[]'::jsonb)) as t(item)
      where coalesce((t.item->>'min_items')::integer,0)>eligible_units
        and coalesce((t.item->>'percent')::integer,0)>discount_percent
      order by (t.item->>'min_items')::integer limit 1;
  end if;
  return jsonb_build_object(
    'lines',line_items,'subtotal_paise',subtotal,'eligible_subtotal_paise',eligible_subtotal,
    'eligible_units',eligible_units,'discount_percent',discount_percent,'discount_paise',discount_value,
    'total_paise',subtotal-discount_value,'free_delivery',free_delivery,'discounts_enabled',discounts_on,
    'delivery_note',case when free_delivery then 'Free delivery is enabled by the showroom.' else 'Delivery charges to be confirmed by the showroom.' end,
    'tiers',coalesce(tiers_value,'[]'::jsonb),'next_tier',next_tier
  );
end;
$$;
