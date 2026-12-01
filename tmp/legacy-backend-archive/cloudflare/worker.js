const SESSION_COOKIE = "__Host-onby_session";
const SESSION_SECONDS = 60 * 60 * 12;
const PBKDF2_ITERATIONS = 600000;
const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

class HttpError extends Error { constructor(status, message) { super(message); this.status = status; } }
const json = (value, status = 200, headers = {}) => new Response(JSON.stringify(value), { status, headers: { ...JSON_HEADERS, ...headers } });
const fail = (status, message) => { throw new HttpError(status, message); };
const b64 = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
const randomToken = (length = 32) => b64(crypto.getRandomValues(new Uint8Array(length)));
const digest = async (value) => b64(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
const passwordHash = async (password, salt, iterations = PBKDF2_ITERATIONS) => {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  return b64(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: Uint8Array.from(atob(salt.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)), iterations }, key, 256));
};
const safeEqual = (a, b) => { if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false; let n = 0; for (let i = 0; i < a.length; i++) n |= a.charCodeAt(i) ^ b.charCodeAt(i); return n === 0; };
const parseJson = async (request) => { try { return await request.json(); } catch { fail(400, "Send valid JSON."); } };
const setting = async (db, key, fallback = null) => { const row = await db.prepare("SELECT value_json FROM site_settings WHERE key=?").bind(key).first(); if (!row) return fallback; try { return JSON.parse(row.value_json); } catch { return row.value_json; } };
const settings = async (db) => { const { results = [] } = await db.prepare("SELECT key,value_json FROM site_settings").all(); const out = {}; for (const row of results) { try { out[row.key] = JSON.parse(row.value_json); } catch { out[row.key] = row.value_json; } } return out; };
const productFromRow = (row) => ({ ...row, images: JSON.parse(row.images_json || "[]") });
const products = async (db, admin = false) => { const { results = [] } = await db.prepare(`SELECT * FROM products ${admin ? "" : "WHERE active=1 AND (is_demo=0 OR demo_approved=1)"} ORDER BY id`).all(); return results.map(productFromRow); };
const bodyObject = (body) => body && typeof body === "object" && !Array.isArray(body) ? body : fail(400, "Invalid request data.");
const validPassword = (value) => typeof value === "string" && value.length >= 12 && /[a-z]/.test(value) && /[A-Z]/.test(value) && /\d/.test(value) && /[^A-Za-z\d]/.test(value);

async function rateLimit(db, request, action) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const bucket = await digest(`${action}:${ip}`);
  const now = Math.floor(Date.now() / 1000);
  await db.prepare("DELETE FROM auth_rate_limits WHERE window_started_at < ?").bind(now - 900).run();
  await db.prepare("INSERT INTO auth_rate_limits(bucket,window_started_at,attempts) VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET attempts=CASE WHEN window_started_at < ? THEN 1 ELSE attempts+1 END, window_started_at=CASE WHEN window_started_at < ? THEN excluded.window_started_at ELSE window_started_at END").bind(bucket, now, now - 900, now - 900).run();
  const row = await db.prepare("SELECT attempts FROM auth_rate_limits WHERE bucket=?").bind(bucket).first();
  if (row?.attempts > 10) fail(429, "Too many attempts. Please wait 15 minutes and try again.");
}

async function adminSession(request, env) {
  const token = request.headers.get("Cookie")?.split(";").map((v) => v.trim()).find((v) => v.startsWith(`${SESSION_COOKIE}=`))?.slice(SESSION_COOKIE.length + 1);
  if (!token) fail(401, "Please sign in to continue.");
  const hash = await digest(token);
  const now = Math.floor(Date.now() / 1000);
  const row = await env.DB.prepare("SELECT token_hash FROM admin_sessions WHERE token_hash=? AND expires_at>?").bind(hash, now).first();
  if (!row) fail(401, "Your session has expired. Please sign in again.");
  return hash;
}
function verifyOrigin(request) {
  const origin = request.headers.get("Origin");
  if (!origin || new URL(origin).host !== new URL(request.url).host) fail(403, "This request could not be verified.");
}
const sessionCookie = (token, age = SESSION_SECONDS) => `${SESSION_COOKIE}=${token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${age}`;
function slugify(value) { return String(value || "product").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "product"; }

async function quote(db, items) {
  if (!Array.isArray(items) || !items.length || items.length > 100) fail(400, "Your cart is empty or too large.");
  const config = await settings(db); const tiers = config.tiers || [];
  let subtotal = 0, eligibleSubtotal = 0, eligibleUnits = 0; const lines = [];
  for (const item of items) {
    const id = Number(item.product_id), qty = Number(item.quantity);
    if (!Number.isSafeInteger(id) || !Number.isInteger(qty) || qty < 1 || qty > 99) fail(400, "Choose a quantity between 1 and 99.");
    const row = await db.prepare("SELECT * FROM products WHERE id=? AND active=1 AND (is_demo=0 OR demo_approved=1)").bind(id).first();
    if (!row) fail(400, "A product in your bag is no longer available.");
    const p = productFromRow(row);
    if (!p.availability_confirmed || !p.in_stock || (p.stock_quantity != null && p.stock_quantity <= 0)) fail(400, `${p.name} is currently unavailable for sale.`);
    if (p.stock_quantity != null && qty > p.stock_quantity) fail(400, `Only ${p.stock_quantity} of ${p.name} are available.`);
    const now = Date.now(); const sale = p.sale_active && p.sale_price_paise > 0 && p.sale_price_paise < p.price_paise && (!p.sale_start_at || Date.parse(p.sale_start_at) <= now) && (!p.sale_end_at || Date.parse(p.sale_end_at) > now);
    const price = sale ? p.sale_price_paise : p.price_paise; const total = price * qty;
    if (!Number.isSafeInteger(total)) fail(400, "The cart total is invalid.");
    const eligible = Boolean(p.discount_eligible) && (!sale || p.sale_stack_discounts) && price >= Number(config.min_eligible_price_paise || 0);
    subtotal += total; if (eligible) { eligibleSubtotal += total; eligibleUnits += qty; }
    lines.push({ product_id:p.id, name:p.name, slug:p.slug, quantity:qty, price_paise:price, line_total_paise:total, image:p.images[0] || "", on_sale:Boolean(sale), sale_saving_paise:sale ? (p.price_paise-price)*qty : 0, discount_eligible:eligible });
  }
  let percent = 0;
  if (config.discounts_enabled !== false) for (const tier of tiers) if (eligibleUnits >= Number(tier.min_items)) percent = Math.max(percent, Number(tier.percent) || 0);
  percent = Math.min(percent, Number(config.max_discount_percent ?? 15), 100);
  let discount = Math.round(eligibleSubtotal * percent / 100); if (Number(config.max_discount_paise) > 0) discount = Math.min(discount, Number(config.max_discount_paise));
  discount = Math.min(discount, eligibleSubtotal, subtotal);
  const next = tiers.find((tier) => tier.min_items > eligibleUnits) || null;
  return { lines, subtotal_paise:subtotal, eligible_subtotal_paise:eligibleSubtotal, eligible_units:eligibleUnits, discount_percent:percent, discount_paise:discount, total_paise:subtotal-discount, free_delivery:Boolean(config.free_delivery_enabled), discounts_enabled:config.discounts_enabled !== false, delivery_note:"Delivery charges and availability will be confirmed by the showroom.", tiers, next_tier:next };
}

function orderWhatsapp(settings, customer, quote, ref) {
  const money = (paise) => (Number(paise) / 100).toLocaleString("en-IN", { minimumFractionDigits:2 });
  const lines = quote.lines.map((line) => `${line.name} × ${line.quantity} × ₹${money(line.price_paise)}`);
  const msg = [`Hello ${settings.business_name || "ON BY INCENSE DESIGN"},`, "", "I would like to place this furniture order.", `Message reference: ${ref}`, `Customer name: ${customer.customer_name}`, `Phone: ${customer.phone}`, `Address: ${customer.address}, ${customer.city}, ${customer.state}${customer.postal_code ? ", " + customer.postal_code : ""}`, "", "Products:", ...lines, "", `Subtotal: ₹${money(quote.subtotal_paise)}`, `Bundle saving: ₹${money(quote.discount_paise)}`, `Estimated total: ₹${money(quote.total_paise)}`, "Delivery charges and final availability to be confirmed by the showroom."].join("\n");
  return `https://wa.me/${String(settings.whatsapp_number || "").replace(/\D/g, "")}?text=${encodeURIComponent(msg)}`;
}

async function route(request, env) {
  const { pathname, searchParams } = new URL(request.url); const method = request.method.toUpperCase(); const db = env.DB;
  if (pathname === "/api/admin/setup" && method === "POST") {
    verifyOrigin(request); await rateLimit(db, request, "setup");
    if (!env.BOOTSTRAP_SECRET || request.headers.get("x-bootstrap-secret") !== env.BOOTSTRAP_SECRET) fail(403, "The one-time setup key is invalid.");
    if (await db.prepare("SELECT id FROM admin_account WHERE id=1").first()) fail(409, "Admin setup has already been completed.");
    const body = bodyObject(await parseJson(request)); if (!validPassword(body.password)) fail(400, "Use 12+ characters with upper and lower case, a number, and a symbol.");
    const salt = randomToken(16), recovery = randomToken(24), hash = await passwordHash(body.password, salt);
    await db.prepare("INSERT INTO admin_account(id,password_salt,password_hash,password_iterations,recovery_hash) VALUES(1,?,?,?,?)").bind(salt, hash, PBKDF2_ITERATIONS, await digest(recovery)).run();
    return json({ message:"Admin is ready. Save this recovery code now; it will not be shown again.", recovery_code:recovery }, 201);
  }
  if (pathname === "/api/admin/login" && method === "POST") {
    verifyOrigin(request); await rateLimit(db, request, "login");
    const body = bodyObject(await parseJson(request)); const admin = await db.prepare("SELECT * FROM admin_account WHERE id=1").first();
    if (!admin) fail(503, "Admin setup is not complete.");
    const supplied = await passwordHash(String(body.password || ""), admin.password_salt, admin.password_iterations);
    if (!safeEqual(supplied, admin.password_hash)) fail(401, "That password is not correct.");
    const token = randomToken(); const now = Math.floor(Date.now()/1000); await db.prepare("INSERT INTO admin_sessions(token_hash,created_at,expires_at) VALUES(?,?,?)").bind(await digest(token),now,now+SESSION_SECONDS).run();
    return json({ username:"Administrator" },200,{ "set-cookie":sessionCookie(token) });
  }
  if (pathname === "/api/admin/me" && method === "GET") { await adminSession(request,env); return json({ username:"Administrator" }); }
  if (pathname === "/api/admin/logout" && method === "POST") { verifyOrigin(request); const hash=await adminSession(request,env); await db.prepare("DELETE FROM admin_sessions WHERE token_hash=?").bind(hash).run(); return json({message:"Signed out."},200,{"set-cookie":sessionCookie("",0)}); }
  if (pathname === "/api/admin/password-recovery" && method === "POST") {
    verifyOrigin(request); await rateLimit(db,request,"recovery"); const body=bodyObject(await parseJson(request));
    const admin=await db.prepare("SELECT * FROM admin_account WHERE id=1").first(); if(!admin) fail(503,"Admin setup is not complete.");
    if (!safeEqual(await digest(String(body.recovery_code||"")),admin.recovery_hash)) fail(401,"The recovery code is incorrect.");
    if (!validPassword(body.new_password)) fail(400,"Use 12+ characters with upper and lower case, a number, and a symbol.");
    const salt=randomToken(16), recovery=randomToken(24), hash=await passwordHash(body.new_password,salt);
    await db.prepare("UPDATE admin_account SET password_salt=?,password_hash=?,password_iterations=?,recovery_hash=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=1").bind(salt,hash,PBKDF2_ITERATIONS,await digest(recovery)).run();
    await db.prepare("DELETE FROM admin_sessions").run(); return json({message:"Password updated. Save the new recovery code; it will not be shown again.",recovery_code:recovery},200,{"set-cookie":sessionCookie("",0)});
  }
  if (pathname.startsWith("/api/admin/")) {
    if (!['GET','HEAD','OPTIONS'].includes(method)) verifyOrigin(request);
    const session=await adminSession(request,env);
    if(pathname==="/api/admin/password" && method==="POST") {
      const body=bodyObject(await parseJson(request)); const admin=await db.prepare("SELECT * FROM admin_account WHERE id=1").first();
      if(!safeEqual(await passwordHash(String(body.current_password||""),admin.password_salt,admin.password_iterations),admin.password_hash)) fail(401,"Current password is incorrect.");
      if(!validPassword(body.new_password)) fail(400,"Use 12+ characters with upper and lower case, a number, and a symbol.");
      const salt=randomToken(16), hash=await passwordHash(body.new_password,salt); await db.prepare("UPDATE admin_account SET password_salt=?,password_hash=?,password_iterations=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=1").bind(salt,hash,PBKDF2_ITERATIONS).run();
      await db.prepare("DELETE FROM admin_sessions").run(); const token=randomToken(),now=Math.floor(Date.now()/1000); await db.prepare("INSERT INTO admin_sessions(token_hash,created_at,expires_at) VALUES(?,?,?)").bind(await digest(token),now,now+SESSION_SECONDS).run(); return json({message:"Password updated."},200,{"set-cookie":sessionCookie(token)});
    }
    if(pathname==="/api/admin/products" && method==="GET") return json(await products(db,true));
    if(pathname==="/api/admin/products" && method==="POST") return json(await saveProduct(db,bodyObject(await parseJson(request))),201);
    if(pathname.startsWith("/api/admin/products/") && method==="PUT") return json(await saveProduct(db,bodyObject(await parseJson(request)),decodeURIComponent(pathname.split("/").pop())));
    if(pathname.startsWith("/api/admin/products/") && method==="DELETE") { const id=decodeURIComponent(pathname.split("/").pop()); await db.prepare("UPDATE products SET active=0 WHERE id=?").bind(id).run(); return json({message:"Product archived."}); }
    if(pathname==="/api/admin/demo-products/unapproved" && method==="DELETE") { const result=await db.prepare("DELETE FROM products WHERE is_demo=1 AND demo_approved=0").run(); return json({deleted_count:result.meta?.changes||0}); }
    if(pathname==="/api/admin/demo-products/hide" && method==="POST") { const result=await db.prepare("UPDATE products SET active=0 WHERE is_demo=1").run(); return json({hidden_count:result.meta?.changes||0}); }
    if(pathname==="/api/admin/uploads" && method==="POST") {
      const form=await request.formData(), file=form.get("file"); if(!(file instanceof File)||!/^image\/(jpeg|png|webp)$/.test(file.type)) fail(415,"Upload a JPG, PNG, or WebP photograph.");
      const ext={"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}[file.type], key=`products/${crypto.randomUUID()}.${ext}`; await env.MEDIA.put(key,file.stream(),{httpMetadata:{contentType:file.type,cacheControl:"public, max-age=31536000, immutable"}}); return json({url:`/media/${key}`});
    }
    if(pathname==="/api/admin/settings" && method==="GET") return json(await settings(db));
    if(pathname==="/api/admin/settings" && (method==="PUT"||method==="PATCH")) { const data=bodyObject(await parseJson(request)); for(const [key,value] of Object.entries(data)) await db.prepare("INSERT INTO site_settings(key,value_json) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json").bind(key,JSON.stringify(value)).run(); return json(await settings(db)); }
    if(pathname==="/api/admin/discounts" && method==="GET") { const s=await settings(db); return json({tiers:s.tiers||[],max_discount_percent:Number(s.max_discount_percent||0),min_eligible_price_paise:Number(s.min_eligible_price_paise||0),max_discount_paise:Number(s.max_discount_paise||0),discounts_enabled:Boolean(s.discounts_enabled),free_delivery_enabled:Boolean(s.free_delivery_enabled)}); }
    if(pathname==="/api/admin/discounts" && method==="PUT") { const data=bodyObject(await parseJson(request)); for(const [key,value] of Object.entries(data)) await db.prepare("INSERT INTO site_settings(key,value_json) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json").bind(key,JSON.stringify(value)).run(); return json(data); }
    if(pathname==="/api/admin/orders" && method==="GET") { const status=searchParams.get("status"); const rows=status ? await db.prepare("SELECT * FROM orders WHERE status=? ORDER BY id DESC").bind(status).all() : await db.prepare("SELECT * FROM orders ORDER BY id DESC").all(); return json(rows.results||[]); }
    if(pathname.startsWith("/api/admin/orders/") && method==="PATCH") { const data=bodyObject(await parseJson(request)); await db.prepare("UPDATE orders SET status=? WHERE id=?").bind(data.status,decodeURIComponent(pathname.split("/").pop())).run(); return json({ok:true}); }
    if(pathname==="/api/admin/overview" && method==="GET") { const [p,o]=await Promise.all([db.prepare("SELECT COUNT(*) total, SUM(CASE WHEN active=1 THEN 1 ELSE 0 END) active, SUM(CASE WHEN active=1 AND availability_confirmed=1 AND (in_stock=0 OR stock_quantity=0) THEN 1 ELSE 0 END) out FROM products").first(),db.prepare("SELECT COUNT(*) total, SUM(CASE WHEN status='Pending' THEN 1 ELSE 0 END) pending FROM orders").first()]); const recent=await db.prepare("SELECT * FROM orders ORDER BY id DESC LIMIT 8").all(); return json({total_products:p.total||0,active_products:p.active||0,out_of_stock:p.out||0,total_orders:o.total||0,pending_orders:o.pending||0,recent_orders:recent.results||[],email_notifications_active:false}); }
    if(pathname.startsWith("/api/admin/")) fail(404,"This Admin request is not supported.");
  }
  if(pathname==="/api/settings"&&method==="GET") { const s=await settings(db); const publicKeys=["business_name","tagline","whatsapp_number","phone","email","address","business_hours","homepage_heading","hero_description","hero_image","hero_cta_text","hero_cta_url","announcement","promotional_heading","special_offers_enabled","new_arrivals_enabled","featured_products"]; const out=Object.fromEntries(publicKeys.filter((key)=>key in s).map((key)=>[key,s[key]])); out.discounts={tiers:s.tiers||[],max_discount_percent:Number(s.max_discount_percent||0),min_eligible_price_paise:Number(s.min_eligible_price_paise||0),max_discount_paise:Number(s.max_discount_paise||0),discounts_enabled:Boolean(s.discounts_enabled),free_delivery_enabled:Boolean(s.free_delivery_enabled)}; out.email_notifications_active=false; delete out.featured_products; return json(out); }
  if(pathname==="/api/products"&&method==="GET") return json(await products(db));
  if(pathname.startsWith("/api/products/")&&method==="GET") { const slug=decodeURIComponent(pathname.split("/").pop()); const row=await db.prepare("SELECT * FROM products WHERE slug=? AND active=1 AND (is_demo=0 OR demo_approved=1)").bind(slug).first(); if(!row) fail(404,"That product could not be found."); return json(productFromRow(row)); }
  if(pathname==="/api/cart/quote"&&method==="POST") return json(await quote(db,(await parseJson(request)).items));
  if(pathname==="/api/orders"&&method==="POST") {
    const body=bodyObject(await parseJson(request)); const q=await quote(db,body.items||[]); const required=["customer_name","phone","address","city","state"];
    for(const field of required) if(!String(body[field]||"").trim()) fail(400,`Please enter your ${field.replace("_"," ")}.`);
    const ref=`OBI-${Date.now().toString(36).toUpperCase()}-${randomToken(4).toUpperCase()}`;
    await db.prepare("INSERT INTO orders(order_ref,customer_name,phone,email,address,city,state,postal_code,notes,lines_json,subtotal_paise,discount_paise,discount_percent,total_paise) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(ref,String(body.customer_name).trim(),String(body.phone).trim(),body.email||null,String(body.address).trim(),String(body.city).trim(),String(body.state).trim(),body.postal_code||null,body.notes||null,JSON.stringify(q.lines),q.subtotal_paise,q.discount_paise,q.discount_percent,q.total_paise).run();
    const s=await settings(db); return json({order_ref:ref,quote:q,persisted:true,whatsapp_url:orderWhatsapp(s,body,q,ref),email_notifications_active:false},201);
  }
  if(pathname.startsWith("/api/orders/")&&method==="GET") { const ref=decodeURIComponent(pathname.split("/").pop()); const row=await db.prepare("SELECT order_ref,status FROM orders WHERE order_ref=?").bind(ref).first(); if(!row) fail(404,"Order reference not found."); return json(row); }
  if(pathname.startsWith("/media/")&&method==="GET") { const key=decodeURIComponent(pathname.slice("/media/".length)); const object=await env.MEDIA.get(key); if(!object) fail(404,"Image not found."); return new Response(object.body,{headers:{"content-type":object.httpMetadata?.contentType||"application/octet-stream","cache-control":object.httpMetadata?.cacheControl||"public, max-age=3600","x-content-type-options":"nosniff"}}); }
  fail(404,"This store request is not supported.");
}

async function saveProduct(db, data, id = null) {
  const name=String(data.name||"").trim(), category=String(data.category||"").trim(), price=Number(data.price_paise);
  if(!name||!category||!Number.isSafeInteger(price)||price<0) fail(400,"Enter a product name, category, and valid price.");
  const salePrice=data.sale_price_paise==null||data.sale_price_paise===""?null:Number(data.sale_price_paise);
  const stock=data.stock_quantity==null||data.stock_quantity===""?null:Number(data.stock_quantity);
  if(salePrice!==null&&(!Number.isSafeInteger(salePrice)||salePrice<=0||salePrice>=price)) fail(400,"The sale price must be lower than the regular price.");
  if(stock!==null&&(!Number.isSafeInteger(stock)||stock<0)) fail(400,"Stock quantity must be a non-negative whole number.");
  const slug=slugify(name), images=JSON.stringify(Array.isArray(data.images)?data.images.filter((v)=>typeof v==="string"):[]);
  const fields={slug,name,category,price_paise:price,sale_price_paise:salePrice,sale_active:Number(Boolean(data.sale_active)),sale_start_at:data.sale_start_at||null,sale_end_at:data.sale_end_at||null,sale_stack_discounts:Number(Boolean(data.sale_stack_discounts)),description:String(data.description||""),images_json:images,in_stock:Number(Boolean(data.in_stock)),availability_confirmed:Number(Boolean(data.availability_confirmed)),stock_quantity:stock,featured:Number(Boolean(data.featured)),bestseller:Number(Boolean(data.bestseller)),new_arrival:Number(Boolean(data.new_arrival)),discount_eligible:Number(data.discount_eligible!==false),active:Number(data.active!==false),is_demo:Number(Boolean(data.is_demo)),demo_approved:Number(Boolean(data.demo_approved))};
  const keys=Object.keys(fields);
  if(id) { await db.prepare(`UPDATE products SET ${keys.map((k)=>`${k}=?`).join(",")} WHERE id=?`).bind(...keys.map((k)=>fields[k]),id).run(); const row=await db.prepare("SELECT * FROM products WHERE id=?").bind(id).first(); if(!row) fail(404,"Product not found."); return productFromRow(row); }
  const result=await db.prepare(`INSERT INTO products(${keys.join(",")}) VALUES(${keys.map(()=>"?").join(",")})`).bind(...keys.map((k)=>fields[k])).run(); return productFromRow(await db.prepare("SELECT * FROM products WHERE id=?").bind(result.meta.last_row_id).first());
}

export default {
  async fetch(request, env) {
    try { if(new URL(request.url).pathname.startsWith("/api/")) return await route(request,env); return env.ASSETS ? env.ASSETS.fetch(request) : new Response("Not found",{status:404}); }
    catch(error) { return json({error:error.message||"The store service could not complete the request."},error.status||500); }
  },
};
