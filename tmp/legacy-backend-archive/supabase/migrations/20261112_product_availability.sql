-- Keep unavailable products visible while preventing checkout until stock is confirmed. No product data is changed.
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
    if not product_row.availability_confirmed or not product_row.in_stock or (product_row.stock_quantity is not null and product_row.stock_quantity <= 0) then raise exception '% is currently unavailable for sale.', product_row.name using errcode='22023'; end if;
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
