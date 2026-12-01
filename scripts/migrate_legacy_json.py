"""Copy the existing private JSON store into PostgreSQL without changing sources.

Run once with --apply during a planned maintenance window after taking a backup.
The default command only prints file names, hashes, and record counts; it never
prints product, customer, order, enquiry, or credential contents.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT))

from database import DatabaseNotConfigured, get_engine, get_session_factory  # noqa: E402
from models import (  # noqa: E402
    AdminUser,
    BusinessSetting,
    Customer,
    FollowUp,
    ImageAsset,
    Lead,
    LeadActivity,
    LeadProductInterest,
    LegacyImportBatch,
    Product,
    ProductCategory,
    ProductImage,
    Quotation,
    QuotationItem,
    ShowroomVisit,
    ShowroomVisitProduct,
    StoreOrder,
    StoreOrderItem,
)


def source_dir() -> Path:
    data = os.getenv("DATA_DIR", "").strip()
    if data:
        return Path(data).expanduser().resolve()
    storage = os.getenv("STORAGE_DIR", "").strip() or os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    return (Path(storage).expanduser().resolve() / "json") if storage else ROOT / "json"


def read_sources() -> dict[str, tuple[bytes, Any]]:
    result: dict[str, tuple[bytes, Any]] = {}
    for filename in ("products.json", "orders.json", "enquiries.json", "settings.json", "discounts.json", "images.json", "admin.json"):
        path = source_dir() / filename
        if not path.is_file():
            continue
        raw = path.read_bytes()
        result[filename] = (raw, json.loads(raw.decode("utf-8")))
    return result


def products_from(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for key in ("value", "products"):
            if isinstance(value.get(key), list):
                return [row for row in value[key] if isinstance(row, dict)]
    return []


def records_from(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        return [row for row in value["records"] if isinstance(row, dict)]
    return []


def report(sources: dict[str, tuple[bytes, Any]]) -> None:
    print(f"Legacy data directory: {source_dir()}")
    for filename, (raw, value) in sorted(sources.items()):
        if filename == "products.json":
            count = len(products_from(value))
        elif filename in {"orders.json", "enquiries.json", "images.json"}:
            count = len(records_from(value))
        elif filename == "admin.json":
            count = int(isinstance(value, dict) and bool(value.get("initialized")))
        elif isinstance(value, dict):
            count = len(value)
        else:
            count = 0
        digest = hashlib.sha256(raw).hexdigest()
        print(f"  {filename}: {count} top-level records; sha256 {digest}")
    if not sources:
        print("  No legacy JSON files found.")


def as_decimal(value: Any, *, paise: bool = False) -> Decimal:
    try:
        amount = Decimal(str(value or 0))
    except Exception:
        amount = Decimal(0)
    if paise:
        amount /= Decimal(100)
    return max(Decimal(0), amount).quantize(Decimal("0.01"))


def as_datetime(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def phone_parts(value: Any) -> tuple[str, str]:
    phone = str(value or "").strip()
    return phone, re.sub(r"\D", "", phone)


def stable_id(kind: str, source_id: Any) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"on-by-incense:{kind}:{source_id}")


def import_rows(session, sources: dict[str, tuple[bytes, Any]]) -> dict[str, int]:
    counts = {"products": 0, "categories": 0, "customers": 0, "orders": 0, "enquiries": 0, "settings": 0, "admins": 0}
    data = {name: value for name, (_raw, value) in sources.items()}
    customers_by_phone: dict[str, Customer] = {}
    products_by_id: dict[int, Product] = {}
    category_by_name: dict[str, ProductCategory] = {}

    for row in products_from(data.get("products.json")):
        name = str(row.get("name", "Furniture item"))[:160].strip() or "Furniture item"
        raw_category = str(row.get("category", "Furniture"))[:100].strip() or "Furniture"
        key = raw_category.casefold()
        category = category_by_name.get(key)
        if category is None:
            slug = re.sub(r"[^a-z0-9]+", "-", raw_category.lower()).strip("-") or "furniture"
            category = session.scalar(select(ProductCategory).where(ProductCategory.slug == slug))
            if category is None:
                category = ProductCategory(name=raw_category, slug=slug, active=True)
                session.add(category)
                session.flush()
                counts["categories"] += 1
            category_by_name[key] = category
        try:
            product_id = int(row["id"])
        except (ValueError, TypeError, KeyError):
            product_id = None
        product = Product(
            id=product_id, name=name, slug=str(row.get("slug") or f"legacy-{product_id or uuid.uuid4().hex[:10]}")[:180],
            sku=(str(row.get("sku", "")).strip()[:80] or None), category_id=category.id,
            description=str(row.get("description", ""))[:20000], price=as_decimal(row.get("price_paise"), paise=True),
            dimensions=str(row.get("dimensions", ""))[:180], materials=str(row.get("materials", ""))[:500],
            sale_price=as_decimal(row["sale_price_paise"], paise=True) if row.get("sale_price_paise") else None,
            sale_active=bool(row.get("sale_active")), sale_start_at=as_datetime(row["sale_start_at"]) if row.get("sale_start_at") else None,
            sale_end_at=as_datetime(row["sale_end_at"]) if row.get("sale_end_at") else None,
            sale_stack_discounts=bool(row.get("sale_stack_discounts")), stock_quantity=row.get("stock_quantity"),
            in_stock=bool(row.get("in_stock", True)), availability_confirmed=bool(row.get("availability_confirmed", True)),
            featured=bool(row.get("featured")), bestseller=bool(row.get("bestseller")),
            new_arrival=bool(row.get("new_arrival")), discount_eligible=bool(row.get("discount_eligible", True)),
            active=bool(row.get("active", True)), is_demo=bool(row.get("is_demo", False)),
            demo_approved=bool(row.get("demo_approved", False)), created_at=as_datetime(row.get("created_at")),
            updated_at=as_datetime(row.get("updated_at")),
        )
        session.add(product)
        session.flush()
        products_by_id[product.id] = product
        for position, image in enumerate(row.get("images", []) if isinstance(row.get("images"), list) else []):
            if isinstance(image, str) and image.strip():
                session.add(ProductImage(product_id=product.id, storage_path=image[:2048], position=position))
        counts["products"] += 1

    def get_or_create_customer(name: str, phone_value: Any, email: str = "", address: str = "", city: str = "") -> Customer | None:
        phone, normalized = phone_parts(phone_value)
        if not normalized:
            return None
        customer = customers_by_phone.get(normalized)
        if customer is None:
            customer = session.scalar(select(Customer).where(Customer.phone_normalized == normalized))
        if customer is None:
            customer = Customer(name=name[:120] or "Customer", phone=phone[:40], phone_normalized=normalized[:20],
                                email=email[:254], address=address[:500], city=city[:120], notes="", status="Active")
            session.add(customer)
            session.flush()
            counts["customers"] += 1
        customers_by_phone[normalized] = customer
        return customer

    for raw_order in records_from(data.get("orders.json")):
        order_id = str(raw_order.get("id") or uuid.uuid4().hex[:12]).upper()[:32]
        name = str(raw_order.get("customer_name", "Customer"))[:120]
        phone, _normalized = phone_parts(raw_order.get("phone"))
        lines = raw_order.get("lines", []) if isinstance(raw_order.get("lines"), list) else []
        customer = get_or_create_customer(name, phone, address=str(raw_order.get("address", "")), city=str(raw_order.get("city", "")))
        order = StoreOrder(
            id=order_id, idempotency_key=str(raw_order.get("idempotency_key") or uuid.uuid5(uuid.NAMESPACE_URL, f"legacy-order:{order_id}")),
            customer_id=customer.id if customer else None, customer_name=name, phone=phone[:40],
            house=str(raw_order.get("house", ""))[:180], street=str(raw_order.get("street", ""))[:300],
            landmark=str(raw_order.get("landmark", ""))[:180], city=str(raw_order.get("city", ""))[:120],
            state=str(raw_order.get("state", ""))[:120], pincode=str(raw_order.get("pincode", ""))[:6],
            address=str(raw_order.get("address", ""))[:1200], delivery_notes=str(raw_order.get("delivery_notes", ""))[:1000],
            status=str(raw_order.get("status", "Pending showroom confirmation"))[:60],
            payment_status=str(raw_order.get("payment_status", "Unpaid"))[:30],
            subtotal=as_decimal(raw_order.get("subtotal_paise", 0), paise=True),
            eligible_subtotal=as_decimal(raw_order.get("eligible_subtotal_paise", raw_order.get("subtotal_paise", 0)), paise=True),
            discount_percent=as_decimal(raw_order.get("discount_percent", 0)),
            discount_amount=as_decimal(raw_order.get("discount_paise", 0), paise=True),
            delivery_charges=as_decimal(raw_order.get("delivery_charges_paise"), paise=True) if raw_order.get("delivery_charges_paise") is not None else None,
            delivery_note=str(raw_order.get("delivery_note", ""))[:500],
            whatsapp_number_used=str(raw_order.get("whatsapp_number_used", ""))[:30],
            total=as_decimal(raw_order.get("total_paise", 0), paise=True), created_at=as_datetime(raw_order.get("created_at")),
        )
        session.add(order)
        for line in lines:
            if not isinstance(line, dict):
                continue
            try:
                product_id = int(line.get("product_id"))
            except (ValueError, TypeError):
                product_id = None
            product = products_by_id.get(product_id) if product_id is not None else None
            quantity = max(1, min(999, int(line.get("quantity", 1))))
            price = as_decimal(line.get("price_paise", 0), paise=True)
            total = as_decimal(line.get("line_total_paise", int(price * 100) * quantity), paise=True)
            discount = as_decimal(line.get("discount_paise", 0), paise=True)
            after_discount = as_decimal(line.get("total_after_discount_paise", max(0, int(total * 100) - int(discount * 100))), paise=True)
            order.items.append(StoreOrderItem(
                product_id=product.id if product else None, product_name_snapshot=str(line.get("name", "Furniture"))[:160],
                slug_snapshot=str(line.get("slug", ""))[:180], sku_snapshot=str(product.sku or "") if product else "",
                image_snapshot=str(line.get("image", ""))[:2048], options_snapshot=str(line.get("options", ""))[:1000],
                on_sale_snapshot=bool(line.get("on_sale")), discount_eligible_snapshot=bool(line.get("discount_eligible")), quantity=quantity,
                unit_price=price, line_total=total, discount_amount=discount, total_after_discount=after_discount,
            ))
        counts["orders"] += 1

    for raw_enquiry in records_from(data.get("enquiries.json")):
        source_id = str(raw_enquiry.get("id") or uuid.uuid4().hex)
        name = str(raw_enquiry.get("name", "Customer"))[:120]
        phone, normalized = phone_parts(raw_enquiry.get("phone"))
        customer = customers_by_phone.get(normalized) if normalized else None
        if customer is None and normalized:
            customer = session.scalar(select(Customer).where(Customer.phone_normalized == normalized))
        original_status = str(raw_enquiry.get("status", "New"))
        lead = Lead(
            id=stable_id("enquiry", source_id), customer_id=customer.id if customer else None,
            name=name, phone=phone[:40], email=str(raw_enquiry.get("email", ""))[:254],
            subject=str(raw_enquiry.get("subject", ""))[:160], message=str(raw_enquiry.get("message", ""))[:5000],
            source="Website", status="Contacted" if original_status == "Replied" else "New",
            notes=f"Imported enquiry status: {original_status}"[:3000],
            archived_at=as_datetime(raw_enquiry.get("created_at")) if raw_enquiry.get("archived") else None,
            created_at=as_datetime(raw_enquiry.get("created_at")),
            updated_at=as_datetime(raw_enquiry.get("created_at")),
        )
        session.add(lead)
        counts["enquiries"] += 1

    for filename, prefix in (("settings.json", "store_setting:"), ("discounts.json", "discount_setting:"), ("images.json", "legacy_image_index:")):
        value = data.get(filename)
        if isinstance(value, dict):
            values = value.items()
        else:
            values = [("data", value)] if value is not None else []
        for key, item in values:
            session.add(BusinessSetting(key=(prefix + str(key))[:80], value=json.dumps(item, ensure_ascii=False, separators=(",", ":"))))
            counts["settings"] += 1

    admin = data.get("admin.json")
    existing_admin = session.scalar(select(AdminUser.id).limit(1))
    if isinstance(admin, dict) and admin.get("initialized") and existing_admin is None:
        session.add(AdminUser(
            username="owner", password_hash=str(admin.get("password_hash", "")),
            recovery_hash=str(admin.get("recovery_hash", "")),
            master_password_hash=str(admin.get("master_password_hash", admin.get("recovery_hash", ""))),
            active=True,
        ))
        counts["admins"] += 1
    return counts


def apply(sources: dict[str, tuple[bytes, Any]]) -> None:
    if not sources:
        print("Nothing to import.")
        return
    engine = get_engine()
    with engine.connect() as connection:
        try:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        except Exception as exc:
            raise SystemExit("Run `alembic upgrade head` before importing legacy data.") from exc
    from database import CURRENT_SCHEMA_REVISION

    if revision != CURRENT_SCHEMA_REVISION:
        raise SystemExit(f"Expected schema revision {CURRENT_SCHEMA_REVISION}; database is at {revision}.")

    factory = get_session_factory()
    with factory.begin() as session:
        completed = {row.source_name: row.sha256 for row in session.scalars(select(LegacyImportBatch)).all()}
        pending = []
        for filename, (raw, _value) in sorted(sources.items()):
            digest = hashlib.sha256(raw).hexdigest()
            if completed.get(filename) == digest:
                print(f"Already imported unchanged source: {filename}")
                continue
            if filename in completed:
                raise SystemExit(f"{filename} changed since its prior import. Stop and plan a reviewed merge; no files were changed.")
            pending.append((filename, digest))
        if not pending:
            print("All source files were already imported.")
            return
        # Existing admin access is preserved; every other business table must
        # be empty so the legacy import cannot collide with live records.
        business_tables = (
            Product, ProductCategory, ProductImage, ImageAsset, Customer,
            Quotation, QuotationItem, Lead, LeadProductInterest,
            ShowroomVisit, ShowroomVisitProduct, FollowUp, LeadActivity,
            BusinessSetting, StoreOrder, StoreOrderItem,
        )
        existing = {model.__tablename__: (session.scalar(select(func.count()).select_from(model)) or 0) for model in business_tables}
        if any(existing.values()):
            raise SystemExit("The PostgreSQL business tables already contain records and no matching import marker exists. No data was changed.")
        preserve_existing_admin = session.scalar(select(AdminUser.id).limit(1)) is not None
        counts = import_rows(session, sources)
        for filename, digest in pending:
            session.add(LegacyImportBatch(source_name=filename, sha256=digest, imported_counts=json.dumps(counts, sort_keys=True)))

    with engine.begin() as connection:
        connection.execute(text("SELECT setval(pg_get_serial_sequence('products','id'), GREATEST(COALESCE((SELECT MAX(id) FROM products), 1), 1), true)"))
    print("Import completed in one PostgreSQL transaction. Source JSON files were left unchanged.")
    if preserve_existing_admin:
        print("Existing PostgreSQL admin account was preserved; legacy admin credentials were not imported.")
    print("Imported record counts:")
    for key, value in counts.items():
        print(f"  {key}: {value}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="copy data into an empty migrated PostgreSQL database")
    args = parser.parse_args()
    try:
        sources = read_sources()
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not safely read legacy JSON: {exc}") from exc
    report(sources)
    if not args.apply:
        print("Dry run only. Back up the JSON directory, stop the app, then pass --apply to copy data.")
        return
    try:
        apply(sources)
    except DatabaseNotConfigured as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
