"""Compatibility adapters between the existing storefront payloads and PostgreSQL."""

from __future__ import annotations

import json
import hashlib
import hmac
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterator

from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from database import DatabaseNotConfigured, database_error_message, get_engine, get_session_factory, log_database_error
from models import (
    AdminUser,
    BusinessSetting,
    ImageAsset,
    Lead,
    Product,
    ProductCategory,
    ProductImage,
    StoreOrder,
    StoreOrderItem,
)


PREFIXES = {"settings": "store_setting:", "discounts": "discount_setting:"}
ADMIN_SETUP_CHALLENGE_KEY = "admin_setup:challenge"
ADMIN_SETUP_LOCK_ID = 618274901
ADMIN_SETUP_TTL_SECONDS = 24 * 60 * 60


class AdminSetupCodeInvalid(Exception):
    pass


class AdminSetupCodeExpired(Exception):
    pass


class AdminSetupAlreadyCompleted(Exception):
    pass


def _lock_admin_setup(session: Session) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": ADMIN_SETUP_LOCK_ID})


def ensure_admin_setup_challenge(code: str, now: datetime | None = None) -> dict[str, Any]:
    """Persist a hash of the configured setup code so every app process shares it."""
    from models import AdminUser

    code = code.strip()
    if len(code) < 32:
        raise RuntimeError("INITIAL_ADMIN_SETUP_CODE must contain at least 32 characters.")
    code_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
    current_time = now or datetime.now(timezone.utc)
    with session_scope() as session:
        _lock_admin_setup(session)
        if session.scalar(select(AdminUser.id).where(AdminUser.active.is_(True)).limit(1)):
            return {"initialized": True, "code": None, "expires_at": None}
        row = session.get(BusinessSetting, ADMIN_SETUP_CHALLENGE_KEY)
        try:
            payload = json.loads(row.value) if row else {}
            expires_at = datetime.fromisoformat(payload.get("expires_at", ""))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError, json.JSONDecodeError):
            payload, expires_at = {}, current_time
        if hmac.compare_digest(str(payload.get("code_hash", "")), code_hash):
            # A restart must not extend an expired setup window. Rotating the
            # configured code explicitly starts a new 24-hour window.
            return {"initialized": False, "expires_at": expires_at}
        expires_at = current_time + timedelta(seconds=ADMIN_SETUP_TTL_SECONDS)
        encoded = json.dumps({
            "code_hash": code_hash,
            "expires_at": expires_at.isoformat(),
        }, separators=(",", ":"))
        if row is None:
            session.add(BusinessSetting(key=ADMIN_SETUP_CHALLENGE_KEY, value=encoded))
        else:
            row.value = encoded
        return {"initialized": False, "expires_at": expires_at}


def complete_admin_setup(code: str, password_hash: str, master_password_hash: str,
                         recovery_hash: str, now: datetime | None = None) -> None:
    """Validate and consume the shared one-time code while creating the admin atomically."""
    from models import AdminUser

    current_time = now or datetime.now(timezone.utc)
    supplied_hash = hashlib.sha256(code.strip().encode("utf-8")).hexdigest()
    with session_scope() as session:
        _lock_admin_setup(session)
        if session.scalar(select(AdminUser.id).where(AdminUser.active.is_(True)).limit(1)):
            raise AdminSetupAlreadyCompleted
        row = session.get(BusinessSetting, ADMIN_SETUP_CHALLENGE_KEY)
        if row is None:
            raise AdminSetupCodeExpired
        try:
            payload = json.loads(row.value)
            expires_at = datetime.fromisoformat(payload.get("expires_at", ""))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            expected_hash = str(payload.get("code_hash", ""))
        except (TypeError, ValueError, json.JSONDecodeError):
            raise AdminSetupCodeExpired
        if expires_at <= current_time:
            raise AdminSetupCodeExpired
        if not expected_hash or not hmac.compare_digest(supplied_hash, expected_hash):
            raise AdminSetupCodeInvalid
        session.add(AdminUser(
            username="owner", password_hash=password_hash,
            recovery_hash=recovery_hash, master_password_hash=master_password_hash,
        ))
        session.delete(row)


def configured() -> bool:
    return bool(os.getenv("DATABASE_URL", "").strip())


@contextmanager
def session_scope() -> Iterator[Session]:
    session: Session | None = None
    try:
        session = get_session_factory()()
        yield session
        session.commit()
    except DatabaseNotConfigured as exc:
        raise HTTPException(503, str(exc)) from exc
    except IntegrityError as exc:
        if session is not None:
            session.rollback()
        raise HTTPException(409, "A matching record already exists or conflicts with saved business data.") from exc
    except SQLAlchemyError as exc:
        if session is not None:
            try:
                session.rollback()
            except SQLAlchemyError:
                pass
        log_database_error(exc)
        raise HTTPException(503, database_error_message(exc)) from exc
    except Exception:
        if session is not None:
            session.rollback()
        raise
    finally:
        if session is not None:
            session.close()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _datetime(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return datetime.now(timezone.utc)


def _category(session: Session, name: str) -> ProductCategory:
    display_name = str(name or "Furniture").strip()[:100] or "Furniture"
    slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", display_name.casefold())).strip("-") or "furniture"
    row = session.scalar(select(ProductCategory).where(ProductCategory.slug == slug))
    if row is None:
        row = ProductCategory(name=display_name, slug=slug, active=True)
        session.add(row)
        session.flush()
    return row


def _product_payload(row: Product, admin: bool = False) -> dict[str, Any]:
    data = {
        "id": row.id, "slug": row.slug, "name": row.name,
        "sku": row.sku or "", "category": row.category.name if row.category else "Furniture",
        "category_active": row.category.active if row.category else True,
        "description": row.description, "dimensions": row.dimensions, "materials": row.materials,
        "price_paise": int(row.price * 100),
        "sale_price_paise": int(row.sale_price * 100) if row.sale_price is not None else None,
        "sale_active": row.sale_active, "sale_start_at": _iso(row.sale_start_at), "sale_end_at": _iso(row.sale_end_at),
        "sale_stack_discounts": row.sale_stack_discounts,
        "images": [image.storage_path for image in row.images],
        "in_stock": row.in_stock, "availability_confirmed": row.availability_confirmed,
        "stock_quantity": row.stock_quantity, "featured": row.featured, "bestseller": row.bestseller,
        "new_arrival": row.new_arrival, "discount_eligible": row.discount_eligible,
        "active": row.active, "is_demo": row.is_demo, "demo_approved": row.demo_approved,
        "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
    }
    if admin:
        data["cost_price_paise"] = int(row.cost_price * 100) if row.cost_price is not None else None
    return data


def products(admin: bool = False) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(
            select(Product).options(selectinload(Product.category), selectinload(Product.images))
            .where(Product.archived_at.is_(None)).order_by(Product.id.desc())
        ).unique().all()
        return [_product_payload(row, admin=admin) for row in rows]


def products_page(page: int, per_page: int, *, q: str = "", category: str = "", status: str = "") -> dict[str, Any]:
    from sqlalchemy import and_

    query = select(Product).join(Product.category, isouter=True).where(Product.archived_at.is_(None))
    needle = q.strip()
    if needle:
        pattern = f"%{needle}%"
        query = query.where(or_(Product.name.ilike(pattern), Product.sku.ilike(pattern),
                                Product.slug.ilike(pattern), ProductCategory.name.ilike(pattern)))
    if category:
        query = query.where(ProductCategory.name == category)
    if status == "active":
        query = query.where(Product.active.is_(True))
    elif status == "inactive":
        query = query.where(Product.active.is_(False))
    elif status in {"available", "unavailable"}:
        available = and_(Product.availability_confirmed.is_(True), Product.in_stock.is_(True),
                         or_(Product.stock_quantity.is_(None), Product.stock_quantity > 0))
        query = query.where(available if status == "available" else ~available)
    elif status == "sale":
        now = datetime.now(timezone.utc)
        query = query.where(Product.sale_active.is_(True), Product.sale_price.is_not(None),
                            Product.sale_price > 0, Product.sale_price < Product.price,
                            or_(Product.sale_start_at.is_(None), Product.sale_start_at <= now),
                            or_(Product.sale_end_at.is_(None), Product.sale_end_at > now))
    with session_scope() as session:
        total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
        rows = session.scalars(query.options(selectinload(Product.category), selectinload(Product.images))
                               .order_by(Product.id.desc())
                               .offset((page - 1) * per_page).limit(per_page)).unique().all()
        return {"records": [_product_payload(row, admin=True) for row in rows],
                "total": total, "page": page, "per_page": per_page}


def save_product(payload: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as session:
        # Resolve the category first: creating it may flush the session, so a
        # new Product must not be pending with required fields still unset.
        category = _category(session, payload.get("category", "Furniture"))
        product = session.get(Product, int(payload["id"]))
        if product is None:
            product = Product(id=int(payload["id"]))
            session.add(product)
        product.name = payload["name"]
        product.slug = payload["slug"]
        product.sku = str(payload.get("sku", "")).strip()[:80] or None
        product.category_id = category.id
        product.description = payload.get("description", "")
        product.dimensions = payload.get("dimensions", "")
        product.materials = payload.get("materials", "")
        product.price = (Decimal(int(payload["price_paise"])) / 100).quantize(Decimal("0.01"))
        cost = payload.get("cost_price_paise")
        product.cost_price = (Decimal(int(cost)) / 100).quantize(Decimal("0.01")) if cost not in (None, "") else None
        sale = payload.get("sale_price_paise")
        product.sale_price = (Decimal(int(sale)) / 100).quantize(Decimal("0.01")) if sale not in (None, "") else None
        product.sale_active = bool(payload.get("sale_active"))
        product.sale_start_at = _datetime(payload["sale_start_at"]) if payload.get("sale_start_at") else None
        product.sale_end_at = _datetime(payload["sale_end_at"]) if payload.get("sale_end_at") else None
        product.sale_stack_discounts = bool(payload.get("sale_stack_discounts"))
        product.stock_quantity = payload.get("stock_quantity")
        product.in_stock = bool(payload.get("in_stock", True))
        product.availability_confirmed = bool(payload.get("availability_confirmed", True))
        product.featured = bool(payload.get("featured"))
        product.bestseller = bool(payload.get("bestseller"))
        product.new_arrival = bool(payload.get("new_arrival"))
        product.discount_eligible = bool(payload.get("discount_eligible", True))
        product.active = bool(payload.get("active", True))
        product.is_demo = bool(payload.get("is_demo", False))
        product.demo_approved = bool(payload.get("demo_approved", False))
        product.updated_at = datetime.now(timezone.utc)
        requested_images = [str(path) for path in payload.get("images", [])]
        current_images = [image.storage_path for image in product.images]
        if current_images != requested_images:
            if not product.images:
                session.flush()
            product.images.clear()
            # Delete old (product_id, position) rows before inserting their
            # replacements; the database enforces uniqueness on that pair.
            session.flush()
            for position, path in enumerate(requested_images):
                product.images.append(ProductImage(storage_path=path, position=position))
        session.flush()
        session.refresh(product)
        session.refresh(product.category)
        return _product_payload(product, admin=True)


def archive_product(product_id: int) -> bool:
    with session_scope() as session:
        row = session.get(Product, product_id)
        if row is None or row.archived_at is not None:
            return False
        row.active = False
        row.archived_at = datetime.now(timezone.utc)
        return True


def allocate_product_id() -> int:
    # Sequence allocation is atomic in PostgreSQL, so concurrent product
    # creations receive distinct IDs. Reuse the app's cached engine and close
    # the checkout promptly after reading the sequence value.
    with get_engine().connect() as connection:
        return int(connection.execute(text("SELECT nextval(pg_get_serial_sequence('products','id'))")).scalar_one())


def read_setting_group(name: str) -> dict[str, Any]:
    prefix = PREFIXES[name]
    result: dict[str, Any] = {}
    with session_scope() as session:
        rows = session.scalars(select(BusinessSetting).where(BusinessSetting.key.like(prefix + "%"))).all()
        for row in rows:
            try:
                result[row.key[len(prefix):]] = json.loads(row.value)
            except json.JSONDecodeError:
                result[row.key[len(prefix):]] = row.value
    return result


def write_setting_group(name: str, values: dict[str, Any]) -> dict[str, Any]:
    prefix = PREFIXES[name]
    with session_scope() as session:
        for key, value in values.items():
            setting_key = (prefix + str(key))[:80]
            row = session.get(BusinessSetting, setting_key)
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if row is None:
                session.add(BusinessSetting(key=setting_key, value=encoded))
            else:
                row.value = encoded
    return values


def update_setting_group(name: str, update) -> Any:
    """Read, change, and save one setting group inside a single transaction."""
    prefix = PREFIXES[name]
    with session_scope() as session:
        rows = session.scalars(select(BusinessSetting).where(BusinessSetting.key.like(prefix + "%")).with_for_update()).all()
        values: dict[str, Any] = {}
        for row in rows:
            try:
                values[row.key[len(prefix):]] = json.loads(row.value)
            except json.JSONDecodeError:
                values[row.key[len(prefix):]] = row.value
        result = update(values)
        for key, value in values.items():
            setting_key = (prefix + str(key))[:80]
            row = session.get(BusinessSetting, setting_key)
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if row is None:
                session.add(BusinessSetting(key=setting_key, value=encoded))
            else:
                row.value = encoded
        return result


def admin_data() -> dict[str, Any]:
    with session_scope() as session:
        row = session.scalar(select(AdminUser).where(AdminUser.active.is_(True)).order_by(AdminUser.created_at).limit(1))
        if row is None:
            return {"initialized": False, "password_hash": "", "recovery_hash": "", "master_password_hash": ""}
        return {"initialized": True, "password_hash": row.password_hash, "recovery_hash": row.recovery_hash,
                "master_password_hash": row.master_password_hash, "user_id": str(row.id),
                "environment_reset_applied": row.environment_reset_applied}


def write_admin_data(data: dict[str, Any]) -> None:
    with session_scope() as session:
        row = session.scalar(select(AdminUser).where(AdminUser.active.is_(True)).order_by(AdminUser.created_at).limit(1))
        if not data.get("initialized"):
            if row:
                row.active = False
            return
        if row is None:
            row = AdminUser(username="owner", password_hash=str(data.get("password_hash", "")))
            session.add(row)
        row.password_hash = str(data.get("password_hash", row.password_hash))
        row.recovery_hash = str(data.get("recovery_hash", row.recovery_hash))
        row.master_password_hash = str(data.get("master_password_hash", row.master_password_hash))
        row.environment_reset_applied = bool(data.get("environment_reset_applied", row.environment_reset_applied))
        challenge = session.get(BusinessSetting, ADMIN_SETUP_CHALLENGE_KEY)
        if challenge is not None:
            session.delete(challenge)


def create_session(token_hash: str, user_id: Any, expires_at: datetime) -> None:
    from models import AdminSession

    with session_scope() as session:
        session.add(AdminSession(token_hash=token_hash, admin_user_id=user_id, expires_at=expires_at))


def valid_session(token_hash: str) -> bool:
    from models import AdminSession

    with session_scope() as session:
        row = session.get(AdminSession, token_hash)
        if row is None:
            return False
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            return False
        user = session.get(AdminUser, row.admin_user_id)
        return bool(user and user.active)


def delete_session(token_hash: str) -> None:
    from models import AdminSession

    with session_scope() as session:
        row = session.get(AdminSession, token_hash)
        if row:
            session.delete(row)


def clear_sessions() -> None:
    from models import AdminSession

    with session_scope() as session:
        session.query(AdminSession).delete(synchronize_session=False)


def _store_order_payload(row: StoreOrder) -> dict[str, Any]:
    lines = [{
        "product_id": item.product_id, "name": item.product_name_snapshot,
        "slug": item.slug_snapshot, "options": item.options_snapshot,
        "quantity": item.quantity, "price_paise": int(item.unit_price * 100),
        "line_total_paise": int(item.line_total * 100), "discount_paise": int(item.discount_amount * 100),
        "total_after_discount_paise": int(item.total_after_discount * 100),
        "image": item.image_snapshot, "on_sale": item.on_sale_snapshot,
        "discount_eligible": item.discount_eligible_snapshot,
    } for item in row.items]
    subtotal = int(row.subtotal * 100)
    eligible_subtotal = int(row.eligible_subtotal * 100)
    discount = int(row.discount_amount * 100)
    total = int(row.total * 100)
    paid_amount = sum((payment.amount for payment in row.payments), Decimal("0.00"))
    paid = int(paid_amount * 100)
    payments = [{"id": str(payment.id), "amount_paise": int(payment.amount * 100),
                 "method": payment.method, "reference": payment.reference,
                 "notes": payment.notes, "recorded_at": _iso(payment.recorded_at)}
                for payment in row.payments]
    snapshot = {"lines": lines, "subtotal_paise": subtotal, "eligible_subtotal_paise": eligible_subtotal,
                "discount_paise": discount, "total_paise": total,
                "discount_percent": float(row.discount_percent), "automatic_discount_enabled": bool(discount),
                "delivery_note": row.delivery_note}
    return {"id": row.id, "idempotency_key": row.idempotency_key,
            "quotation_id": str(row.quotation_id) if row.quotation_id else None,
            "quotation_number": row.quotation.quotation_number if row.quotation else None,
            "created_at": _iso(row.created_at), "status": row.status,
            "payment_status": row.payment_status, "customer_name": row.customer_name,
            "phone": row.phone, "house": row.house, "street": row.street,
            "landmark": row.landmark, "address": row.address, "city": row.city,
            "state": row.state, "pincode": row.pincode, "delivery_notes": row.delivery_notes,
            "delivery_status": row.delivery_status,
            "scheduled_delivery_date": row.scheduled_delivery_date.isoformat() if row.scheduled_delivery_date else None,
            "delivered_at": _iso(row.delivered_at), "delivery_confirmation": row.delivery_confirmation,
            "lines": lines, "subtotal_paise": subtotal, "eligible_subtotal_paise": eligible_subtotal,
            "discount_percent": float(row.discount_percent), "discount_paise": discount,
            "total_paise": total, "delivery_charges_paise": int(row.delivery_charges * 100) if row.delivery_charges is not None else None,
            "delivery_note": row.delivery_note, "whatsapp_number_used": row.whatsapp_number_used,
            "quote_snapshot": snapshot, "currency": row.currency,
            "amount_paid_paise": paid, "balance_due_paise": max(0, total - paid),
            "payments": payments}


def _orders_query(status: str = "", include_archived: bool = False):
    query = select(StoreOrder)
    if status:
        query = query.where(StoreOrder.status == status)
    elif not include_archived:
        query = query.where(StoreOrder.status != "Archived")
    return query


def list_orders(include_archived: bool = False) -> list[dict[str, Any]]:
    with session_scope() as session:
        query = _orders_query(include_archived=include_archived).options(selectinload(StoreOrder.items), selectinload(StoreOrder.quotation), selectinload(StoreOrder.payments))
        rows = session.scalars(query.order_by(StoreOrder.created_at.desc())).unique().all()
        return [_store_order_payload(row) for row in rows]


def list_orders_page(page: int, per_page: int, status: str = "") -> dict[str, Any]:
    with session_scope() as session:
        query = _orders_query(status=status)
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = session.scalars(query.options(selectinload(StoreOrder.items), selectinload(StoreOrder.quotation), selectinload(StoreOrder.payments))
                               .order_by(StoreOrder.created_at.desc())
                               .offset((page - 1) * per_page).limit(per_page)).unique().all()
        return {"records": [_store_order_payload(row) for row in rows], "total": total,
                "page": page, "per_page": per_page}


def get_order(order_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.scalar(select(StoreOrder).options(selectinload(StoreOrder.items), selectinload(StoreOrder.quotation), selectinload(StoreOrder.payments)).where(StoreOrder.id == order_id))
        return _store_order_payload(row) if row else None


def list_enquiries(include_archived: bool = True) -> list[dict[str, Any]]:
    with session_scope() as session:
        query = select(Lead).order_by(Lead.created_at.desc())
        if not include_archived:
            query = query.where(Lead.archived_at.is_(None))
        return [{"id": str(row.id), "created_at": _iso(row.created_at),
                 "status": "Replied" if row.status == "Contacted" else row.status,
                 "archived": row.archived_at is not None, "name": row.name, "phone": row.phone,
                 "email": row.email, "subject": row.subject, "message": row.message}
                for row in session.scalars(query).all()]


def list_enquiries_page(page: int, per_page: int, *, archived: bool | None = None,
                        q: str = "", status: str = "", date_range: str = "") -> dict[str, Any]:
    with session_scope() as session:
        query = select(Lead)
        if archived is not None:
            query = query.where(Lead.archived_at.is_not(None) if archived else Lead.archived_at.is_(None))
        needle = q.strip()
        if needle:
            pattern = f"%{needle}%"
            query = query.where(or_(Lead.name.ilike(pattern), Lead.email.ilike(pattern), Lead.phone.ilike(pattern),
                                    Lead.subject.ilike(pattern), Lead.message.ilike(pattern)))
        if status == "Replied":
            query = query.where(Lead.status == "Contacted")
        elif status == "Pending":
            query = query.where(Lead.status == "New")
        elif status:
            query = query.where(Lead.status == status)
        now = datetime.now(timezone.utc)
        if date_range in {"7", "30", "older"}:
            cutoff = now - timedelta(days=7 if date_range == "7" else 30)
            query = query.where(Lead.created_at < cutoff if date_range == "older" else Lead.created_at >= cutoff)
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = session.scalars(query.order_by(Lead.created_at.desc())
                               .offset((page - 1) * per_page).limit(per_page)).all()
        records = [{"id": str(row.id), "created_at": _iso(row.created_at),
                    "status": "Replied" if row.status == "Contacted" else row.status,
                    "archived": row.archived_at is not None, "name": row.name, "phone": row.phone,
                    "email": row.email, "subject": row.subject, "message": row.message}
                   for row in rows]
        return {"records": records, "total": total, "page": page, "per_page": per_page}


def image_index() -> dict[str, Any]:
    with session_scope() as session:
        rows = session.scalars(select(ImageAsset).order_by(ImageAsset.created_at)).all()
        return {"records": [{"path": row.storage_path, "kind": row.kind, "size": row.size_bytes,
                             "uploaded_at": _iso(row.created_at)} for row in rows]}


def add_image(path: str, kind: str, size_bytes: int) -> None:
    with session_scope() as session:
        if session.scalar(select(ImageAsset).where(ImageAsset.storage_path == path)) is None:
            session.add(ImageAsset(storage_path=path, kind=kind, size_bytes=size_bytes))


def save_store_order(record: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException

    with session_scope() as session:
        existing = session.scalar(select(StoreOrder).where(StoreOrder.idempotency_key == record["idempotency_key"]))
        if existing:
            existing_lines = session.scalars(select(StoreOrderItem).where(StoreOrderItem.order_id == existing.id)).all()
            same_customer = all(getattr(existing, key, "") == record.get(key, "") for key in
                                ("customer_name", "phone", "house", "street", "landmark", "city", "state", "pincode", "delivery_notes"))
            old_lines = [(line.product_id, line.quantity, line.options_snapshot) for line in existing_lines]
            new_lines = [(line.get("product_id"), line.get("quantity"), line.get("options", "")) for line in record.get("lines", [])]
            if not same_customer or old_lines != new_lines:
                raise HTTPException(409, "This checkout request was already used. Start a fresh checkout to save changed details.")
            order_id = existing.id
        else:
            phone, normalized = record["phone"], re.sub(r"\D", "", str(record["phone"]))
            customer = session.scalar(select(Customer).where(Customer.phone_normalized == normalized, Customer.archived_at.is_(None))) if normalized else None
            if customer is None and normalized:
                customer = Customer(name=record["customer_name"], phone=phone, phone_normalized=normalized[:20],
                                    address=record.get("address", ""), city=record.get("city", ""), email="", notes="")
                session.add(customer)
                session.flush()
            order = StoreOrder(
                id=record["id"], idempotency_key=record["idempotency_key"], customer_id=customer.id if customer else None,
                customer_name=record["customer_name"], phone=phone, house=record.get("house", ""), street=record.get("street", ""),
                landmark=record.get("landmark", ""), city=record.get("city", ""), state=record.get("state", ""),
                pincode=record.get("pincode", ""), address=record.get("address", ""), delivery_notes=record.get("delivery_notes", ""),
                status=record.get("status", "Pending showroom confirmation"), payment_status=record.get("payment_status", "Unpaid"),
                subtotal=Decimal(record.get("subtotal_paise", 0)) / 100,
                eligible_subtotal=Decimal(record.get("eligible_subtotal_paise", 0)) / 100,
                discount_percent=Decimal(str(record.get("discount_percent", 0))),
                discount_amount=Decimal(record.get("discount_paise", 0)) / 100,
                delivery_charges=Decimal(record["delivery_charges_paise"]) / 100 if record.get("delivery_charges_paise") is not None else None,
                delivery_note=record.get("delivery_note", ""), whatsapp_number_used=record.get("whatsapp_number_used", ""),
                total=Decimal(record.get("total_paise", 0)) / 100, created_at=_datetime(record.get("created_at")),
            )
            for line in record.get("lines", []):
                try:
                    product_id = int(line.get("product_id"))
                except (ValueError, TypeError):
                    product_id = None
                product = session.get(Product, product_id) if product_id else None
                order.items.append(StoreOrderItem(
                    product_id=product_id if product else None,
                    product_name_snapshot=str(line.get("name", "Furniture"))[:160],
                    slug_snapshot=str(line.get("slug", ""))[:180], sku_snapshot=product.sku or "" if product else "",
                    image_snapshot=str(line.get("image", ""))[:2048], options_snapshot=str(line.get("options", ""))[:1000],
                    on_sale_snapshot=bool(line.get("on_sale")), discount_eligible_snapshot=bool(line.get("discount_eligible")),
                    quantity=int(line["quantity"]), unit_price=Decimal(line.get("price_paise", 0)) / 100,
                    line_total=Decimal(line.get("line_total_paise", 0)) / 100,
                    discount_amount=Decimal(line.get("discount_paise", 0)) / 100,
                    total_after_discount=Decimal(line.get("total_after_discount_paise", line.get("line_total_paise", 0))) / 100,
                ))
            session.add(order)
            order_id = order.id
    return get_order(order_id)


def update_order(order_id: str, status: str) -> bool:
    with session_scope() as session:
        row = session.get(StoreOrder, order_id)
        if not row:
            return False
        row.status = status
        return True


def archive_order(order_id: str) -> bool:
    return update_order(order_id, "Archived")


def save_enquiry(record: dict[str, Any]) -> dict[str, Any]:
    from models import Lead

    phone = str(record.get("phone", ""))
    normalized = re.sub(r"\D", "", phone)
    row = Lead(name=record["name"], phone=phone, email=record.get("email", ""),
               subject=record.get("subject", ""), message=record.get("message", ""),
               source="Website", status="New", notes="")
    with session_scope() as session:
        if normalized:
            customer = session.scalar(select(Customer).where(Customer.phone_normalized == normalized, Customer.archived_at.is_(None)))
            if customer:
                row.customer_id = customer.id
        session.add(row)
        session.flush()
        result = {"id": str(row.id), "created_at": _iso(row.created_at), "status": row.status,
                  "archived": False, "name": row.name, "phone": row.phone, "email": row.email,
                  "subject": row.subject, "message": row.message}
    return result


def update_enquiry(enquiry_id: str, *, status: str | None = None, archived: bool | None = None) -> bool:
    from models import Lead

    with session_scope() as session:
        try:
            lead_id = uuid.UUID(enquiry_id)
        except (ValueError, TypeError):
            return False
        row = session.get(Lead, lead_id)
        if not row:
            return False
        if status:
            row.status = "Contacted" if status == "Replied" else "New" if status == "Pending" else status
        if archived is not None:
            row.archived_at = datetime.now(timezone.utc) if archived else None
        return True
