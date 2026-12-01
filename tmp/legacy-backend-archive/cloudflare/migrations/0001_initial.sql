PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  price_paise INTEGER NOT NULL DEFAULT 0 CHECK (price_paise >= 0),
  sale_price_paise INTEGER,
  sale_active INTEGER NOT NULL DEFAULT 0,
  sale_start_at TEXT,
  sale_end_at TEXT,
  sale_stack_discounts INTEGER NOT NULL DEFAULT 0,
  description TEXT NOT NULL DEFAULT '',
  images_json TEXT NOT NULL DEFAULT '[]',
  in_stock INTEGER NOT NULL DEFAULT 1,
  availability_confirmed INTEGER NOT NULL DEFAULT 0,
  stock_quantity INTEGER,
  featured INTEGER NOT NULL DEFAULT 0,
  bestseller INTEGER NOT NULL DEFAULT 0,
  new_arrival INTEGER NOT NULL DEFAULT 0,
  discount_eligible INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  is_demo INTEGER NOT NULL DEFAULT 0,
  demo_approved INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  CHECK (sale_price_paise IS NULL OR sale_price_paise > 0)
);
CREATE INDEX IF NOT EXISTS products_public_order ON products(active, id);
CREATE INDEX IF NOT EXISTS products_category ON products(category, active);
CREATE INDEX IF NOT EXISTS products_demo ON products(is_demo, demo_approved);

CREATE TABLE IF NOT EXISTS site_settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_ref TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Confirmed','Processing','Delivered','Cancelled')),
  customer_name TEXT NOT NULL,
  phone TEXT NOT NULL,
  email TEXT,
  address TEXT NOT NULL,
  city TEXT NOT NULL,
  state TEXT NOT NULL,
  postal_code TEXT,
  notes TEXT,
  lines_json TEXT NOT NULL,
  subtotal_paise INTEGER NOT NULL,
  discount_paise INTEGER NOT NULL,
  discount_percent INTEGER NOT NULL,
  total_paise INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_created ON orders(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS orders_status ON orders(status, created_at DESC);

CREATE TABLE IF NOT EXISTS inquiries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  name TEXT NOT NULL,
  phone TEXT NOT NULL,
  email TEXT,
  subject TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'New' CHECK (status IN ('New','Pending','Replied','Archived')),
  status_before_archive TEXT,
  replied_at TEXT,
  archived_at TEXT,
  message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS inquiries_inbox ON inquiries(status, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS admin_account (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  password_salt TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  password_iterations INTEGER NOT NULL,
  recovery_hash TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS admin_sessions (
  token_hash TEXT PRIMARY KEY,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_sessions_expiry ON admin_sessions(expires_at);

CREATE TABLE IF NOT EXISTS auth_rate_limits (
  bucket TEXT PRIMARY KEY,
  window_started_at INTEGER NOT NULL,
  attempts INTEGER NOT NULL
);

INSERT OR IGNORE INTO site_settings(key, value_json) VALUES
 ('business_name','"ON BY INCENSE DESIGN"'),
 ('tagline','"Imported & Indian Furniture | Interior Design Studio"'),
 ('whatsapp_number','"919217299927"'),
 ('email','""'),
 ('address','"7/27, Block 7, Kirti Nagar Industrial Area, New Delhi 110015, India"'),
 ('business_hours','"9:00 AM – 9:00 PM, open all days"'),
 ('announcement','"Furniture for your home and workspace · Visit our Kirti Nagar showroom"'),
 ('tiers','[{"min_items":1,"percent":0},{"min_items":2,"percent":3},{"min_items":3,"percent":5},{"min_items":4,"percent":8},{"min_items":5,"percent":10},{"min_items":6,"percent":15}]'),
 ('max_discount_percent','15'),
 ('max_discount_paise','0'),
 ('min_eligible_price_paise','0'),
 ('discounts_enabled','true'),
 ('free_delivery_enabled','false'),
 ('special_offers_enabled','true'),
 ('new_arrivals_enabled','true');
