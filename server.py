from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
RAILWAY_MODE = bool(
    os.getenv("RAILWAY_PROJECT_ID")
    or os.getenv("RAILWAY_SERVICE_ID")
    or os.getenv("RAILWAY_ENVIRONMENT_NAME")
    or os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
)
PRODUCTION_MODE = RAILWAY_MODE or os.getenv("APP_ENV", "").strip().lower() in {"prod", "production"}
LEGACY_JSON_MODE = os.getenv("LEGACY_JSON_MODE", "").strip().lower() in {"1", "true", "yes"}


def configured_path(variable: str, fallback: Path) -> Path:
    value = os.getenv(variable, "").strip()
    return Path(value).expanduser().resolve() if value else fallback.resolve()


def configured_public_site_url() -> str:
    """Return a validated HTTPS origin for canonical and crawler URLs."""
    value = os.getenv("PUBLIC_SITE_URL", "").strip().rstrip("/")
    if not value:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        raise RuntimeError("PUBLIC_SITE_URL must be the public HTTPS origin, such as https://your-domain.example.")
    return f"https://{parsed.netloc}"


volume_root = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
STORAGE_ROOT = configured_path("STORAGE_DIR", Path(volume_root) if volume_root else ROOT)
DATA_DIR = configured_path("DATA_DIR", STORAGE_ROOT / "json")
IMAGE_DIR = configured_path("IMAGE_DIR", STORAGE_ROOT / "images")
PRODUCT_IMAGE_DIR = IMAGE_DIR / "products"
HOMEPAGE_IMAGE_DIR = IMAGE_DIR / "homepage" / "hero"
SOURCE_IMAGE_DIR = ROOT / "images"
SEED_DATA_DIR = configured_path("SEED_DATA_DIR", ROOT / "seed_data")
COOKIE_NAME = "onby_admin_session"
MAX_IMAGE_BYTES = 15 * 1024 * 1024
PASSWORD_ROUNDS = 600_000
DEFAULT_WHATSAPP_NUMBER = "+91 92172 99927"
SECTIONS = ("products", "settings", "discounts", "orders", "enquiries", "admin")
SEED_SECTIONS = ("products", "settings", "discounts")
SESSION_SECRET_CONFIGURED = bool(os.getenv("SESSION_SECRET", "").strip())
SESSION_SECRET = os.getenv("SESSION_SECRET", "").strip() or secrets.token_urlsafe(48)
_store_lock = threading.RLock()
_hero_file_lock = threading.RLock()
logger = logging.getLogger(__name__)
_sessions: dict[str, float] = {}
_login_attempts: dict[str, list[float]] = {}
_recovery_attempts: dict[str, list[float]] = {}
_enquiry_attempts: dict[str, list[float]] = {}
_setup_code_expires_at = time.time() + 24 * 60 * 60


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initial_json(name: str) -> Any:
    if name in ("orders", "enquiries"):
        return {"records": []}
    if name == "admin":
        return {"initialized": False, "password_hash": "", "recovery_hash": "", "master_password_hash": ""}
    if name == "products":
        return []
    if name in ("settings", "discounts"):
        return {}
    return {}


def initialize_storage(bootstrap_admin: bool = False) -> None:
    if PRODUCTION_MODE:
        mounted_volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
        if RAILWAY_MODE:
            if not mounted_volume:
                raise RuntimeError("Attach a Railway volume before starting the production service.")
            mount_path = Path(mounted_volume).resolve()
            for label, configured in (("STORAGE_DIR", STORAGE_ROOT), ("DATA_DIR", DATA_DIR), ("IMAGE_DIR", IMAGE_DIR)):
                if not configured.is_relative_to(mount_path):
                    raise RuntimeError(f"{label} must be inside the Railway volume mounted at {mount_path}.")
        elif not (os.getenv("STORAGE_DIR", "").strip() or mounted_volume):
            raise RuntimeError("Production needs persistent storage. Set STORAGE_DIR or attach a Railway volume.")
        if not SESSION_SECRET_CONFIGURED or len(SESSION_SECRET) < 32:
            raise RuntimeError("Production needs SESSION_SECRET with at least 32 characters.")
        if not os.getenv("DATABASE_URL", "").strip():
            raise RuntimeError("Production needs DATABASE_URL for its PostgreSQL business database.")
        if not configured_public_site_url():
            raise RuntimeError("Production needs PUBLIC_SITE_URL set to the confirmed HTTPS domain.")

    if not os.getenv("DATABASE_URL", "").strip() and not LEGACY_JSON_MODE:
        raise RuntimeError("PostgreSQL DATABASE_URL is required. Set LEGACY_JSON_MODE=true only for isolated local compatibility fixtures.")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    PRODUCT_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    HOMEPAGE_IMAGE_DIR.mkdir(parents=True, exist_ok=True)

    copy_starting_images()
    if os.getenv("DATABASE_URL", "").strip():
        if bootstrap_admin:
            initialize_admin_from_environment()
        return
    for name in SECTIONS:
        path = DATA_DIR / f"{name}.json"
        if not path.exists():
            seed_path = SEED_DATA_DIR / f"{name}.json"
            if name in SEED_SECTIONS and seed_path.is_file():
                try:
                    initial_value = json.loads(seed_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"Starting {name} data could not be read safely.") from exc
            elif name in SEED_SECTIONS and PRODUCTION_MODE:
                raise RuntimeError(f"Missing safe starting data file: {seed_path.name}")
            else:
                initial_value = _initial_json(name)
            write_json(name, initial_value, keep_backup=False)
    image_index = DATA_DIR / "images.json"
    if not image_index.exists():
        write_json("images", {"records": []}, keep_backup=False)

    if bootstrap_admin or not os.getenv("DATABASE_URL", "").strip():
        initialize_admin_from_environment()


def copy_starting_images() -> None:
    """Copy bundled product images to persistent storage without replacing existing files."""
    source_root = SOURCE_IMAGE_DIR.resolve()
    destination_root = IMAGE_DIR.resolve()
    if source_root == destination_root or not source_root.is_dir():
        return
    for source in source_root.rglob("*"):
        if not source.is_file():
            continue
        relative = source.relative_to(source_root)
        destination = destination_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            continue
        try:
            with source.open("rb") as source_file, destination.open("xb") as destination_file:
                shutil.copyfileobj(source_file, destination_file)
        except FileExistsError:
            # Another initializer may have copied this file first; never overwrite it.
            continue
        

def initialize_admin_from_environment() -> None:
    """Bootstrap a new admin, or apply one explicitly requested reset once."""
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import admin_data as database_admin_data, write_admin_data

        data = database_admin_data()
        reset_requested = os.getenv("RESET_ADMIN_FROM_ENV", "").strip().lower() in {"true", "1", "yes"}
        if not reset_requested and data.pop("environment_reset_applied", False):
            write_admin_data(data)
        if not reset_requested and data.get("initialized"):
            return
        if reset_requested and data.get("environment_reset_applied"):
            return
        password = os.getenv("INITIAL_ADMIN_PASSWORD", "")
        master_password = os.getenv("INITIAL_MASTER_PASSWORD", "")
        if not password and not master_password:
            if PRODUCTION_MODE and not (os.getenv("INITIAL_ADMIN_SETUP_CODE", "").strip() and not reset_requested):
                raise RuntimeError("Set INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD for first production startup.")
            return
        if not password or not master_password:
            raise RuntimeError("Set both INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD.")
        try:
            password = validate_password(password)
            master_password = validate_password(master_password)
        except HTTPException as exc:
            raise RuntimeError("Admin passwords must be 12+ characters with upper/lowercase, a number, and a symbol.") from exc
        if hmac.compare_digest(password, master_password):
            raise RuntimeError("INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD must be different.")
        data.update({"initialized": True, "password_hash": password_hash(password),
                     "master_password_hash": password_hash(master_password), "updated_at": now_iso()})
        if reset_requested:
            data["environment_reset_applied"] = True
        write_admin_data(data)
        if reset_requested:
            clear_admin_sessions()
        return
    data = admin_data()
    reset_requested = os.getenv("RESET_ADMIN_FROM_ENV", "").strip().lower() in {"true", "1", "yes"}

    if not reset_requested:
        if data.pop("environment_reset_applied", False):
            write_json("admin", data)
        if data.get("initialized"):
            return

    password = os.getenv("INITIAL_ADMIN_PASSWORD", "")
    master_password = os.getenv("INITIAL_MASTER_PASSWORD", "")
    if reset_requested and data.get("initialized") and data.get("environment_reset_applied"):
        return
    if not password and not master_password:
        if PRODUCTION_MODE:
            if reset_requested:
                raise RuntimeError("Set INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD to reset production admin access.")
            raise RuntimeError("Set INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD for first production startup.")
        return
    if not password or not master_password:
        raise RuntimeError("Set both INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD.")
    try:
        password = validate_password(password)
        master_password = validate_password(master_password)
    except HTTPException as exc:
        raise RuntimeError("Production admin passwords must be 12+ characters with upper/lowercase, a number, and a symbol.") from exc
    if hmac.compare_digest(password, master_password):
        raise RuntimeError("INITIAL_ADMIN_PASSWORD and INITIAL_MASTER_PASSWORD must be different.")
    data.update({
        "initialized": True,
        "password_hash": password_hash(password),
        "master_password_hash": password_hash(master_password),
        "updated_at": now_iso(),
    })
    if reset_requested:
        data["environment_reset_applied"] = True
    else:
        data.setdefault("recovery_hash", "")
    write_json("admin", data)
    if reset_requested:
        clear_admin_sessions()
        _login_attempts.clear()
        _recovery_attempts.clear()


def session_key(token: str) -> str:
    return hmac.new(SESSION_SECRET.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def client_address(request: Request) -> str:
    if RAILWAY_MODE:
        railway_ip = request.headers.get("x-real-ip", "").strip()
        try:
            return str(ipaddress.ip_address(railway_ip))
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


@contextmanager
def _file_lock():
    """Serialize read-modify-write operations across threads and server processes."""
    lock_path = DATA_DIR / ".store.lock"
    lock_path.parent.mkdir(exist_ok=True)
    with _store_lock, lock_path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def read_json(name: str) -> Any:
    if name not in (*SECTIONS, "images"):
        raise ValueError("Unknown data file")
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import (
            admin_data as database_admin_data,
            image_index,
            list_enquiries,
            list_orders,
            products as database_products,
            read_setting_group,
        )

        if name == "products":
            return database_products()
        if name == "settings":
            return read_setting_group("settings")
        if name == "discounts":
            return read_setting_group("discounts")
        if name == "orders":
            return {"records": list_orders()}
        if name == "enquiries":
            return {"records": list_enquiries()}
        if name == "admin":
            return database_admin_data()
        if name == "images":
            return image_index()
    with _file_lock():
        return _read_json_unlocked(name)


def _read_json_unlocked(name: str) -> Any:
    path = DATA_DIR / f"{name}.json"
    if not path.exists():
        return _initial_json(name)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        backup = path.with_suffix(path.suffix + ".bak")
        if backup.exists():
            try:
                return json.loads(backup.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        raise HTTPException(500, f"Saved {name} data could not be read safely.") from exc


def write_json(name: str, value: Any, keep_backup: bool = True) -> None:
    if name not in (*SECTIONS, "images"):
        raise ValueError("Unknown data file")
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import write_admin_data, write_setting_group

        if name == "settings":
            write_setting_group("settings", value if isinstance(value, dict) else {})
            return
        if name == "discounts":
            write_setting_group("discounts", value if isinstance(value, dict) else {})
            return
        if name == "admin":
            write_admin_data(value if isinstance(value, dict) else {})
            return
        if name == "products":
            save_product_rows(_rows_from_product_data(value))
            return
        if name in {"orders", "enquiries", "images"}:
            raise RuntimeError(f"Direct file-style writes to {name} are disabled when PostgreSQL is configured.")
    with _file_lock():
        _write_json_unlocked(name, value, keep_backup)


def _write_json_unlocked(name: str, value: Any, keep_backup: bool = True) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    path = DATA_DIR / f"{name}.json"
    temp = DATA_DIR / f".{name}.{uuid.uuid4().hex}.tmp"
    encoded = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if keep_backup and path.exists():
        backup_temp = path.with_suffix(path.suffix + ".bak.tmp")
        shutil.copyfile(path, backup_temp)
        os.replace(backup_temp, path.with_suffix(path.suffix + ".bak"))
    try:
        temp.write_text(encoded, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def update_json(name: str, update):
    """Apply a read/modify/write operation while holding the shared data lock."""
    if name not in (*SECTIONS, "images"):
        raise ValueError("Unknown data file")
    if os.getenv("DATABASE_URL", "").strip() and name in {"settings", "discounts"}:
        from database_store import update_setting_group

        return update_setting_group(name, update)
    with _file_lock():
        value = _read_json_unlocked(name)
        result = update(value)
        _write_json_unlocked(name, value)
        return result


def product_rows() -> list[dict[str, Any]]:
    return _rows_from_product_data(read_json("products"))


def _rows_from_product_data(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("value"), list):
        return data["value"]
    if isinstance(data, dict) and isinstance(data.get("products"), list):
        return data["products"]
    return []


def mutate_product_rows(change):
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import archive_product, save_product

        rows = product_rows()
        original_ids = {int(row["id"]) for row in rows}
        result = change(rows)
        current_ids = {int(row["id"]) for row in rows}
        if isinstance(result, dict) and result.get("id") is not None:
            save_product(result)
        for removed_id in original_ids - current_ids:
            archive_product(removed_id)
        return result
    def apply(data):
        rows = _rows_from_product_data(data)
        result = change(rows)
        if isinstance(data, dict) and "value" in data:
            data["value"] = rows
            data["Count"] = len(rows)
        elif isinstance(data, dict) and "products" in data:
            data["products"] = rows
        else:
            data = rows
        return result, data
    result_box = {}
    def update(data):
        result, updated_data = apply(data)
        result_box["value"] = result
        return updated_data
    update_json("products", update)
    return result_box.get("value")


def save_product_rows(rows: list[dict[str, Any]]) -> None:
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import archive_product, save_product

        current_ids = {int(row["id"]) for row in rows}
        original_ids = {int(row["id"]) for row in product_rows()}
        for row in rows:
            save_product(row)
        for removed_id in original_ids - current_ids:
            archive_product(removed_id)
        return
    def replace(old):
        if isinstance(old, dict) and "value" in old:
            old["value"] = rows
            old["Count"] = len(rows)
        elif isinstance(old, dict) and "products" in old:
            old["products"] = rows
        else:
            old = rows
        return old
    update_json("products", replace)


def password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ROUNDS)
    return f"pbkdf2_sha256${PASSWORD_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_hash(value: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def validate_password(value: Any) -> str:
    password = str(value or "")
    if len(password) < 12 or len(password) > 256 or not any(c.islower() for c in password) or not any(c.isupper() for c in password) or not any(c.isdigit() for c in password) or not any(not c.isalnum() for c in password):
        raise HTTPException(400, "Use at least 12 characters with upper and lower case letters, a number, and a symbol.")
    return password


def admin_data() -> dict[str, Any]:
    data = read_json("admin")
    return data if isinstance(data, dict) else {"initialized": False, "password_hash": "", "recovery_hash": "", "master_password_hash": ""}


def require_admin(request: Request) -> str:
    token = request.cookies.get(COOKIE_NAME, "")
    key = session_key(token) if token else ""
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import valid_session

        if not token or not valid_session(key):
            raise HTTPException(401, "Please log in to continue.")
        return token
    expiry = _sessions.get(key)
    if not expiry or expiry <= time.time():
        _sessions.pop(key, None)
        raise HTTPException(401, "Please log in to continue.")
    return token


def start_admin_session(token: str, expiry: float) -> None:
    key = session_key(token)
    if os.getenv("DATABASE_URL", "").strip():
        from datetime import timedelta
        from database_store import admin_data as database_admin_data, create_session

        user_id = database_admin_data().get("user_id")
        if not user_id:
            raise HTTPException(503, "Admin account is not ready. Run the database migration and setup first.")
        create_session(key, uuid.UUID(user_id), datetime.fromtimestamp(expiry, timezone.utc))
    else:
        _sessions[key] = expiry


def remove_admin_session(token: str) -> None:
    key = session_key(token) if token else ""
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import delete_session

        if key:
            delete_session(key)
    else:
        _sessions.pop(key, None)


def clear_admin_sessions() -> None:
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import clear_sessions

        clear_sessions()
    else:
        _sessions.clear()


def require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        host = request.headers.get("host", "")
        configured_origin = configured_public_site_url() if os.getenv("PUBLIC_SITE_URL", "").strip() else ""
        allowed_origins = {host.lower()}
        if configured_origin:
            allowed_origins.add(urlsplit(configured_origin).netloc.lower())
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in allowed_origins:
            raise HTTPException(403, "This request could not be verified.")


def safe_text(value: Any, label: str, limit: int, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise HTTPException(400, f"{label} is required.")
    if len(text) > limit:
        raise HTTPException(400, f"{label} is too long.")
    return text


def make_slug(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", normalized)).strip("-") or "furniture-item"


def normalize_product(body: dict[str, Any], old: dict[str, Any] | None = None, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    old = old or {}
    rows = rows or []
    name = safe_text(body.get("name"), "Furniture name", 160, True)
    slug = make_slug(name)
    if any(row.get("slug") == slug and row.get("id") != old.get("id") for row in rows):
        raise HTTPException(400, "Another product already uses this name.")
    try:
        price = int(body.get("price_paise"))
        sale = body.get("sale_price_paise")
        sale = int(sale) if sale not in (None, "") else None
    except (ValueError, TypeError):
        raise HTTPException(400, "Enter a valid product price.")
    if price <= 0 or price > 100_000_000_000:
        raise HTTPException(400, "Enter a valid product price.")
    if sale is not None and (sale <= 0 or sale >= price):
        raise HTTPException(400, "Sale price must be lower than the regular price.")
    sku = safe_text(body.get("sku", old.get("sku", "")), "SKU", 80)
    if sku and any(str(row.get("sku", "")).casefold() == sku.casefold() and row.get("id") != old.get("id") for row in rows):
        raise HTTPException(400, "Another product already uses this SKU.")
    cost_value = body.get("cost_price_paise", old.get("cost_price_paise"))
    try:
        cost_price = int(cost_value) if cost_value not in (None, "") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter a valid cost price.")
    if cost_price is not None and not 0 <= cost_price <= 100_000_000_000:
        raise HTTPException(400, "Enter a valid cost price.")
    stock_value = body.get("stock_quantity", old.get("stock_quantity"))
    try:
        stock_quantity = int(stock_value) if stock_value not in (None, "") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter a valid stock quantity.")
    if stock_quantity is not None and not 0 <= stock_quantity <= 10_000_000:
        raise HTTPException(400, "Enter a valid stock quantity.")
    images = body.get("images", old.get("images", []))
    if not isinstance(images, list) or len(images) > 12 or any(not valid_image_reference(p) for p in images):
        raise HTTPException(400, "Choose valid product photos.")
    if not images:
        raise HTTPException(400, "Choose at least one product photo.")
    product_id = int(old.get("id") or max((int(row.get("id", 0)) for row in rows), default=0) + 1)
    product = {
        **old,
        "id": product_id, "slug": slug, "name": name,
        "sku": sku, "cost_price_paise": cost_price,
        "category": safe_text(body.get("category"), "Furniture type", 80, True),
        "price_paise": price, "sale_price_paise": sale,
        "sale_active": bool(body.get("sale_active")) and sale is not None,
        "sale_start_at": body.get("sale_start_at") or None,
        "sale_end_at": body.get("sale_end_at") or None,
        "sale_stack_discounts": bool(body.get("sale_stack_discounts")),
        "description": safe_text(body.get("description"), "Description", 2000),
        "dimensions": safe_text(body.get("dimensions", old.get("dimensions", "")), "Dimensions", 180),
        "materials": safe_text(body.get("materials", old.get("materials", "")), "Materials", 500),
        "images": images,
        "in_stock": bool(body.get("in_stock", body.get("availability_confirmed", True))),
        "availability_confirmed": bool(body.get("availability_confirmed", True)),
        "stock_quantity": stock_quantity,
        "featured": bool(body.get("featured")), "bestseller": bool(body.get("bestseller")),
        "new_arrival": bool(body.get("new_arrival")), "discount_eligible": bool(body.get("discount_eligible", True)),
        "active": bool(body.get("active", True)), "is_demo": bool(body.get("is_demo", False)),
        "demo_approved": bool(body.get("demo_approved", False)),
        "created_at": old.get("created_at") or now_iso(), "updated_at": now_iso(),
    }
    return product


def valid_image_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("/images/"):
        return False
    relative = value[len("/images/"):].split("?", 1)[0]
    candidate = (IMAGE_DIR / relative).resolve()
    try:
        candidate.relative_to(IMAGE_DIR.resolve())
        return candidate.is_file()
    except ValueError:
        return False


def _hero_file_for_url(value: Any) -> Path | None:
    if not isinstance(value, str) or not value.startswith("/images/"):
        return None
    relative = value[len("/images/"):].split("?", 1)[0]
    candidate = (IMAGE_DIR / relative).resolve()
    try:
        candidate.relative_to(HOMEPAGE_IMAGE_DIR.resolve())
    except ValueError:
        return None
    return candidate


def valid_hero_image_path(value: Any) -> bool:
    candidate = _hero_file_for_url(value)
    return bool(candidate and candidate.is_file())


def cleanup_inactive_hero_files(active_path: Any, pending_path: Any = None) -> None:
    """Remove only inactive files directly inside the dedicated hero folder."""
    root = HOMEPAGE_IMAGE_DIR.resolve()
    active = _hero_file_for_url(active_path)
    active_path = active.resolve() if active and active.is_file() else None
    pending = _hero_file_for_url(pending_path)
    pending_path = pending.resolve() if pending and pending.is_file() else None
    try:
        candidates = list(root.iterdir())
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            return
        logger.warning("Could not scan homepage hero storage (error_type=%s)", type(exc).__name__)
        return
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
            if resolved in {active_path, pending_path} or not resolved.is_file():
                continue
            resolved.unlink()
        except (OSError, ValueError) as exc:
            logger.warning("Could not remove an inactive homepage hero file (error_type=%s)", type(exc).__name__)


def valid_image_reference(value: Any) -> bool:
    if valid_image_path(value):
        return True
    if not isinstance(value, str) or len(value) > 2048:
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None and parsed.password is None
    except ValueError:
        return False


def active_sale(product: dict[str, Any]) -> bool:
    if not product.get("sale_active") or not product.get("sale_price_paise"):
        return False
    now = datetime.now(timezone.utc)
    for key, op in (("sale_start_at", "start"), ("sale_end_at", "end")):
        value = product.get(key)
        if value:
            try:
                date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                if op == "start" and date > now or op == "end" and date <= now:
                    return False
            except ValueError:
                return False
    return True


def create_quote(items: Any) -> dict[str, Any]:
    if not isinstance(items, list) or not items or len(items) > 100:
        raise HTTPException(400, "Your cart is empty or contains too many items.")
    products = product_rows()
    discounts = read_json("discounts")
    automatic_enabled = discounts.get("automatic_discount_enabled") is True
    eligible_quantity = 0
    by_id = {int(item.get("id", 0)): item for item in products}
    lines, subtotal, eligible_subtotal = [], 0, 0
    for raw in items:
        try:
            item_id, quantity = int(raw.get("product_id")), int(raw.get("quantity"))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(400, "A cart item is invalid.")
        product = by_id.get(item_id)
        if not product or not product.get("active", True) or not product.get("category_active", True) or (product.get("is_demo") and not product.get("demo_approved")):
            raise HTTPException(400, "A product in your cart is no longer available.")
        if not product.get("availability_confirmed") or not product.get("in_stock") or product.get("stock_quantity") is not None and int(product["stock_quantity"]) <= 0:
            raise HTTPException(400, f"{product.get('name', 'This item')} is currently unavailable for sale.")
        if quantity < 1 or quantity > 99:
            raise HTTPException(400, "Choose a quantity between 1 and 99.")
        if product.get("stock_quantity") is not None and quantity > int(product["stock_quantity"]):
            raise HTTPException(400, f"Only {product['stock_quantity']} of {product['name']} are available.")
        on_sale = active_sale(product)
        price = int(product.get("sale_price_paise") if on_sale else product.get("price_paise", 0))
        line_total = price * quantity
        eligible = bool(product.get("discount_eligible", True)) and (not on_sale or product.get("sale_stack_discounts")) and price >= int(discounts.get("min_eligible_price_paise", 0))
        subtotal += line_total
        if eligible:
            eligible_subtotal += line_total
            eligible_quantity += quantity
        lines.append({"product_id": item_id, "name": product["name"], "slug": product.get("slug", ""), "quantity": quantity, "price_paise": price, "line_total_paise": line_total, "discount_paise": 0, "total_after_discount_paise": line_total, "image": (product.get("images") or [""])[0], "on_sale": on_sale, "discount_eligible": eligible})

    # Calculate the saving once on the eligible subtotal, then allocate its
    # paise to eligible lines by largest remainder so line totals add up exactly.
    try:
        max_percent = Decimal(str(discounts.get("max_discount_percent", 20)))
    except (InvalidOperation, TypeError, ValueError):
        max_percent = Decimal(20)
    if not max_percent.is_finite():
        max_percent = Decimal(20)
    # The storefront advertises one configured offer, so apply that same
    # percentage to the eligible subtotal regardless of item count.
    if automatic_enabled and eligible_quantity:
        try:
            discount_percent = Decimal(str(discounts.get("automatic_discount_percent", max_percent)))
        except (InvalidOperation, TypeError, ValueError):
            discount_percent = max_percent
        if not discount_percent.is_finite() or not Decimal(0) <= discount_percent <= max_percent:
            discount_percent = max_percent
    else:
        discount_percent = Decimal(0)
    discount_percent = min(max(Decimal(0), discount_percent), max(Decimal(0), max_percent))
    percent_basis_points = int(discount_percent * 100)
    if not automatic_enabled:
        discount_percent = Decimal(0)
        percent_basis_points = 0
    saving = (eligible_subtotal * percent_basis_points + 5000) // 10000
    saving = min(saving, eligible_subtotal, subtotal)
    allocation = []
    allocated = 0
    for index, line in enumerate(lines):
        if not line["discount_eligible"] or not percent_basis_points:
            continue
        raw_amount = line["line_total_paise"] * percent_basis_points
        amount, remainder = divmod(raw_amount, 10000)
        line["discount_paise"] = amount
        allocated += amount
        allocation.append((remainder, index))
    for _remainder, index in sorted(allocation, key=lambda item: (-item[0], item[1]))[: max(0, saving - allocated)]:
        lines[index]["discount_paise"] += 1
    for line in lines:
        line["total_after_discount_paise"] = line["line_total_paise"] - line["discount_paise"]

    return {"lines": lines, "subtotal_paise": subtotal, "eligible_subtotal_paise": eligible_subtotal, "discount_percent": float(discount_percent), "discount_paise": saving, "total_paise": subtotal - saving, "automatic_discount_enabled": bool(automatic_enabled), "eligible_quantity": eligible_quantity, "delivery_note": "Delivery charges and availability will be confirmed by the showroom.", "max_discount_percent": float(max_percent)}


def public_discount_settings(discounts: Any) -> dict[str, Any]:
    if not isinstance(discounts, dict):
        discounts = {}
    try:
        percent = Decimal(str(discounts.get("automatic_discount_percent", 0)))
    except (InvalidOperation, TypeError, ValueError):
        percent = Decimal(0)
    try:
        maximum = Decimal(str(discounts.get("max_discount_percent", 20)))
    except (InvalidOperation, TypeError, ValueError):
        maximum = Decimal(20)
    if not maximum.is_finite() or not Decimal(0) <= maximum <= Decimal(100):
        maximum = Decimal(20)
    enabled = discounts.get("automatic_discount_enabled") is True
    if not percent.is_finite() or not Decimal(0) <= percent <= Decimal(100):
        percent = Decimal(0)
    enabled = bool(enabled)
    return {
        "automatic_discount_enabled": enabled,
        "automatic_discount_percent": float(maximum if enabled else 0),
        "max_discount_percent": float(maximum),
        "min_eligible_price_paise": max(0, int(discounts.get("min_eligible_price_paise", 0) or 0)),
    }


def visible_store_settings(value: Any) -> dict[str, Any]:
    """Hide retired homepage copy while leaving existing saved settings intact."""
    settings = dict(value) if isinstance(value, dict) else {}
    settings.pop("announcement", None)
    settings.pop("promotional_heading", None)
    if not settings.get("hero_image") or str(settings.get("hero_image", "")).split("?", 1)[0] == "/images/homepage/5730f48c6cd0432f896ad482db881543.png":
        settings["hero_image"] = "/images/homepage/5730f48c6cd0432f896ad482db881543-1024.webp"
    return settings


app = FastAPI(title="ON BY INCENSE DESIGN", docs_url=None, redoc_url=None, openapi_url=None)
from business_api import router as business_router

app.include_router(business_router)


@app.middleware("http")
async def prevent_api_caching(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/") or path in {"/admin.html", "/admin-setup.html", "/js/admin.js", "/js/admin-setup.js", "/js/api.js"}:
        response.headers["Cache-Control"] = "no-store, private"
    return response


@app.on_event("startup")
def startup() -> None:
    global _setup_code_expires_at
    if PRODUCTION_MODE:
        from database import check_database

        check_database()
    initialize_storage(bootstrap_admin=True)
    if not admin_data().get("initialized"):
        if os.getenv("DATABASE_URL", "").strip():
            from database_store import ensure_admin_setup_challenge

            setup_code = os.getenv("INITIAL_ADMIN_SETUP_CODE", "").strip()
            if not setup_code:
                raise RuntimeError("Configure INITIAL_ADMIN_SETUP_CODE securely, or set both initial admin password environment variables.")
            challenge = ensure_admin_setup_challenge(setup_code)
            if challenge["initialized"]:
                return
            _setup_code_expires_at = challenge["expires_at"].timestamp()
        else:
            _setup_code_expires_at = time.time() + 24 * 60 * 60
        print("\nON BY INCENSE DESIGN first-time admin setup")
        print("Admin setup is incomplete. Use /admin-setup.html with the configured setup code. The code is not written to logs.\n")


@app.get("/api/health")
def health() -> dict[str, str]:
    if os.getenv("DATABASE_URL", "").strip():
        from database import DatabaseNotConfigured, check_database

        try:
            check_database()
        except (DatabaseNotConfigured, RuntimeError) as exc:
            raise HTTPException(503, str(exc)) from exc
    return {"status": "ok"}


@app.get("/api/products")
def public_products() -> list[dict[str, Any]]:
    return [row for row in product_rows() if row.get("active", True) and row.get("category_active", True) and (not row.get("is_demo") or row.get("demo_approved"))]


@app.get("/api/products/{identifier}")
def public_product(identifier: str) -> dict[str, Any]:
    rows = public_products()
    item = next((row for row in rows if str(row.get("slug")) == identifier or str(row.get("id")) == identifier), None)
    if not item:
        raise HTTPException(404, "That product could not be found.")
    return item


@app.get("/api/settings")
def public_settings() -> dict[str, Any]:
    settings = visible_store_settings(read_json("settings"))
    settings["discounts"] = public_discount_settings(read_json("discounts"))
    return settings


@app.get("/api/discounts")
def public_discounts() -> dict[str, Any]:
    return public_discount_settings(read_json("discounts"))


@app.post("/api/cart/quote")
async def cart_quote(request: Request) -> dict[str, Any]:
    body = await request.json()
    return create_quote(body.get("items"))


@app.post("/api/orders")
async def create_order(request: Request) -> dict[str, Any]:
    require_same_origin(request)
    body = await request.json()
    customer = body.get("customer") or {}
    if not isinstance(customer, dict):
        raise HTTPException(400, "Enter valid delivery details.")
    name = safe_text(customer.get("name"), "Your name", 120, True)
    phone = safe_text(customer.get("phone"), "Phone number", 40, True)
    phone_digits = re.sub(r"\D", "", phone)
    if not 8 <= len(phone_digits) <= 15:
        raise HTTPException(400, "Enter a valid phone number.")
    house = safe_text(customer.get("house"), "House, flat, or building", 180, True)
    street = safe_text(customer.get("street"), "Street or locality", 300, True)
    landmark = safe_text(customer.get("landmark"), "Landmark", 180)
    city = safe_text(customer.get("city"), "City", 120, True)
    state = safe_text(customer.get("state"), "State", 120, True)
    pincode = safe_text(customer.get("pincode"), "PIN code", 6, True)
    if not re.fullmatch(r"[1-9]\d{5}", pincode):
        raise HTTPException(400, "Enter a valid 6-digit PIN code.")
    delivery_notes = safe_text(customer.get("delivery_notes"), "Delivery notes", 1000)
    address = ", ".join(part for part in (house, street, landmark) if part)
    request_key = str(body.get("idempotency_key", "")).strip()
    try:
        request_key = str(uuid.UUID(request_key))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Refresh checkout and try again.")
    quote_data = create_quote(body.get("items"))
    settings = read_json("settings")
    order_id = uuid.uuid4().hex[:12].upper()
    record = {
        "id": order_id,
        "idempotency_key": request_key,
        "created_at": now_iso(),
        "status": "Pending showroom confirmation",
        "payment_status": "Unpaid",
        "customer_name": name,
        "phone": phone,
        "house": house,
        "street": street,
        "landmark": landmark,
        "address": address,
        "city": city,
        "state": state,
        "pincode": pincode,
        "delivery_notes": delivery_notes,
        "lines": quote_data["lines"],
        "subtotal_paise": quote_data["subtotal_paise"],
        "eligible_subtotal_paise": quote_data["eligible_subtotal_paise"],
        "discount_percent": quote_data["discount_percent"],
        "discount_paise": quote_data["discount_paise"],
        "total_paise": quote_data["total_paise"],
        "delivery_charges_paise": None,
        "delivery_note": quote_data["delivery_note"],
        "quote_snapshot": quote_data,
        "whatsapp_number_used": re.sub(r"\D", "", str(settings.get("whatsapp_number") or DEFAULT_WHATSAPP_NUMBER)),
    }
    def save_order(orders):
        if not isinstance(orders, dict):
            orders = {"records": []}
        records = orders.setdefault("records", [])
        existing = next((row for row in records if row.get("idempotency_key") == request_key), None)
        if existing:
            customer_fields = ("customer_name", "phone", "house", "street", "landmark", "city", "state", "pincode", "delivery_notes")
            same_customer = all(existing.get(key, "") == value for key, value in zip(customer_fields, (name, phone, house, street, landmark, city, state, pincode, delivery_notes)))
            old_items = [(row.get("product_id"), row.get("quantity"), row.get("options")) for row in existing.get("lines", [])]
            new_items = [(row.get("product_id"), row.get("quantity"), row.get("options")) for row in quote_data.get("lines", [])]
            if not same_customer or old_items != new_items:
                raise HTTPException(409, "This checkout request was already used. Start a fresh checkout to save changed details.")
            return existing
        records.insert(0, record)
        return record
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import save_store_order

        saved = save_store_order(record)
    else:
        saved = update_json("orders", save_order)
    quote_snapshot = saved.get("quote_snapshot") or quote_data
    wa = saved.get("whatsapp_number_used") or re.sub(r"\D", "", str(settings.get("whatsapp_number") or DEFAULT_WHATSAPP_NUMBER))
    currency = lambda paise: f"INR {int(paise) / 100:,.2f}"
    message_lines = [
        f"Hello {settings.get('business_name', 'ON BY INCENSE DESIGN')},",
        f"Order request {saved['id']}",
        "",
        "Furniture:",
    ]
    for line in quote_snapshot["lines"]:
        message_lines.extend([
            f"• {line['name']}",
            f"  Quantity: {line['quantity']} · Unit price: {currency(line['price_paise'])}",
            f"  Item subtotal: {currency(line['line_total_paise'])}",
        ])
        if line.get("options"):
            message_lines.append(f"  Options: {line['options']}")
        if int(line.get("discount_paise", 0)):
            message_lines.append(f"  Furniture discount: − {currency(line['discount_paise'])}")
        message_lines.append(f"  Item total: {currency(line.get('total_after_discount_paise', line['line_total_paise']))}")
    message_lines.extend([
        "",
        f"Subtotal: {currency(quote_snapshot['subtotal_paise'])}",
        f"Furniture discount ({quote_snapshot['discount_percent']:g}%): − {currency(quote_snapshot['discount_paise'])}",
        f"Merchandise total: {currency(quote_snapshot['total_paise'])}",
        "Delivery charges: To be confirmed by the showroom",
        "Status: Pending showroom confirmation · Unpaid",
        "",
        f"Recipient: {saved['customer_name']}",
        f"Phone: {saved['phone']}",
        f"Delivery address: {saved['house']}, {saved['street']}",
        *( [f"Landmark: {saved['landmark']}"] if saved.get("landmark") else [] ),
        f"City: {saved['city']}",
        f"State: {saved['state']}",
        f"PIN code: {saved['pincode']}",
        *( [f"Delivery notes: {saved['delivery_notes']}"] if saved.get("delivery_notes") else [] ),
        "",
        "Please confirm availability, delivery, and the final price. This request is not confirmed until the showroom replies. No payment has been made.",
    ])
    message = "\n".join(message_lines)
    return {"id": saved["id"], "whatsapp_url": f"https://wa.me/{wa}?text={quote(message)}", "quote": quote_snapshot, "status": saved["status"], "payment_status": saved["payment_status"]}


@app.post("/api/enquiries")
async def create_enquiry(request: Request) -> dict[str, Any]:
    body = await request.json()
    if body.get("website"):
        return {"id": "", "whatsapp_url": "https://wa.me/"}
    host = client_address(request)
    recent = [at for at in _enquiry_attempts.get(host, []) if time.time() - at < 900]
    if len(recent) >= 10:
        raise HTTPException(429, "Too many messages were sent from this connection. Please try again later.")
    name = safe_text(body.get("name"), "Your name", 120, True)
    phone = safe_text(body.get("phone"), "Phone number", 40, True)
    email = safe_text(body.get("email"), "Email address", 254)
    subject = safe_text(body.get("subject"), "Subject", 160)
    message = safe_text(body.get("message"), "Message", 5000, True)
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    record = {"id": uuid.uuid4().hex[:12].upper(), "created_at": now_iso(), "status": "New", "archived": False, "name": name, "phone": phone, "email": email, "subject": subject, "message": message}
    recent.append(time.time())
    _enquiry_attempts[host] = recent
    def save_enquiry(data):
        if not isinstance(data, dict):
            data = {"records": []}
        data.setdefault("records", []).insert(0, record)
        return data
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import save_enquiry as save_database_enquiry

        record = save_database_enquiry(record)
    else:
        update_json("enquiries", save_enquiry)
    settings = read_json("settings")
    wa = re.sub(r"\D", "", str(settings.get("whatsapp_number") or DEFAULT_WHATSAPP_NUMBER))
    text = "\n".join([f"Hello {settings.get('business_name', 'ON BY INCENSE DESIGN')},", f"Enquiry {record['id']}", f"Name: {name}", f"Phone: {phone}", f"Email: {email or 'Not provided'}", f"About: {subject or 'General enquiry'}", f"Message: {message}"])
    return {"id": record["id"], "whatsapp_url": f"https://wa.me/{wa}?text={quote(text)}"}


@app.get("/api/admin/status")
def admin_status(request: Request) -> dict[str, bool]:
    data = admin_data()
    token = request.cookies.get(COOKIE_NAME, "")
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import valid_session

        authenticated = bool(token and valid_session(session_key(token)))
    else:
        authenticated = bool(token and _sessions.get(session_key(token), 0) > time.time())
    return {"initialized": bool(data.get("initialized")), "authenticated": authenticated}


@app.post("/api/admin/setup")
async def admin_setup(request: Request) -> dict[str, str]:
    global _setup_code_expires_at
    require_same_origin(request)
    body = await request.json()
    current = admin_data()
    if current.get("initialized"):
        raise HTTPException(409, "Admin setup has already been completed.")
    supplied_code = str(body.get("setup_code", "")).strip()
    client_ip = client_address(request)
    try:
        is_loopback_client = ipaddress.ip_address(client_ip.strip("[]")).is_loopback
    except ValueError:
        is_loopback_client = False
    local_host = request.url.hostname in ("localhost", "127.0.0.1", "::1")
    database_configured = bool(os.getenv("DATABASE_URL", "").strip())
    local_first_setup = not database_configured and not supplied_code and is_loopback_client and local_host
    if not database_configured and not local_first_setup:
        if time.time() >= _setup_code_expires_at:
            raise HTTPException(403, "The setup code has expired. Update INITIAL_ADMIN_SETUP_CODE and restart the service.")
        configured_code = os.getenv("INITIAL_ADMIN_SETUP_CODE", "").strip()
        if not configured_code or not supplied_code or not hmac.compare_digest(supplied_code, configured_code):
            raise HTTPException(403, "The one-time setup code is incorrect. Check INITIAL_ADMIN_SETUP_CODE in the service environment.")
    password = validate_password(body.get("password"))
    master_password = validate_password(body.get("master_password"))
    if hmac.compare_digest(password, master_password):
        raise HTTPException(400, "Choose a different password for Admin access and account recovery.")
    recovery = secrets.token_urlsafe(24)
    password_digest = password_hash(password)
    master_digest = password_hash(master_password)
    recovery_digest = password_hash(recovery)
    if database_configured:
        from database_store import (
            AdminSetupAlreadyCompleted, AdminSetupCodeExpired,
            AdminSetupCodeInvalid, complete_admin_setup,
        )
        try:
            complete_admin_setup(supplied_code, password_digest, master_digest, recovery_digest)
        except AdminSetupAlreadyCompleted as exc:
            raise HTTPException(409, "Admin setup has already been completed.") from exc
        except AdminSetupCodeExpired as exc:
            raise HTTPException(403, "The setup code has expired. Update INITIAL_ADMIN_SETUP_CODE and restart the service.") from exc
        except AdminSetupCodeInvalid as exc:
            raise HTTPException(403, "The one-time setup code is incorrect. Check INITIAL_ADMIN_SETUP_CODE in the service environment.") from exc
    else:
        write_json("admin", {"initialized": True, "password_hash": password_digest, "master_password_hash": master_digest, "recovery_hash": recovery_digest, "updated_at": now_iso()})
        _setup_code_expires_at = 0
    token = secrets.token_urlsafe(32)
    start_admin_session(token, time.time() + 12 * 60 * 60)
    response = JSONResponse({"ok": True, "recovery_code": recovery, "message": "Admin password saved. Copy and store the recovery code now; it is shown only once."})
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=PRODUCTION_MODE or request.url.scheme == "https", samesite="strict", max_age=12 * 60 * 60, path="/")
    return response


@app.post("/api/admin/login")
async def admin_login(request: Request) -> JSONResponse:
    require_same_origin(request)
    host = client_address(request)
    recent = [at for at in _login_attempts.get(host, []) if time.time() - at < 900]
    if len(recent) >= 8:
        raise HTTPException(429, "Too many login attempts. Wait 15 minutes and try again.")
    body = await request.json()
    data = admin_data()
    if not data.get("initialized") or not verify_hash(str(body.get("password", "")), str(data.get("password_hash", ""))):
        recent.append(time.time())
        _login_attempts[host] = recent
        raise HTTPException(401, "The password is incorrect.")
    _login_attempts.pop(host, None)
    token = secrets.token_urlsafe(32)
    start_admin_session(token, time.time() + 12 * 60 * 60)
    response = JSONResponse({"ok": True})
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=PRODUCTION_MODE or request.url.scheme == "https", samesite="strict", max_age=12 * 60 * 60, path="/")
    return response


@app.post("/api/admin/logout")
def admin_logout(request: Request) -> JSONResponse:
    require_same_origin(request)
    token = request.cookies.get(COOKIE_NAME, "")
    remove_admin_session(token)
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@app.post("/api/admin/change-password")
async def change_password(request: Request) -> dict[str, bool]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    data = admin_data()
    if not verify_hash(str(body.get("current_password", "")), str(data.get("password_hash", ""))):
        raise HTTPException(400, "Current password is incorrect.")
    password = validate_password(body.get("new_password"))
    if hmac.compare_digest(password, str(body.get("current_password", ""))):
        raise HTTPException(400, "Choose a different password.")
    data["password_hash"] = password_hash(password)
    data["updated_at"] = now_iso()
    write_json("admin", data)
    return {"ok": True}


@app.post("/api/admin/recovery-password")
async def change_recovery_password(request: Request) -> dict[str, bool]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    data = admin_data()
    if not verify_hash(str(body.get("current_password", "")), str(data.get("password_hash", ""))):
        raise HTTPException(400, "Current Admin password is incorrect.")
    master_password = validate_password(body.get("master_password"))
    if hmac.compare_digest(master_password, str(body.get("current_password", ""))):
        raise HTTPException(400, "Choose a different password for account recovery.")
    old_master_hash = str(data.get("master_password_hash", ""))
    if old_master_hash and verify_hash(master_password, old_master_hash):
        raise HTTPException(400, "Choose a different master recovery password.")
    data["master_password_hash"] = password_hash(master_password)
    data["updated_at"] = now_iso()
    write_json("admin", data)
    return {"ok": True}


@app.post("/api/admin/recover")
async def recover_password(request: Request) -> JSONResponse:
    require_same_origin(request)
    body = await request.json()
    data = admin_data()
    host = client_address(request)
    recent = [at for at in _recovery_attempts.get(host, []) if time.time() - at < 900]
    if len(recent) >= 8:
        raise HTTPException(429, "Too many recovery attempts. Wait 15 minutes and try again.")
    secret = str(body.get("recovery_password", body.get("recovery_code", "")))
    master_hash = str(data.get("master_password_hash", ""))
    master_matches = bool(master_hash and verify_hash(secret, master_hash))
    legacy_code_matches = not master_matches and bool(data.get("initialized")) and verify_hash(secret, str(data.get("recovery_hash", "")))
    if not data.get("initialized") or not (master_matches or legacy_code_matches):
        recent.append(time.time())
        _recovery_attempts[host] = recent
        raise HTTPException(400, "The master recovery password or one-time recovery code is incorrect.")
    password = validate_password(body.get("new_password"))
    if hmac.compare_digest(password, secret):
        raise HTTPException(400, "Choose a new Admin password that is different from the recovery password.")
    replacement = secrets.token_urlsafe(24) if legacy_code_matches else ""
    data.update({"password_hash": password_hash(password), "updated_at": now_iso()})
    if legacy_code_matches:
        data["recovery_hash"] = password_hash(replacement)
    write_json("admin", data)
    _recovery_attempts.pop(host, None)
    clear_admin_sessions()
    token = secrets.token_urlsafe(32)
    start_admin_session(token, time.time() + 12 * 60 * 60)
    message = "Admin password reset. Your master recovery password remains active." if master_matches else "Password changed. Save your new recovery code; the old code has been used."
    response = JSONResponse({"ok": True, "recovery_code": replacement, "recovered_with_master_password": master_matches, "message": message})
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=PRODUCTION_MODE or request.url.scheme == "https", samesite="strict", max_age=12 * 60 * 60, path="/")
    return response


@app.get("/api/admin/products")
def admin_products(request: Request) -> list[dict[str, Any]]:
    require_admin(request)
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import products as database_products

        return database_products(admin=True)
    return product_rows()


@app.get("/api/admin/products/page")
def admin_products_page(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    q: str = Query("", max_length=120),
    category: str = Query("", max_length=100),
    status: str = Query("all", max_length=20),
) -> dict[str, Any]:
    require_admin(request)
    if status not in {"all", "active", "inactive", "available", "unavailable", "sale"}:
        raise HTTPException(400, "Choose a valid product status.")
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import products_page

        return products_page(page, per_page, q=q, category=category, status="" if status == "all" else status)
    needle = q.strip().casefold()
    rows = sorted(product_rows(), key=lambda row: int(row.get("id", 0)), reverse=True)
    matching = []
    for row in rows:
        if needle and needle not in " ".join(str(row.get(key, "")) for key in ("name", "sku", "category", "slug")).casefold():
            continue
        if category and row.get("category") != category:
            continue
        available = bool(row.get("availability_confirmed") and row.get("in_stock")
                         and (row.get("stock_quantity") is None or int(row.get("stock_quantity", 0)) > 0))
        if status == "active" and row.get("active", True) is False:
            continue
        if status == "inactive" and row.get("active", True) is not False:
            continue
        if status == "available" and not available or status == "unavailable" and available:
            continue
        if status == "sale" and not active_sale(row):
            continue
        matching.append(row)
    start = (page - 1) * per_page
    return {"records": matching[start:start + per_page], "total": len(matching), "page": page, "per_page": per_page}


@app.get("/api/admin/discounts")
def admin_discounts(request: Request) -> dict[str, Any]:
    require_admin(request)
    value = read_json("discounts")
    return value if isinstance(value, dict) else {}


@app.post("/api/admin/products")
async def add_product(request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    return mutate_product_rows(lambda rows: _add_product_row(body, rows))


def _add_product_row(body, rows):
    item = normalize_product(body, rows=rows)
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import allocate_product_id

        item["id"] = allocate_product_id()
    rows.insert(0, item)
    return item


@app.put("/api/admin/products/{product_id}")
async def edit_product(product_id: int, request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    return mutate_product_rows(lambda rows: _edit_product_row(product_id, body, rows))


def _edit_product_row(product_id, body, rows):
    old = next((row for row in rows if int(row.get("id", 0)) == product_id), None)
    if not old:
        raise HTTPException(404, "Furniture could not be found.")
    item = normalize_product(body, old=old, rows=rows)
    rows[rows.index(old)] = item
    return item


@app.delete("/api/admin/products/{product_id}")
def delete_product(product_id: int, request: Request) -> dict[str, bool]:
    require_same_origin(request)
    require_admin(request)
    return mutate_product_rows(lambda rows: _delete_product_row(product_id, rows))


def _delete_product_row(product_id, rows):
    remaining = [row for row in rows if int(row.get("id", 0)) != product_id]
    if len(remaining) == len(rows):
        raise HTTPException(404, "Furniture could not be found.")
    rows[:] = remaining
    return {"ok": True}


async def save_upload(upload: UploadFile, folder: Path, kind: str = "product", *, track_asset: bool = True, filename_prefix: str = "") -> str:
    suffix = Path(upload.filename or "").suffix.lower()
    allowed = {".jpg": ("image/jpeg", b"\xff\xd8\xff"), ".jpeg": ("image/jpeg", b"\xff\xd8\xff"), ".png": ("image/png", b"\x89PNG\r\n\x1a\n"), ".webp": ("image/webp", b"RIFF")}
    if suffix not in allowed or upload.content_type != allowed[suffix][0]:
        raise HTTPException(400, "Choose a JPG, PNG, or WebP image.")
    content = await upload.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "This photo is over the 15 MB limit.")
    if len(content) < 12 or not content.startswith(allowed[suffix][1]) or suffix == ".webp" and content[8:12] != b"WEBP":
        raise HTTPException(400, "This file does not appear to be a valid image.")
    folder.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    unique_id = uuid.uuid4().hex
    filename = f"{filename_prefix}_{timestamp}_{unique_id}{suffix}" if filename_prefix else f"{unique_id}{suffix}"
    target = folder / filename
    temporary = folder / f".{unique_id}.upload"
    try:
        with temporary.open("xb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise HTTPException(500, "The image could not be saved. The current homepage image was kept.") from exc
    relative = "/images/" + target.relative_to(IMAGE_DIR).as_posix()
    if not track_asset:
        return relative
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import add_image

        add_image(relative, kind, len(content))
    else:
        def index_image(images):
            if isinstance(images, list):
                images.append(relative)
            else:
                if not isinstance(images, dict):
                    images = {"records": []}
                images.setdefault("records", []).append({"path": relative, "uploaded_at": now_iso(), "size": len(content)})
            return images
        update_json("images", index_image)
    return f"{relative}?v={int(time.time())}"


@app.post("/api/admin/upload-image")
async def upload_image(request: Request, file: UploadFile = File(...), kind: str = Form("product")) -> dict[str, str]:
    require_same_origin(request)
    require_admin(request)
    if kind not in ("product", "homepage"):
        raise HTTPException(400, "Choose a valid image location.")
    if kind == "homepage":
        with _hero_file_lock:
            current = read_json("settings")
            previous_path = str(current.get("hero_image", "")) if isinstance(current, dict) else ""
            path = await save_upload(file, HOMEPAGE_IMAGE_DIR, kind, track_asset=False, filename_prefix="hero")
            # Keep the active file and the new staged upload until the admin saves settings.
            cleanup_inactive_hero_files(previous_path, path)
            return {"url": f"{path}?v={int(time.time())}"}
    path = await save_upload(file, PRODUCT_IMAGE_DIR, kind)
    return {"url": path}


@app.get("/api/admin/settings")
def admin_settings(request: Request) -> dict[str, Any]:
    require_admin(request)
    return visible_store_settings(read_json("settings"))


@app.put("/api/admin/settings")
async def update_settings(request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    previous_settings = read_json("settings")
    previous_hero_paths = {
        str(previous_settings.get("hero_image", "")).split("?", 1)[0] if isinstance(previous_settings, dict) else "",
        str(visible_store_settings(previous_settings).get("hero_image", "")).split("?", 1)[0],
    }
    def apply(current):
        allowed = (set(current.keys()) | {"business_name", "whatsapp_number", "email", "business_hours", "address", "homepage_heading", "hero_description", "hero_image", "hero_cta_text", "hero_cta_url", "special_offers_enabled", "new_arrivals_enabled", "featured_products"}) - {"announcement", "promotional_heading"}
        updated = {**current}
        for key in allowed:
            if key in body:
                updated[key] = body[key]
        for key, limit in (("business_name", 120), ("whatsapp_number", 30), ("email", 254), ("business_hours", 200), ("address", 500), ("homepage_heading", 120), ("hero_description", 500), ("hero_cta_text", 40)):
            if key in updated:
                updated[key] = safe_text(updated[key], key.replace("_", " "), limit)
        if updated.get("email") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", updated["email"]):
            raise HTTPException(400, "Enter a valid contact email or leave it blank.")
        if "hero_image" in body:
            requested_hero = str(body["hero_image"]).split("?", 1)[0]
            if requested_hero in previous_hero_paths:
                if not valid_image_path(requested_hero):
                    raise HTTPException(400, "The current homepage image could not be found. Upload a replacement before saving.")
            elif not valid_hero_image_path(requested_hero):
                raise HTTPException(400, "Upload a valid new hero image before saving.")
        updated["hero_cta_url"] = "/shop.html"
        if "featured_products" in updated and not isinstance(updated["featured_products"], list):
            raise HTTPException(400, "Featured products must be a list.")
        current.clear()
        current.update(updated)
        return current
    with _hero_file_lock:
        update_json("settings", apply)
        current = read_json("settings")
        if "hero_image" in body:
            cleanup_inactive_hero_files(current.get("hero_image") if isinstance(current, dict) else None)
        return visible_store_settings(current)


@app.put("/api/admin/discounts")
async def update_discounts(request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    try:
        max_percent = Decimal(str(body.get("max_discount_percent", body.get("automatic_discount_percent", 20))))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(400, "Enter a valid maximum discount percentage.")
    if not max_percent.is_finite() or not Decimal(0) <= max_percent <= Decimal(100):
        raise HTTPException(400, "The maximum discount must be between 0 and 100%.")
    if max_percent != max_percent.quantize(Decimal("0.01")):
        raise HTTPException(400, "Use up to two decimal places for the maximum discount.")
    enabled_value = body.get("automatic_discount_enabled", max_percent > 0)
    if not isinstance(enabled_value, bool):
        raise HTTPException(400, "Automatic discount must be enabled or disabled.")
    enabled = enabled_value and max_percent > 0
    def apply(current):
        if not isinstance(current, dict):
            current = {}
        current["automatic_discount_enabled"] = enabled
        current["automatic_discount_percent"] = float(max_percent)
        current["max_discount_percent"] = float(max_percent)
        return current
    return update_json("discounts", apply)


@app.get("/api/admin/orders")
def admin_orders(request: Request) -> list[dict[str, Any]]:
    require_admin(request)
    data = read_json("orders")
    records = data.get("records", []) if isinstance(data, dict) else []
    return [{key: value for key, value in row.items() if key != "idempotency_key"} for row in records]


@app.get("/api/admin/orders/page")
def admin_orders_page(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=50),
    status: str = Query("", max_length=60),
) -> dict[str, Any]:
    require_admin(request)
    valid_statuses = {"Pending showroom confirmation", "Confirmed", "Processing", "Delivered", "Cancelled"}
    if status and status not in valid_statuses:
        raise HTTPException(400, "Choose a valid order status.")
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import list_orders_page

        result = list_orders_page(page, per_page, status)
        result["records"] = [{key: value for key, value in row.items() if key != "idempotency_key"} for row in result["records"]]
        return result
    data = read_json("orders")
    rows = data.get("records", []) if isinstance(data, dict) else []
    matching = [row for row in rows if not row.get("archived") and row.get("status") != "Archived"
                and (not status or row.get("status") == status)]
    start = (page - 1) * per_page
    records = [{key: value for key, value in row.items() if key != "idempotency_key"}
               for row in matching[start:start + per_page]]
    return {"records": records, "total": len(matching), "page": page, "per_page": per_page}


@app.get("/api/admin/enquiries")
def admin_enquiries(request: Request) -> list[dict[str, Any]]:
    require_admin(request)
    data = read_json("enquiries")
    return data.get("records", []) if isinstance(data, dict) else []


@app.get("/api/admin/enquiries/page")
def admin_enquiries_page(request: Request, page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=50), archived: bool | None = None, q: str = Query("", max_length=120), status: str = Query("", max_length=30), date_range: str = Query("", pattern="^(|7|30|older)$")) -> dict[str, Any]:
    require_admin(request)
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import list_enquiries_page

        return list_enquiries_page(page, per_page, archived=archived, q=q, status=status, date_range=date_range)
    data = read_json("enquiries")
    rows = data.get("records", []) if isinstance(data, dict) else []
    needle = q.strip().casefold()
    cutoff_days = {"7": 7, "30": 30}.get(date_range)
    matching = []
    for row in rows:
        if (archived is not None and bool(row.get("archived")) != archived) or (status and row.get("status", "New") != status):
            continue
        searchable = " ".join(str(row.get(key, "")) for key in ("name", "email", "phone", "subject", "message")).casefold()
        if needle and needle not in searchable:
            continue
        if date_range in ("7", "30", "older"):
            try:
                created = datetime.fromisoformat(str(row.get("created_at", "")).replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            age_days = (datetime.now(timezone.utc) - created).total_seconds() / 86400
            if cutoff_days and age_days > cutoff_days or date_range == "older" and age_days <= 30:
                continue
        matching.append(row)
    matching.sort(key=lambda row: str(row.get("created_at", "")), reverse=True)
    start = (page - 1) * per_page
    return {"records": matching[start:start + per_page], "total": len(matching), "page": page, "per_page": per_page}


@app.put("/api/admin/orders/{order_id}")
async def update_order(order_id: str, request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import get_order, update_order as update_database_order

        next_status = safe_text(body.get("status"), "Order status", 60, True)
        if next_status not in {"Pending showroom confirmation", "Confirmed", "Processing", "Delivered", "Cancelled"}:
            raise HTTPException(400, "Choose a valid order status.")
        current = get_order(order_id)
        if not current:
            raise HTTPException(404, "Order could not be found.")
        transitions = {
            "Pending showroom confirmation": {"Confirmed", "Cancelled"},
            "Confirmed": {"Processing", "Cancelled"},
            "Processing": {"Cancelled"},
            "Delivered": set(), "Cancelled": set(), "Archived": set(),
        }
        if next_status != current["status"] and next_status not in transitions.get(current["status"], set()):
            if next_status == "Delivered":
                raise HTTPException(409, "Update delivery status in the delivery section to mark an order delivered.")
            raise HTTPException(409, f"An order cannot move from {current['status']} to {next_status}.")
        if not update_database_order(order_id, next_status):
            raise HTTPException(404, "Order could not be found.")
        return {"id": order_id, "status": next_status}
    def apply(data):
        row = next((item for item in data.get("records", []) if item.get("id") == order_id), None)
        if not row:
            raise HTTPException(404, "Order could not be found.")
        row["status"] = safe_text(body.get("status"), "Order status", 60, True)
        return row
    return update_json("orders", apply)


@app.delete("/api/admin/orders/{order_id}")
def delete_order(order_id: str, request: Request) -> dict[str, bool]:
    require_same_origin(request)
    require_admin(request)
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import archive_order

        if not archive_order(order_id):
            raise HTTPException(404, "Order could not be found.")
        return {"ok": True, "archived": True}
    def apply(data):
        records = data.get("records", [])
        remaining = [row for row in records if row.get("id") != order_id]
        if len(remaining) == len(records):
            raise HTTPException(404, "Order could not be found.")
        data["records"] = remaining
        return {"ok": True}
    return update_json("orders", apply)


@app.put("/api/admin/enquiries/{enquiry_id}")
async def update_enquiry(enquiry_id: str, request: Request) -> dict[str, Any]:
    require_same_origin(request)
    require_admin(request)
    body = await request.json()
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import update_enquiry as update_database_enquiry

        action = body.get("action")
        if action == "archive":
            status_value, archived = None, True
        elif action == "restore":
            status_value, archived = None, False
        elif action in ("Pending", "Replied", "New"):
            status_value, archived = action, None
        else:
            raise HTTPException(400, "Choose a valid message action.")
        if not update_database_enquiry(enquiry_id, status=status_value, archived=archived):
            raise HTTPException(404, "Message could not be found.")
        return {"id": enquiry_id, "status": status_value or "New", "archived": bool(archived)}
    def apply(data):
        row = next((item for item in data.get("records", []) if item.get("id") == enquiry_id), None)
        if not row:
            raise HTTPException(404, "Message could not be found.")
        action = body.get("action")
        if action == "archive":
            row["archived"] = True
        elif action == "restore":
            row["archived"] = False
        elif action in ("Pending", "Replied", "New"):
            row["status"] = action
        else:
            raise HTTPException(400, "Choose a valid message action.")
        return row
    return update_json("enquiries", apply)


@app.delete("/api/admin/enquiries/{enquiry_id}")
def delete_enquiry(enquiry_id: str, request: Request) -> dict[str, bool]:
    require_same_origin(request)
    require_admin(request)
    if os.getenv("DATABASE_URL", "").strip():
        from database_store import update_enquiry as update_database_enquiry

        if not update_database_enquiry(enquiry_id, archived=True):
            raise HTTPException(404, "Message could not be found.")
        return {"ok": True, "archived": True}
    def apply(data):
        records = data.get("records", [])
        remaining = [row for row in records if row.get("id") != enquiry_id]
        if len(remaining) == len(records):
            raise HTTPException(404, "Message could not be found.")
        data["records"] = remaining
        return {"ok": True}
    return update_json("enquiries", apply)


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)


STATIC_FILES = {"robots.txt", "sitemap.xml", "favicon.ico"}
STATIC_DIRS = {"assets", "css", "images", "js"}
HTML_PAGES = {"index.html", "shop.html", "product.html", "cart.html", "checkout.html", "confirmation.html", "about.html", "contact.html", "admin.html", "admin-setup.html"}


def canonical_site_origin(request: Request) -> str:
    """Use the configured public origin in production and request origin in development."""
    configured = configured_public_site_url()
    if configured:
        return configured
    if PRODUCTION_MODE:
        raise HTTPException(503, "Set PUBLIC_SITE_URL to the confirmed production HTTPS domain.")
    return str(request.base_url).rstrip("/")


@app.get("/robots.txt", include_in_schema=False)
def robots_txt(request: Request) -> Response:
    origin = canonical_site_origin(request)
    content = "\n".join((
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin.html",
        "Disallow: /admin-setup.html",
        "Disallow: /api/admin/",
        f"Sitemap: {origin}/sitemap.xml",
        "",
    ))
    return Response(content, media_type="text/plain", headers={"Cache-Control": "public, max-age=300"})


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml(request: Request) -> Response:
    origin = canonical_site_origin(request)
    paths = ("/", "/shop.html", "/about.html", "/contact.html")
    locations = "".join(f"  <url><loc>{origin}{path}</loc></url>\n" for path in paths)
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{locations}</urlset>\n"
    )
    return Response(content, media_type="application/xml", headers={"Cache-Control": "public, max-age=300"})


@app.get("/{requested:path}")
def static_file(requested: str):
    requested = requested or "index.html"
    first = requested.split("/", 1)[0]
    if requested not in HTML_PAGES | STATIC_FILES and first not in STATIC_DIRS:
        raise HTTPException(404, "Not found.")
    if first == "images":
        target = (IMAGE_DIR / Path(*requested.split("/")[1:])).resolve()
        allowed_root = IMAGE_DIR.resolve()
    else:
        target = (ROOT / requested).resolve()
        allowed_root = ROOT
    try:
        target.relative_to(allowed_root)
    except ValueError:
        raise HTTPException(404, "Not found.")
    if not target.is_file():
        raise HTTPException(404, "Not found.")
    media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    headers = {}
    if requested in HTML_PAGES:
        # Always revalidate pages so deployments can publish updated asset URLs.
        headers["Cache-Control"] = "no-cache, must-revalidate"
    elif first in {"css", "js"}:
        # Keep browser caching, but require a fresh validator check after deploys.
        headers["Cache-Control"] = "public, max-age=0, must-revalidate"
    elif first == "images":
        # Image uploads use unique generated paths, so the selected hero can be cached safely.
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return FileResponse(target, media_type=media, headers=headers)


initialize_storage()
