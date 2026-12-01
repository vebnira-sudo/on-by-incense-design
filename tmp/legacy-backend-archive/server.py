"""Small same-origin Flask backend with locked, atomic JSON persistence."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote

from asgiref.wsgi import WsgiToAsgi
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import Flask, abort, jsonify, request, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("OBI_DATA_DIR", ROOT / "store_data")).resolve()
UPLOAD_DIR = Path(os.environ.get("OBI_UPLOAD_DIR", DATA_DIR / "uploads")).resolve()
JSON_FILES = {"products", "settings", "discounts", "orders", "enquiries", "admin", "sessions", "auth_attempts"}
MAX_UPLOAD_BYTES = max(1024 * 1024, int(os.environ.get("OBI_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024))))
SESSION_SECONDS = 12 * 60 * 60
DEFAULT_TIERS = [
    {"min_items": 1, "percent": 0}, {"min_items": 2, "percent": 3},
    {"min_items": 3, "percent": 5}, {"min_items": 4, "percent": 8},
    {"min_items": 5, "percent": 10}, {"min_items": 6, "percent": 15},
]
DEFAULT_SETTINGS = {
    "business_name": "ON BY INCENSE DESIGN",
    "tagline": "Imported & Indian Furniture | Interior Design Studio",
    "whatsapp_number": "919801520589", "phone": "+91 98015 20589", "email": "",
    "address": "7/27, Block 7, Kirti Nagar Industrial Area, New Delhi 110015, India",
    "business_hours": "9:00 AM – 9:00 PM, open all days",
    "homepage_heading": "Furniture That Defines Your Space",
    "hero_description": "Explore imported and Indian furniture for your home, office, or interior design project.",
    "hero_image": "/assets/images/WhatsApp Image 2026-11-11 at 10.19.58 AM.jpeg",
    "hero_cta_text": "Shop Furniture", "hero_cta_url": "/shop.html",
    "announcement": "Furniture for your home and workspace · Visit our Kirti Nagar showroom",
    "promotional_heading": "Buy More. Save More.", "special_offers_enabled": True,
    "new_arrivals_enabled": True, "featured_products": [],
}
DEFAULT_DISCOUNTS = {"tiers": DEFAULT_TIERS, "max_discount_percent": 15,
    "min_eligible_price_paise": 0, "max_discount_paise": 0,
    "discounts_enabled": True, "free_delivery_enabled": False}
SEED_ROWS = [
    ("luxe-chair", "Luxe Chair", "Chairs", 2499900, "10.19.58 AM.jpeg", True),
    ("coral-executive-chair", "Coral Executive Chair", "Chairs", 2999900, "10.20.01 AM (2).jpeg", True),
    ("boss-table", "Boss Table", "Tables", 4599900, "10.19.57 AM.jpeg", True),
    ("modern-3-seater-sofa", "Modern 3-Seater Sofa", "Sofas", 8999900, "10.19.57 AM (1).jpeg", True),
    ("workstation-table", "Workstation Table", "Office", 3499900, "10.19.58 AM (1).jpeg", False),
    ("waiting-chair", "Waiting Chair", "Chairs", 1499900, "10.19.58 AM (2).jpeg", False),
    ("center-table", "Center Table", "Tables", 1999900, "10.20.00 AM (2).jpeg", False),
    ("bar-stool", "Bar Stool", "Chairs", 999900, "10.20.00 AM (1).jpeg", False),
    ("l-shaped-sofa", "L-Shaped Sofa", "Sofas", 12599900, "10.20.00 AM.jpeg", False),
    ("office-workstation-4-seater", "Office Workstation 4-Seater", "Office", 6899900, "10.19.59 AM.jpeg", False),
    ("wooden-dining-table", "Wooden Dining Table", "Tables", 5499900, "10.19.59 AM (1).jpeg", False),
    ("premium-recliner-sofa", "Premium Recliner Sofa", "Sofas", 7499900, "10.19.59 AM (2).jpeg", False),
]
SEED_PRODUCTS = [{"id": i, "slug": slug, "name": name, "category": category,
    "price_paise": price, "sale_price_paise": None, "sale_active": False,
    "sale_start_at": None, "sale_end_at": None, "sale_stack_discounts": False,
    "description": "Product details are available from our showroom.",
    "images": [f"/assets/images/WhatsApp Image 2026-11-11 at {photo}"],
    "in_stock": True, "availability_confirmed": True, "stock_quantity": None,
    "featured": featured, "bestseller": False, "new_arrival": False,
    "discount_eligible": True, "active": True, "is_demo": False, "demo_approved": True,
    "created_at": datetime.now(timezone.utc).isoformat()}
    for i, (slug, name, category, price, photo, featured) in enumerate(SEED_ROWS, 1)]

flask_app = Flask(__name__, static_folder=None)
flask_app.config.update(
    SESSION_COOKIE_NAME="onby_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.environ.get("OBI_COOKIE_SECURE", "false").lower() == "true",
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=SESSION_SECONDS,
    MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES + 1024 * 1024,
)
PASSWORDS = PasswordHasher()
_thread_lock = threading.RLock()
_storage_initialized = False
if os.environ.get("OBI_TRUST_PROXY", "false").lower() == "true":
    # Enable only behind one trusted reverse proxy which overwrites forwarded headers.
    flask_app.wsgi_app = ProxyFix(flask_app.wsgi_app, x_for=1, x_proto=1, x_host=1)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def _path(name: str) -> Path:
    if name not in JSON_FILES:
        raise ValueError("Unknown data file")
    return DATA_DIR / f"{name}.json"


@contextmanager
def data_lock():
    """Cross-process exclusive lock (Windows and POSIX)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = DATA_DIR / ".store.lock"
    with _thread_lock, open(lock_path, "a+b") as lock_file:
        if os.name == "nt":
            import msvcrt
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"0"); lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0); msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _defaults(name: str):
    return {"products": SEED_PRODUCTS, "settings": DEFAULT_SETTINGS, "discounts": DEFAULT_DISCOUNTS,
        "orders": [], "enquiries": [], "admin": {}, "sessions": {}, "auth_attempts": {}}[name]


def _read_unlocked(name: str):
    path = _path(name)
    if not path.exists():
        value = _defaults(name)
        _write_unlocked(name, value, backup=False)
        return value
    try:
        with path.open("r", encoding="utf-8") as source:
            return json.load(source)
    except (OSError, json.JSONDecodeError) as exc:
        backup = path.with_suffix(path.suffix + ".bak")
        if backup.exists():
            try:
                recovered = json.loads(backup.read_text(encoding="utf-8"))
                shutil.copy2(path, path.with_name(path.name + f".corrupt-{int(time.time())}"))
                _write_unlocked(name, recovered, backup=False)
                return recovered
            except (OSError, json.JSONDecodeError):
                pass
        raise ApiError(500, f"Store data file {path.name} is damaged; restore its backup before continuing.") from exc


def _write_unlocked(name: str, value, backup=True):
    path = _path(name)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
        backup_dir = DATA_DIR / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        daily_backup = backup_dir / f"{name}-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.json"
        if not daily_backup.exists(): shutil.copy2(path, daily_backup)
        old_backups = sorted(backup_dir.glob(f"{name}-????-??-??.json"), key=lambda item: item.name)
        for old in old_backups[:-30]:
            try: old.unlink()
            except OSError: pass
    fd, temp_name = tempfile.mkstemp(prefix=f".{name}-", suffix=".tmp", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as target:
            json.dump(value, target, ensure_ascii=False, indent=2)
            target.write("\n"); target.flush(); os.fsync(target.fileno())
        os.replace(temp_name, path)
        if os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        if os.path.exists(temp_name): os.unlink(temp_name)


def read_json(name: str):
    with data_lock():
        return _read_unlocked(name)


def update_json(name: str, transform):
    with data_lock():
        value = _read_unlocked(name)
        result = transform(value)
        _write_unlocked(name, value)
        return result


def ensure_storage():
    global _storage_initialized
    if _storage_initialized:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with data_lock():
        for name in JSON_FILES:
            _read_unlocked(name)
        secret_file = DATA_DIR / ".session-secret"
        if not secret_file.exists():
            secret_file.write_text(secrets.token_urlsafe(64), encoding="ascii")
            try: os.chmod(secret_file, 0o600)
            except OSError: pass
        if not flask_app.secret_key:
            flask_app.secret_key = os.environ.get("OBI_SESSION_SECRET") or secret_file.read_text(encoding="ascii").strip()
        _storage_initialized = True


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def body_json():
    if not request.is_json:
        raise ApiError(400, "Send valid JSON.")
    body = request.get_json(silent=True)
    if not isinstance(body, dict): raise ApiError(400, "Send valid JSON data.")
    return body


def verify_origin():
    origin = request.headers.get("Origin")
    if not origin or origin.rstrip("/") != request.host_url.rstrip("/"):
        raise ApiError(403, "This request could not be verified. Refresh the page and try again.")


def require_admin():
    sid = session.get("sid")
    if not sid: raise ApiError(401, "Please sign in to continue.")
    admin = read_json("admin")
    if not admin.get("password_hash"): raise ApiError(401, "Admin setup is not complete.")
    sessions = read_json("sessions")
    key = hashlib.sha256(sid.encode()).hexdigest()
    saved = sessions.get(key)
    if not saved or saved.get("expires_at", 0) <= time.time() or saved.get("version") != admin.get("credential_version", 1):
        session.clear()
        raise ApiError(401, "Your session expired. Please sign in again.")
    return admin


def session_create(admin):
    sid = secrets.token_urlsafe(32)
    digest = hashlib.sha256(sid.encode()).hexdigest()
    def add(items):
        now = time.time()
        items.update({key: value for key, value in items.items() if value.get("expires_at", 0) > now})
        items[digest] = {"expires_at": now + SESSION_SECONDS, "version": admin.get("credential_version", 1)}
    update_json("sessions", add)
    session.clear(); session.permanent = True; session["sid"] = sid


def clear_sessions():
    update_json("sessions", lambda items: items.clear())


def password_valid(value):
    return isinstance(value, str) and len(value) >= 12 and re.search(r"[a-z]", value) and re.search(r"[A-Z]", value) and re.search(r"\d", value) and re.search(r"[^A-Za-z\d]", value)


def allowed_image_url(value):
    return isinstance(value, str) and (value.startswith("/assets/") or value.startswith("/uploads/") or value.startswith("https://"))


def validate_password(value):
    if not password_valid(value):
        raise ApiError(400, "Use 12+ characters with upper and lower case, a number, and a symbol.")


def rate_limit(action):
    ip = request.remote_addr or "unknown"
    bucket = hashlib.sha256(f"{action}:{ip}".encode()).hexdigest()
    now = time.time()
    def update(attempts):
        item = attempts.get(bucket, {"start": now, "count": 0})
        if now - item["start"] > 900: item = {"start": now, "count": 0}
        item["count"] += 1; attempts[bucket] = item
        for key in list(attempts):
            if now - attempts[key].get("start", 0) > 3600: attempts.pop(key, None)
        return item["count"]
    count = update_json("auth_attempts", update)
    if count > 10: raise ApiError(429, "Too many attempts. Wait 15 minutes before trying again.")


def product_slug(value):
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    ascii_text = normalized.encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if not slug: raise ApiError(400, "Enter a product name.")
    return slug[:100]


def is_sale(product, timestamp=None):
    timestamp = timestamp or datetime.now(timezone.utc)
    if not product.get("sale_active") or not product.get("sale_price_paise"): return False
    sale, price = int(product["sale_price_paise"]), int(product.get("price_paise", 0))
    if sale <= 0 or sale >= price: return False
    for field, compare in (("sale_start_at", lambda d: timestamp < d), ("sale_end_at", lambda d: timestamp >= d)):
        raw = product.get(field)
        if raw:
            try:
                date = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if date.tzinfo is None: date = date.replace(tzinfo=timezone.utc)
                if compare(date): return False
            except ValueError: return False
    return True


def quote_cart(items):
    if not isinstance(items, list) or not items or len(items) > 100: raise ApiError(400, "Your cart is empty or too large.")
    catalog = read_json("products"); config = {**DEFAULT_DISCOUNTS, **read_json("discounts")}
    by_id = {int(product["id"]): product for product in catalog if str(product.get("id", "")).isdigit()}
    subtotal = eligible_subtotal = eligible_units = 0; lines = []
    for item in items:
        try: product_id, quantity = int(item.get("product_id")), int(item.get("quantity"))
        except (ValueError, TypeError, AttributeError): raise ApiError(400, "A product or quantity in your cart is invalid.")
        if quantity < 1 or quantity > 99: raise ApiError(400, "Choose a quantity between 1 and 99.")
        product = by_id.get(product_id)
        if not product or not product.get("active", True) or (product.get("is_demo") and not product.get("demo_approved")):
            raise ApiError(400, "A product in your cart is no longer available.")
        if not product.get("availability_confirmed") or not product.get("in_stock") or (product.get("stock_quantity") is not None and int(product["stock_quantity"]) <= 0):
            raise ApiError(400, f"{product['name']} is currently unavailable for sale.")
        if product.get("stock_quantity") is not None and quantity > int(product["stock_quantity"]):
            raise ApiError(400, f"Only {product['stock_quantity']} of {product['name']} are available.")
        on_sale = is_sale(product); price = int(product.get("sale_price_paise") if on_sale else product.get("price_paise", 0)); line_total = price * quantity
        eligible = bool(product.get("discount_eligible", True)) and (not on_sale or product.get("sale_stack_discounts")) and price >= int(config.get("min_eligible_price_paise", 0))
        subtotal += line_total
        if eligible: eligible_units += quantity; eligible_subtotal += line_total
        lines.append({"product_id": product_id, "name": product["name"], "slug": product["slug"], "quantity": quantity,
            "price_paise": price, "line_total_paise": line_total, "image": (product.get("images") or [""])[0],
            "on_sale": on_sale, "sale_saving_paise": (int(product["price_paise"])-price)*quantity if on_sale else 0,
            "discount_eligible": eligible})
    percent = Decimal("0")
    if config.get("discounts_enabled", True):
        for tier in config.get("tiers", []):
            if eligible_units >= int(tier.get("min_items", 0)): percent = max(percent, Decimal(str(tier.get("percent", 0))))
    percent = min(percent, Decimal(str(config.get("max_discount_percent", 15))), Decimal("100"))
    discount = int((Decimal(eligible_subtotal) * percent / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    cap = int(config.get("max_discount_paise", 0))
    if cap > 0: discount = min(discount, cap)
    discount = min(discount, eligible_subtotal, subtotal)
    next_tier = next((tier for tier in config.get("tiers", []) if int(tier.get("min_items", 0)) > eligible_units), None)
    return {"lines": lines, "subtotal_paise": subtotal, "eligible_subtotal_paise": eligible_subtotal,
        "eligible_units": eligible_units, "discount_percent": float(percent), "discount_paise": discount,
        "total_paise": subtotal-discount, "free_delivery": bool(config.get("free_delivery_enabled")),
        "discounts_enabled": bool(config.get("discounts_enabled")),
        "delivery_note": "Delivery charges and availability will be confirmed by the showroom.",
        "tiers": config.get("tiers", []), "next_tier": next_tier}


def whatsapp_link(customer, quote_data, ref):
    settings = read_json("settings")
    money = lambda paise: f"{paise/100:,.2f}"
    lines = [f"{line['name']} × {line['quantity']} × ₹{money(line['price_paise'])}" for line in quote_data["lines"]]
    text = "\n".join([f"Hello {settings.get('business_name', 'ON BY INCENSE DESIGN')},", "",
        "I would like to place this furniture order.", f"Message reference: {ref}",
        f"Customer name: {customer['customer_name']}", f"Phone: {customer['phone']}",
        f"Address: {customer['address']}, {customer['city']}, {customer['state']}", "",
        "Products:", *lines, "", f"Subtotal: ₹{money(quote_data['subtotal_paise'])}",
        f"Bundle saving: ₹{money(quote_data['discount_paise'])}", f"Estimated total: ₹{money(quote_data['total_paise'])}",
        "Delivery charges and final availability to be confirmed by the showroom."])
    number = re.sub(r"\D", "", str(settings.get("whatsapp_number") or ""))
    return f"https://wa.me/{number}?text=" + quote(text)


def public_product(product):
    return product


@flask_app.errorhandler(ApiError)
def handle_api_error(error):
    return jsonify(error=error.message), error.status


@flask_app.errorhandler(413)
def too_large(_error):
    return jsonify(error="That photo exceeds the configured upload limit."), 413


@flask_app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Cache-Control", "no-store" if request.path.startswith("/api/") else "public, max-age=300")
    return response


@flask_app.before_request
def initialize_storage():
    ensure_storage()


@flask_app.get("/api/health")
def health():
    ensure_storage()
    return jsonify(ok=True, backend="python-json")


@flask_app.get("/api/settings")
def public_settings():
    settings = read_json("settings"); discounts = read_json("discounts")
    public = {key: settings.get(key) for key in ("business_name", "tagline", "whatsapp_number", "phone", "email", "address", "business_hours", "homepage_heading", "hero_description", "hero_image", "hero_cta_text", "hero_cta_url", "announcement", "promotional_heading", "special_offers_enabled", "new_arrivals_enabled")}
    public["discounts"] = discounts; public["email_notifications_active"] = False
    return jsonify(public)


@flask_app.get("/api/products")
def public_products():
    return jsonify([public_product(p) for p in read_json("products") if p.get("active", True) and (not p.get("is_demo") or p.get("demo_approved"))])


@flask_app.get("/api/products/<slug>")
def product_detail(slug):
    product = next((p for p in read_json("products") if p.get("slug") == slug and p.get("active", True) and (not p.get("is_demo") or p.get("demo_approved"))), None)
    if not product: raise ApiError(404, "That product could not be found.")
    return jsonify(product)


@flask_app.post("/api/cart/quote")
def cart_quote():
    return jsonify(quote_cart(body_json().get("items")))


@flask_app.post("/api/orders")
def create_order():
    rate_limit("order")
    body = body_json(); q = quote_cart(body.get("items"))
    required = ("customer_name", "phone", "address", "city", "state")
    customer = {key: str(body.get(key, "")).strip() for key in required}
    for key, value in customer.items():
        if not value: raise ApiError(400, f"Please enter your {key.replace('_', ' ')}.")
    if len(customer["customer_name"]) > 120 or len(customer["phone"]) > 30 or len(customer["address"]) > 1000:
        raise ApiError(400, "Some order details are too long.")
    if not 8 <= len(re.sub(r"\D", "", customer["phone"])) <= 15: raise ApiError(400, "Enter a valid phone number.")
    ref = "OBI-" + time.strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(3).upper()
    order = {"order_ref": ref, "created_at": now_iso(), "status": "Pending", **customer,
        "email": str(body.get("email") or "").strip(), "postal_code": str(body.get("postal_code") or "").strip(),
        "notes": str(body.get("notes") or "").strip(), "lines": q["lines"],
        "subtotal_paise": q["subtotal_paise"], "discount_paise": q["discount_paise"],
        "discount_percent": q["discount_percent"], "total_paise": q["total_paise"]}
    update_json("orders", lambda rows: rows.append(order))
    return jsonify(order_ref=ref, quote=q, persisted=True, whatsapp_url=whatsapp_link(body, q, ref), email_notifications_active=False), 201


@flask_app.get("/api/orders/<order_ref>")
def public_order_status(order_ref):
    order = next((row for row in read_json("orders") if row.get("order_ref") == order_ref), None)
    if not order: raise ApiError(404, "Order reference not found.")
    return jsonify(order_ref=order_ref, status=order.get("status", "Pending"))


@flask_app.post("/api/enquiries")
def create_enquiry():
    rate_limit("enquiry")
    body = body_json()
    if body.get("website"):
        return jsonify(message="Your message was saved. The showroom will get back to you."), 201
    item = {key: str(body.get(key) or "").strip() for key in ("name", "phone", "email", "subject", "message")}
    if not item["name"] or not item["phone"] or not item["message"]: raise ApiError(400, "Enter your name, phone number, and message.")
    if len(item["name"]) > 120 or len(item["phone"]) > 30 or len(item["email"]) > 254 or len(item["subject"]) > 160 or len(item["message"]) > 10000:
        raise ApiError(400, "Some enquiry details are too long.")
    if not 8 <= len(re.sub(r"\D", "", item["phone"])) <= 15: raise ApiError(400, "Enter a valid phone number.")
    if item["email"] and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", item["email"]): raise ApiError(400, "Enter a valid email address or leave it blank.")
    item.update(id=uuid.uuid4().hex, created_at=now_iso(), status="New", archived_at=None)
    update_json("enquiries", lambda rows: rows.append(item))
    return jsonify(message="Your message was saved. The showroom will get back to you.", id=item["id"]), 201


def check_bootstrap_secret(supplied):
    expected = os.environ.get("OBI_BOOTSTRAP_SECRET", "")
    if not expected or not supplied or not hmac.compare_digest(supplied, expected): raise ApiError(403, "The one-time setup key is incorrect.")


@flask_app.post("/api/admin/setup")
def admin_setup():
    verify_origin(); rate_limit("setup")
    check_bootstrap_secret(request.headers.get("X-Bootstrap-Secret", ""))
    body = body_json(); password = body.get("password", ""); validate_password(password)
    with data_lock():
        admin = _read_unlocked("admin")
        if admin.get("password_hash"): raise ApiError(409, "Admin setup has already been completed.")
        recovery = secrets.token_urlsafe(32)
        _write_unlocked("admin", {"password_hash": PASSWORDS.hash(password), "recovery_hash": PASSWORDS.hash(recovery), "credential_version": 1, "updated_at": now_iso()})
    return jsonify(message="Admin is ready. Save this recovery code now; it will not be shown again.", recovery_code=recovery), 201


@flask_app.post("/api/admin/login")
def admin_login():
    verify_origin(); rate_limit("login")
    password = body_json().get("password", "")
    admin = read_json("admin")
    if not admin.get("password_hash"): raise ApiError(503, "Admin setup is not complete. Open /admin-setup.html after the server is configured.")
    try: valid = PASSWORDS.verify(admin["password_hash"], str(password))
    except (VerifyMismatchError, InvalidHashError, TypeError): valid = False
    if not valid: raise ApiError(401, "That password is not correct.")
    session_create(admin)
    return jsonify(username="Administrator")


@flask_app.get("/api/admin/me")
def admin_me():
    require_admin()
    return jsonify(username="Administrator")


@flask_app.post("/api/admin/logout")
def admin_logout():
    verify_origin(); require_admin()
    sid = session.get("sid"); digest = hashlib.sha256(sid.encode()).hexdigest()
    update_json("sessions", lambda items: items.pop(digest, None))
    session.clear()
    return jsonify(message="Signed out.")


@flask_app.post("/api/admin/password")
def change_password():
    verify_origin(); require_admin(); body = body_json()
    with data_lock():
        admin = _read_unlocked("admin")
        try: valid = PASSWORDS.verify(admin["password_hash"], str(body.get("current_password", "")))
        except (VerifyMismatchError, InvalidHashError, TypeError): valid = False
        if not valid: raise ApiError(401, "Current password is incorrect.")
        validate_password(body.get("new_password"))
        admin["password_hash"] = PASSWORDS.hash(body["new_password"])
        admin["credential_version"] = int(admin.get("credential_version", 1)) + 1
        admin["updated_at"] = now_iso(); _write_unlocked("admin", admin)
        _write_unlocked("sessions", {}, backup=True)
        sid = secrets.token_urlsafe(32); key = hashlib.sha256(sid.encode()).hexdigest()
        _write_unlocked("sessions", {key: {"expires_at": time.time()+SESSION_SECONDS, "version": admin["credential_version"]}})
        session.clear(); session.permanent = True; session["sid"] = sid
    return jsonify(message="Password updated.")


@flask_app.post("/api/admin/password-recovery")
def recover_password():
    verify_origin(); rate_limit("recovery"); body = body_json()
    with data_lock():
        admin = _read_unlocked("admin")
        try: valid = bool(admin.get("recovery_hash")) and PASSWORDS.verify(admin["recovery_hash"], str(body.get("recovery_code", "")))
        except (VerifyMismatchError, InvalidHashError, TypeError): valid = False
        if not valid: raise ApiError(401, "The recovery code is incorrect.")
        validate_password(body.get("new_password"))
        recovery = secrets.token_urlsafe(32)
        admin.update(password_hash=PASSWORDS.hash(body["new_password"]), recovery_hash=PASSWORDS.hash(recovery),
            credential_version=int(admin.get("credential_version", 1))+1, updated_at=now_iso())
        _write_unlocked("admin", admin); _write_unlocked("sessions", {}, backup=True)
    session.clear()
    return jsonify(message="Password updated. Save the new recovery code now; the previous code will no longer work.", recovery_code=recovery)


def save_product(data, product_id=None):
    if not isinstance(data.get("name"), str) or not data["name"].strip(): raise ApiError(400, "Enter a product name.")
    if not isinstance(data.get("category"), str) or not data["category"].strip(): raise ApiError(400, "Choose a product category.")
    try: price = int(data.get("price_paise"))
    except (TypeError, ValueError): raise ApiError(400, "Enter a valid product price.")
    if price < 0: raise ApiError(400, "Product price must not be negative.")
    sale = data.get("sale_price_paise")
    if sale not in (None, "", 0, "0"):
        try: sale = int(sale)
        except (TypeError, ValueError): raise ApiError(400, "Enter a valid sale price.")
        if sale <= 0 or sale >= price: raise ApiError(400, "Sale price must be lower than the regular price.")
    else: sale = None
    stock = data.get("stock_quantity")
    if stock in (None, ""): stock = None
    else:
        try: stock = int(stock)
        except (TypeError, ValueError): raise ApiError(400, "Stock must be a whole number.")
        if stock < 0: raise ApiError(400, "Stock cannot be negative.")
    images = data.get("images", [])
    if not isinstance(images, list) or any(not allowed_image_url(image) or len(image) > 2048 for image in images): raise ApiError(400, "Product photos are invalid.")
    product = {"id": product_id or int(time.time_ns() % 2_000_000_000), "slug": product_slug(data["name"]),
        "name": data["name"].strip()[:160], "category": data["category"].strip()[:80], "price_paise": price,
        "sale_price_paise": sale, "sale_active": bool(data.get("sale_active")), "sale_start_at": data.get("sale_start_at") or None,
        "sale_end_at": data.get("sale_end_at") or None, "sale_stack_discounts": bool(data.get("sale_stack_discounts")),
        "description": str(data.get("description") or "")[:10000], "images": images,
        "in_stock": bool(data.get("in_stock")), "availability_confirmed": bool(data.get("availability_confirmed")),
        "stock_quantity": stock, "featured": bool(data.get("featured")), "bestseller": bool(data.get("bestseller")),
        "new_arrival": bool(data.get("new_arrival")), "discount_eligible": data.get("discount_eligible", True) is not False,
        "active": data.get("active", True) is not False, "is_demo": bool(data.get("is_demo")),
        "demo_approved": bool(data.get("demo_approved", True)), "created_at": data.get("created_at") or now_iso()}
    def store(rows):
        for row in rows:
            if row["slug"] == product["slug"] and row["id"] != product["id"]: raise ApiError(409, "A product with that name already exists.")
        if product_id:
            for index, row in enumerate(rows):
                if str(row["id"]) == str(product_id): rows[index] = {**row, **product}; return rows[index]
            raise ApiError(404, "Product not found.")
        product["id"] = max((int(row.get("id", 0)) for row in rows if str(row.get("id", "")).isdigit()), default=0) + 1
        rows.append(product); return product
    return update_json("products", store)


@flask_app.get("/api/admin/products")
def admin_products():
    require_admin(); return jsonify(read_json("products"))


@flask_app.post("/api/admin/products")
def create_product():
    verify_origin(); require_admin(); return jsonify(save_product(body_json())), 201


@flask_app.put("/api/admin/products/<int:product_id>")
def update_product(product_id):
    verify_origin(); require_admin(); body = body_json()
    current = next((row for row in read_json("products") if str(row.get("id")) == str(product_id)), None)
    if not current: raise ApiError(404, "Product not found.")
    return jsonify(save_product({**current, **body}, product_id))


@flask_app.delete("/api/admin/products/<int:product_id>")
def archive_product(product_id):
    verify_origin(); require_admin()
    def archive(rows):
        row = next((p for p in rows if int(p.get("id", -1)) == product_id), None)
        if not row: raise ApiError(404, "Product not found.")
        row["active"] = False
    update_json("products", archive)
    return jsonify(message="Product hidden from the shop.")


@flask_app.delete("/api/admin/demo-products/unapproved")
def delete_unapproved_demos():
    verify_origin(); require_admin(); count = 0
    def remove(rows):
        nonlocal count
        kept = [p for p in rows if not (p.get("is_demo") and not p.get("demo_approved"))]
        count = len(rows)-len(kept); rows[:] = kept
    update_json("products", remove); return jsonify(deleted_count=count)


@flask_app.post("/api/admin/demo-products/hide")
def hide_demo_products():
    verify_origin(); require_admin(); count = 0
    def hide(rows):
        nonlocal count
        for product in rows:
            if product.get("is_demo") and product.get("active", True): product["active"] = False; count += 1
    update_json("products", hide); return jsonify(hidden_count=count)


def image_signature(data):
    return data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n") or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")


@flask_app.post("/api/admin/uploads")
def upload_image():
    verify_origin(); require_admin(); file = request.files.get("file")
    if not file: raise ApiError(400, "Choose a photo to upload.")
    allowed = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
    extension = allowed.get(file.mimetype)
    if not extension: raise ApiError(415, "Upload a JPG, PNG, or WebP photo.")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True); filename = f"{uuid.uuid4().hex}.{extension}"
    temp = UPLOAD_DIR / f".{filename}.tmp"; total = 0; start = b""
    try:
        with temp.open("wb") as target:
            while True:
                block = file.stream.read(1024 * 1024)
                if not block: break
                total += len(block)
                if total > MAX_UPLOAD_BYTES: raise ApiError(413, "That photo is larger than the configured upload limit.")
                if len(start) < 16: start += block[:16-len(start)]
                target.write(block)
            target.flush(); os.fsync(target.fileno())
        if not image_signature(start): raise ApiError(415, "The uploaded file is not a valid JPG, PNG, or WebP photo.")
        os.replace(temp, UPLOAD_DIR / filename)
    finally:
        if temp.exists(): temp.unlink()
    return jsonify(url=f"/uploads/{filename}"), 201


@flask_app.get("/uploads/<path:filename>")
def uploaded_file(filename):
    if Path(filename).name != filename: abort(404)
    return send_from_directory(UPLOAD_DIR, filename, max_age=31536000)


@flask_app.get("/api/admin/settings")
def admin_settings():
    require_admin(); return jsonify(read_json("settings"))


@flask_app.put("/api/admin/settings")
def update_settings():
    verify_origin(); require_admin(); body = body_json()
    allowed = set(DEFAULT_SETTINGS)
    if any(key not in allowed for key in body): raise ApiError(400, "One or more store settings are not supported.")
    def update(current):
        for key, value in body.items():
            if isinstance(value, str) and len(value) > 5000: raise ApiError(400, "A store setting is too long.")
            if key == "hero_image" and value and not allowed_image_url(value): raise ApiError(400, "Choose a valid homepage photo path.")
            current[key] = value
    update_json("settings", update); return jsonify(read_json("settings"))


@flask_app.get("/api/admin/discounts")
def admin_discounts():
    require_admin(); return jsonify(read_json("discounts"))


@flask_app.put("/api/admin/discounts")
def update_discounts():
    verify_origin(); require_admin(); body = body_json()
    tiers = body.get("tiers", [])
    if not isinstance(tiers, list) or len(tiers) > 100: raise ApiError(400, "Check the discount steps.")
    try: maximum = Decimal(str(body.get("max_discount_percent", 15)))
    except Exception: raise ApiError(400, "Enter a valid maximum discount.")
    if maximum < 0 or maximum > 80: raise ApiError(400, "Maximum discount must be between 0 and 80 percent.")
    last_count = 0; last_percent = Decimal("0")
    for tier in sorted(tiers, key=lambda row: int(row.get("min_items", 0))):
        try: count, percent = int(tier.get("min_items", 0)), Decimal(str(tier.get("percent", 0)))
        except Exception: raise ApiError(400, "Check the item count and discount percentage for each step.")
        if count <= last_count or percent < last_percent or percent < 0 or percent > maximum: raise ApiError(400, "Discount steps must increase by item count and stay within the maximum.")
        last_count, last_percent = count, percent
    clean_tiers = [{"min_items": int(tier["min_items"]), "percent": float(tier["percent"])} for tier in tiers]
    clean = {"tiers": sorted(clean_tiers, key=lambda row: row["min_items"]), "max_discount_percent": float(maximum),
        "min_eligible_price_paise": max(0, int(body.get("min_eligible_price_paise", 0))),
        "max_discount_paise": max(0, int(body.get("max_discount_paise", 0))),
        "discounts_enabled": bool(body.get("discounts_enabled")), "free_delivery_enabled": bool(body.get("free_delivery_enabled"))}
    with data_lock(): _write_unlocked("discounts", clean)
    return jsonify(clean)


@flask_app.get("/api/admin/orders")
def admin_orders():
    require_admin(); status = request.args.get("status")
    rows = sorted(read_json("orders"), key=lambda row: row.get("created_at", ""), reverse=True)
    if status: rows = [row for row in rows if row.get("status") == status]
    return jsonify(rows[:1000])


@flask_app.patch("/api/admin/orders/<order_ref>")
def update_order(order_ref):
    verify_origin(); require_admin(); status = body_json().get("status")
    if status not in {"Pending", "Confirmed", "Processing", "Delivered", "Cancelled"}: raise ApiError(400, "Choose a valid order status.")
    def update(rows):
        order = next((row for row in rows if row.get("order_ref") == order_ref), None)
        if not order: raise ApiError(404, "Order not found.")
        order["status"] = status
    update_json("orders", update); return jsonify(message="Order status saved.")


@flask_app.get("/api/admin/overview")
def admin_overview():
    require_admin(); products = read_json("products"); orders = sorted(read_json("orders"), key=lambda row: row.get("created_at", ""), reverse=True)
    active = [p for p in products if p.get("active", True)]
    out = sum(1 for p in active if p.get("availability_confirmed") and (not p.get("in_stock") or p.get("stock_quantity") == 0))
    return jsonify(total_products=len(products), active_products=len(active), out_of_stock=out,
        total_orders=len(orders), pending_orders=sum(1 for row in orders if row.get("status") == "Pending"), recent_orders=orders[:8], email_notifications_active=False)


@flask_app.get("/api/admin/enquiries")
def admin_enquiries():
    require_admin(); archived = request.args.get("archived") == "true"
    try: page = max(1, int(request.args.get("page", 1))); per_page = min(50, max(1, int(request.args.get("limit", 20))))
    except ValueError: raise ApiError(400, "Invalid page number.")
    query = request.args.get("search", "").strip().lower()
    rows = read_json("enquiries")
    rows = [row for row in rows if bool(row.get("archived_at")) == archived]
    if query: rows = [row for row in rows if query in " ".join(str(row.get(key, "")) for key in ("name", "email", "phone", "subject", "message")).lower()]
    rows.sort(key=lambda row: row.get("created_at", ""), reverse=True)
    start = (page-1)*per_page
    return jsonify(items=rows[start:start+per_page], page=page, per_page=per_page, total=len(rows), pages=max(1, (len(rows)+per_page-1)//per_page))


@flask_app.patch("/api/admin/enquiries/<enquiry_id>")
def update_enquiry(enquiry_id):
    verify_origin(); require_admin(); body = body_json(); action = body.get("action")
    if action not in {"archive", "restore", "replied", "pending"}: raise ApiError(400, "Choose a valid enquiry action.")
    def update(rows):
        row = next((item for item in rows if item.get("id") == enquiry_id), None)
        if not row: raise ApiError(404, "Enquiry not found.")
        if action == "archive": row["archived_at"] = now_iso()
        elif action == "restore": row["archived_at"] = None
        elif action == "replied": row["status"] = "Replied"; row["replied_at"] = now_iso()
        elif action == "pending": row["status"] = "Pending"
    update_json("enquiries", update); return jsonify(message="Enquiry updated.")


@flask_app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")


@flask_app.get("/<path:asset_path>")
def static_asset(asset_path):
    first = asset_path.split("/", 1)[0]
    allowed_roots = {"assets", "css", "js"}
    allowed_pages = {"index.html", "shop.html", "product.html", "cart.html", "checkout.html", "confirmation.html", "about.html", "contact.html", "admin.html", "admin-setup.html", "robots.txt", "sitemap.xml"}
    if first not in allowed_roots and asset_path not in allowed_pages: abort(404)
    return send_from_directory(ROOT, asset_path)


@flask_app.errorhandler(404)
def not_found(_error):
    if request.path.startswith("/api/"): return jsonify(error="This store request is not supported."), 404
    return "Not found", 404


# Uvicorn loads `app` as ASGI. Keep the Flask application available separately
# for the built-in development runner and Flask's test client.
app = WsgiToAsgi(flask_app)


def main():
    parser = argparse.ArgumentParser(description="Run the ON BY INCENSE DESIGN JSON store backend")
    parser.add_argument("--host", default=os.environ.get("OBI_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args()
    ensure_storage()
    flask_app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()
