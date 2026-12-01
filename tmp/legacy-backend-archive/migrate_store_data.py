"""Safely import a Supabase SQL JSON export into the local JSON store."""
import argparse
import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import server


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export_file", type=Path, help="Private JSON export file made from the old database")
    parser.add_argument("--apply", action="store_true", help="Write the imported data after previewing it")
    return parser.parse_args()


def rows(value, label):
    if not isinstance(value, list):
        raise ValueError(f"Export field {label!r} must be a JSON array.")
    if any(not isinstance(row, dict) for row in value):
        raise ValueError(f"Every row in {label!r} must be a JSON object.")
    return value


def settings_map(source):
    if isinstance(source, dict):
        return dict(source)
    result = {}
    for row in rows(source, "site_settings"):
        key = row.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError("Each store setting must have a key.")
        result[key] = row.get("value")
    return result


def bool_value(value, fallback=False):
    if value is None: return fallback
    if isinstance(value, str): return value.strip().lower() in {"true", "t", "1", "yes"}
    return bool(value)


def copy_public_storage_image(url, copied):
    if not isinstance(url, str) or not url:
        raise ValueError("A product image URL is empty or invalid.")
    if url.startswith(("/assets/", "/uploads/")):
        return url
    if not url.startswith("https://") or "/storage/v1/object/" not in url:
        return url
    if url in copied: return copied[url]
    request = urllib.request.Request(url, headers={"User-Agent": "ON-BY-INCENSE-DATA-MIGRATION/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            content_type = response.headers.get_content_type()
            if content_type not in {"image/jpeg", "image/png", "image/webp"}:
                raise ValueError(f"Storage returned unsupported image type {content_type} for {url}.")
            payload = response.read(50 * 1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError) as error:
        raise ValueError(f"Could not download an existing product photo: {url}") from error
    if len(payload) > 50 * 1024 * 1024:
        raise ValueError(f"An existing product photo is larger than 50 MB: {url}")
    if not server.image_signature(payload[:16]):
        raise ValueError(f"The downloaded image failed its file signature check: {url}")
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]
    filename = f"migrated-{hashlib.sha256(url.encode()).hexdigest()[:24]}{ext}"
    server.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = server.UPLOAD_DIR / filename
    if not target.exists():
        fd, temp_path = tempfile.mkstemp(prefix=".migration-", suffix=ext, dir=server.UPLOAD_DIR)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload); stream.flush(); os.fsync(stream.fileno())
            os.replace(temp_path, target)
        finally:
            if os.path.exists(temp_path): os.unlink(temp_path)
    copied[url] = f"/uploads/{filename}"
    return copied[url]


def normalize_product(row, index, copied, apply):
    product = dict(row)
    product["id"] = int(product["id"])
    product["slug"] = str(product.get("slug") or server.product_slug(product.get("name")))
    product["name"] = str(product.get("name") or "").strip()
    product["category"] = str(product.get("category") or "Other Furniture").strip()
    product["price_paise"] = int(product.get("price_paise") or 0)
    product["sale_price_paise"] = int(product["sale_price_paise"]) if product.get("sale_price_paise") not in (None, "") else None
    for key, fallback in (("sale_active", False), ("sale_stack_discounts", False), ("in_stock", True),
                          ("availability_confirmed", False), ("featured", False), ("bestseller", False),
                          ("new_arrival", False), ("discount_eligible", True), ("active", True),
                          ("is_demo", False), ("demo_approved", True)):
        product[key] = bool_value(product.get(key), fallback)
    product["stock_quantity"] = int(product["stock_quantity"]) if product.get("stock_quantity") not in (None, "") else None
    images = product.get("images", [])
    if not isinstance(images, list):
        raise ValueError(f"Product row {index} has an images value that is not a JSON array.")
    product["images"] = [copy_public_storage_image(url, copied) if apply else url for url in images]
    product.setdefault("description", "")
    product.setdefault("created_at", "")
    if not product["name"] or product["price_paise"] < 0:
        raise ValueError(f"Product row {index} has an invalid name or price.")
    return product


def main():
    args = parse_args()
    server.ensure_storage()
    source = json.loads(args.export_file.read_text(encoding="utf-8"))
    if not isinstance(source, dict): raise ValueError("The export root must be a JSON object.")
    products = rows(source.get("products"), "products")
    orders = rows(source.get("orders"), "orders")
    enquiries = rows(source.get("inquiries", source.get("enquiries", [])), "inquiries")
    settings = settings_map(source.get("site_settings", source.get("settings", {})))
    products = [normalize_product(row, index, {}, False) for index, row in enumerate(products, 1)]
    seen_ids, seen_slugs = set(), set()
    for product in products:
        if product["id"] in seen_ids or product["slug"] in seen_slugs: raise ValueError("The export has duplicate product IDs or slugs.")
        seen_ids.add(product["id"]); seen_slugs.add(product["slug"])
    for order in orders:
        if not order.get("order_ref"): raise ValueError("An order is missing its order_ref.")
        order["lines"] = order.get("lines", order.get("lines_json", []))
        if isinstance(order["lines"], str): order["lines"] = json.loads(order["lines"])
        if not isinstance(order["lines"], list): raise ValueError(f"Order {order['order_ref']} has invalid line items.")
    for enquiry in enquiries:
        enquiry.setdefault("status", "New"); enquiry.setdefault("archived_at", None)
    discounts = dict(server.DEFAULT_DISCOUNTS)
    for key in ("tiers", "max_discount_percent", "min_eligible_price_paise", "max_discount_paise", "discounts_enabled", "free_delivery_enabled"):
        if key in settings: discounts[key] = settings.pop(key)
    # The latest owner instruction sets this starter/demo showroom destination.
    settings["whatsapp_number"] = "919801520589"
    settings.setdefault("phone", "+91 98015 20589")
    print(f"Export preview: {len(products)} products, {len(orders)} orders, {len(enquiries)} enquiries, {len(settings)} settings.")
    if not args.apply:
        print("No data was changed. Review the counts, then rerun with --apply to import and back up current JSON files.")
        return
    copied = {}
    products = [normalize_product(row, index, copied, True) for index, row in enumerate(products, 1)]
    if isinstance(settings.get("hero_image"), str):
        settings["hero_image"] = copy_public_storage_image(settings["hero_image"], copied)
    targets = {"products": products, "orders": orders, "enquiries": enquiries,
               "settings": {**server.DEFAULT_SETTINGS, **settings}, "discounts": discounts}
    with server.data_lock():
        for name, data in targets.items(): server._write_unlocked(name, data, backup=True)
    print("Import complete. Existing JSON files were backed up with a .bak suffix.")
    print(f"Migrated {len(copied)} public product images into {server.UPLOAD_DIR}.")


if __name__ == "__main__":
    main()
