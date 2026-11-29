"""Database-backed APIs for the private furniture business workspace."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from database import database_error_message, get_db, log_database_error
from models import (
    BusinessSetting,
    Customer,
    FollowUp,
    Lead,
    LeadActivity,
    LeadProductInterest,
    OrderPayment,
    Product,
    ProductCategory,
    Quotation,
    QuotationItem,
    StoreOrder,
    StoreOrderItem,
)


router = APIRouter()
CENT = Decimal("0.01")
MAX_MONEY = Decimal("9999999999.99")
INDIA_TZ = ZoneInfo("Asia/Kolkata")
QUOTE_STATUSES = {"Draft", "Sent", "Accepted", "Rejected", "Expired"}
QUOTE_TRANSITIONS = {
    "Draft": {"Sent"},
    "Sent": {"Accepted", "Rejected", "Expired"},
    "Accepted": set(),
    "Rejected": set(),
    "Expired": set(),
}
LEAD_STATUSES = {"New", "Contacted", "Interested", "Quotation Sent", "Converted", "Lost"}
LEAD_SOURCES = {"Website", "Facebook", "Instagram", "Advertisement", "Phone", "Showroom", "Other"}
FOLLOW_UP_STATUSES = {"Pending", "Completed", "Cancelled"}
PAYMENT_METHODS = {"Cash", "UPI", "Bank transfer", "Card", "Other"}
DELIVERY_STATUSES = {"Pending", "Scheduled", "Out for Delivery", "Delivered", "Failed", "Rescheduled"}
DELIVERY_TRANSITIONS = {
    "Pending": {"Scheduled", "Out for Delivery", "Delivered", "Failed"},
    "Scheduled": {"Out for Delivery", "Delivered", "Failed", "Rescheduled"},
    "Out for Delivery": {"Delivered", "Failed", "Rescheduled"},
    "Failed": {"Scheduled", "Rescheduled"},
    "Rescheduled": {"Scheduled", "Failed"},
    "Delivered": set(),
}
_public_lead_attempts: dict[str, list[float]] = {}


def _auth(request: Request, *, write: bool = False) -> None:
    # Reuse the existing password-only admin session and same-origin protections.
    from server import require_admin, require_same_origin

    require_admin(request)
    if write:
        require_same_origin(request)


def _text(value: Any, label: str, limit: int, required: bool = False) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise HTTPException(400, f"{label} is required.")
    if len(result) > limit:
        raise HTTPException(400, f"{label} is too long.")
    return result


def _money(value: Any, label: str, *, allow_zero: bool = True) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(400, f"Enter a valid {label}.")
    if not result.is_finite() or result < 0 or result > MAX_MONEY:
        raise HTTPException(400, f"Enter a valid {label}.")
    if not allow_zero and result == 0:
        raise HTTPException(400, f"{label.capitalize()} must be greater than zero.")
    if result != result.quantize(CENT):
        raise HTTPException(400, f"Use up to two decimal places for {label}.")
    return result.quantize(CENT)


def _percent(value: Any, label: str) -> Decimal:
    result = _money(value, label)
    if result > 100:
        raise HTTPException(400, f"{label.capitalize()} must be between 0 and 100%.")
    return result


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise HTTPException(400, f"Enter a valid {label}.")
    if isinstance(value, bool) or result < minimum or result > maximum or str(value).strip() not in {str(result), f"+{result}"}:
        raise HTTPException(400, f"Enter a valid {label}.")
    return result


def _uuid(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, f"Choose a valid {label}.")


def _phone(value: Any, required: bool = True) -> tuple[str, str]:
    phone = _text(value, "Phone number", 40, required)
    digits = re.sub(r"\D", "", phone)
    if phone and not 8 <= len(digits) <= 15:
        raise HTTPException(400, "Enter a valid phone number.")
    return phone, digits


def _iso(value: datetime | date | None) -> str | None:
    return value.isoformat() if value else None


def _customer_json(customer: Customer) -> dict[str, Any]:
    return {
        "id": str(customer.id), "name": customer.name, "phone": customer.phone,
        "email": customer.email, "address": customer.address, "city": customer.city,
        "notes": customer.notes, "status": customer.status,
        "archived_at": _iso(customer.archived_at),
        "created_at": _iso(customer.created_at), "updated_at": _iso(customer.updated_at),
    }


def _category_json(category: ProductCategory) -> dict[str, Any]:
    return {"id": str(category.id), "name": category.name, "slug": category.slug,
            "description": category.description, "active": category.active,
            "created_at": _iso(category.created_at)}


def _quote_json(quote: Quotation) -> dict[str, Any]:
    return {
        "id": str(quote.id), "quotation_number": quote.quotation_number,
        "customer": _customer_json(quote.customer), "customer_id": str(quote.customer_id),
        "created_by": quote.created_by, "status": quote.status,
        "created_at": _iso(quote.created_at), "valid_until": _iso(quote.valid_until),
        "subtotal": str(quote.subtotal), "discount_amount": str(quote.discount_amount),
        "additional_discount_amount": str(quote.additional_discount_amount),
        "tax_rate_percent": str(quote.tax_rate_percent), "tax_amount": str(quote.tax_amount),
        "tax_mode": quote.tax_mode, "grand_total": str(quote.grand_total), "notes": quote.notes,
        "sales_order": ({"id": quote.sales_order.id, "status": quote.sales_order.status}
                        if quote.sales_order else None),
        "items": [{
            "id": str(item.id), "product_id": item.product_id,
            "product_name": item.product_name_snapshot, "sku": item.sku_snapshot,
            "quantity": item.quantity, "unit_price": str(item.unit_price),
            "discount_percent": str(item.discount_percent), "discount_amount": str(item.discount_amount),
            "taxable_amount": str(item.taxable_amount), "tax_rate_percent": str(item.tax_rate_percent),
            "tax_amount": str(item.tax_amount), "line_total": str(item.line_total),
            "position": item.position,
        } for item in quote.items],
    }


def _payment_json(payment: OrderPayment) -> dict[str, Any]:
    return {"id": str(payment.id), "amount": str(payment.amount), "method": payment.method,
            "reference": payment.reference, "notes": payment.notes,
            "recorded_at": _iso(payment.recorded_at), "recorded_by": payment.recorded_by}


def _lead_json(lead: Lead) -> dict[str, Any]:
    return {
        "id": str(lead.id), "customer_id": str(lead.customer_id) if lead.customer_id else None,
        "name": lead.name, "phone": lead.phone, "email": lead.email,
        "subject": lead.subject, "message": lead.message, "source": lead.source, "status": lead.status,
        "assigned_to": lead.assigned_to, "notes": lead.notes,
        "created_at": _iso(lead.created_at), "updated_at": _iso(lead.updated_at),
        "interested_products": [{"product_id": row.product_id, "name": row.product_name_snapshot} for row in lead.interested_products],
    }


def _follow_up_json(item: FollowUp) -> dict[str, Any]:
    return {
        "id": str(item.id), "customer_id": str(item.customer_id) if item.customer_id else None,
        "lead_id": str(item.lead_id) if item.lead_id else None,
        "assigned_to": item.assigned_to, "due_at": _iso(item.due_at), "notes": item.notes,
        "status": item.status, "completed_at": _iso(item.completed_at),
        "created_at": _iso(item.created_at),
    }


def _as_page(page: int, per_page: int) -> tuple[int, int]:
    return (page - 1) * per_page, per_page


def _slug(value: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", normalized)).strip("-")
    return slug or "furniture"


def _read_setting(db: Session, key: str, default: str) -> str:
    row = db.get(BusinessSetting, key)
    return row.value if row else default


def _validate_customer_exists(db: Session, customer_id: uuid.UUID) -> Customer:
    customer = db.get(Customer, customer_id)
    if not customer or customer.archived_at:
        raise HTTPException(404, "Customer could not be found.")
    return customer


def _product_for_quote(db: Session, item: dict[str, Any]) -> tuple[Product, int, Decimal, Decimal]:
    if not isinstance(item, dict):
        raise HTTPException(400, "A quotation item is invalid.")
    product = db.get(Product, _integer(item.get("product_id"), "product", 1, 2_147_483_647))
    if not product or product.archived_at or not product.active:
        raise HTTPException(400, "A selected product is no longer active.")
    quantity = _integer(item.get("quantity"), "quantity", 1, 999)
    price = _money(item.get("unit_price", product.price), "unit price")
    discount_percent = _percent(item.get("discount_percent", 0), "item discount")
    if "unit_price" not in item:
        price = product.price
    return product, quantity, price, discount_percent


def _build_quote_rows(db: Session, raw_items: Any, global_discount: Decimal, tax_rate: Decimal, tax_mode: str) -> tuple[list[dict[str, Any]], Decimal, Decimal, Decimal, Decimal]:
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 50:
        raise HTTPException(400, "Add between 1 and 50 products to the quotation.")
    rows: list[dict[str, Any]] = []
    subtotal = Decimal("0.00")
    item_discounts = Decimal("0.00")
    for position, raw in enumerate(raw_items):
        product, quantity, unit_price, discount_percent = _product_for_quote(db, raw)
        gross = (unit_price * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        item_discount = (gross * discount_percent / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        base = gross - item_discount
        subtotal += gross
        item_discounts += item_discount
        rows.append({"product": product, "quantity": quantity, "unit_price": unit_price,
                     "discount_percent": discount_percent, "gross": gross,
                     "discount": item_discount, "base": base, "position": position})

    available_for_global = subtotal - item_discounts
    if global_discount > available_for_global:
        raise HTTPException(400, "The quotation discount cannot exceed the items total after item discounts.")
    # Allocate a quotation-wide discount by each line's post-item-discount value.
    if global_discount and available_for_global:
        allocated = Decimal("0.00")
        remainders: list[tuple[Decimal, int]] = []
        for index, row in enumerate(rows):
            exact = global_discount * row["base"] / available_for_global
            share = exact.quantize(CENT, rounding="ROUND_DOWN")
            share = min(share, row["base"])
            row["discount"] += share
            allocated += share
            remainders.append((exact - share, index))
        delta_cents = int(((global_discount - allocated) / CENT).to_integral_value())
        for _remainder, index in sorted(remainders, key=lambda pair: (pair[0], -pair[1]), reverse=True)[:max(0, delta_cents)]:
            if rows[index]["discount"] + CENT <= rows[index]["gross"]:
                rows[index]["discount"] += CENT

    total_discounts = sum((row["discount"] for row in rows), Decimal("0.00"))
    tax_total = Decimal("0.00")
    for row in rows:
        discounted = row["gross"] - row["discount"]
        row["tax_rate"] = tax_rate
        if tax_mode == "inclusive" and tax_rate:
            row["taxable"] = (discounted / (Decimal("1") + tax_rate / Decimal("100"))).quantize(CENT, rounding=ROUND_HALF_UP)
            row["tax"] = discounted - row["taxable"]
            row["line_total"] = discounted
        else:
            row["taxable"] = discounted
            row["tax"] = (discounted * tax_rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
            row["line_total"] = discounted + row["tax"]
        tax_total += row["tax"]
    taxable_subtotal = subtotal - total_discounts
    grand_total = taxable_subtotal if tax_mode == "inclusive" else taxable_subtotal + tax_total
    return rows, subtotal, total_discounts, tax_total, grand_total


def _save_quote(db: Session, customer: Customer, body: dict[str, Any], created_by: str, old: Quotation | None = None) -> Quotation:
    global_discount = _money(body.get("discount_amount", 0), "quotation discount")
    default_tax_rate = _read_setting(db, "gst_rate_percent", "0") if _read_setting(db, "gst_enabled", "false") == "true" else "0"
    tax_rate = _percent(body.get("tax_rate_percent", default_tax_rate), "GST rate")
    tax_mode = str(body.get("tax_mode", _read_setting(db, "gst_mode", "exclusive"))).strip().lower()
    if tax_mode not in {"exclusive", "inclusive"}:
        raise HTTPException(400, "Choose whether the selected tax is included or added to the price.")
    rows, subtotal, discount, tax_total, grand_total = _build_quote_rows(
        db, body.get("items"), global_discount, tax_rate, tax_mode
    )
    if old:
        old.items.clear()
        quote = old
    else:
        quote = Quotation(
            quotation_number=f"Q-{datetime.now(INDIA_TZ):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
            customer_id=customer.id, created_by=created_by, status="Draft",
        )
        db.add(quote)
    quote.customer_id = customer.id
    quote.subtotal = subtotal
    quote.additional_discount_amount = global_discount
    quote.discount_amount = discount
    quote.tax_rate_percent = tax_rate
    quote.tax_amount = tax_total
    quote.tax_mode = tax_mode
    quote.grand_total = grand_total
    quote.notes = _text(body.get("notes", old.notes if old else ""), "Notes", 3000)
    valid_until = body.get("valid_until")
    if valid_until:
        try:
            quote.valid_until = date.fromisoformat(str(valid_until))
        except ValueError:
            raise HTTPException(400, "Enter a valid quotation expiry date.")
    elif old and "valid_until" in body:
        quote.valid_until = None
    elif not old:
        quote.valid_until = date.today() + timedelta(days=30)
    for row in rows:
        product = row["product"]
        quote.items.append(QuotationItem(
            product_id=product.id, product_name_snapshot=product.name,
            sku_snapshot=product.sku or "", quantity=row["quantity"],
            unit_price=row["unit_price"], discount_percent=row["discount_percent"],
            discount_amount=row["discount"], taxable_amount=row["taxable"],
            tax_rate_percent=row["tax_rate"], tax_amount=row["tax"],
            line_total=row["line_total"], position=row["position"],
        ))
    return quote


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A matching record already exists or conflicts with saved business data.")
    except SQLAlchemyError as exc:
        db.rollback()
        log_database_error(exc)
        raise HTTPException(503, database_error_message(exc)) from exc


@router.get("/api/categories")
def public_categories(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(ProductCategory).where(ProductCategory.active.is_(True)).order_by(ProductCategory.name)).all()
    return [_category_json(row) for row in rows]


@router.get("/api/admin/dashboard")
def dashboard(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    today = datetime.now(INDIA_TZ).date()
    start_today = datetime.combine(today, time.min, tzinfo=INDIA_TZ)
    start_tomorrow = start_today + timedelta(days=1)
    active_product_filter = (
        Product.active.is_(True), Product.archived_at.is_(None),
        or_(Product.category_id.is_(None), Product.category.has(ProductCategory.active.is_(True))),
        or_(Product.is_demo.is_(False), Product.demo_approved.is_(True)),
    )
    counts = {
        "total_products": db.scalar(select(func.count()).select_from(Product).where(Product.archived_at.is_(None))) or 0,
        "active_products": db.scalar(select(func.count()).select_from(Product).where(
            *active_product_filter,
        )) or 0,
        "available_products": db.scalar(select(func.count()).select_from(Product).where(
            *active_product_filter, Product.in_stock.is_(True), Product.availability_confirmed.is_(True),
            or_(Product.stock_quantity.is_(None), Product.stock_quantity > 0),
        )) or 0,
        "total_quotations": db.scalar(select(func.count()).select_from(Quotation)) or 0,
        "pending_quotations": db.scalar(select(func.count()).select_from(Quotation).where(Quotation.status.in_(["Draft", "Sent"]))) or 0,
        "new_leads": db.scalar(select(func.count()).select_from(Lead).where(Lead.status == "New")) or 0,
        "total_customers": db.scalar(select(func.count()).select_from(Customer).where(Customer.archived_at.is_(None))) or 0,
        "total_orders": db.scalar(select(func.count()).select_from(StoreOrder).where(StoreOrder.status != "Archived")) or 0,
        "active_orders": db.scalar(select(func.count()).select_from(StoreOrder).where(StoreOrder.status.not_in(["Delivered", "Completed", "Cancelled", "Archived"]))) or 0,
        "unpaid_orders": db.scalar(select(func.count()).select_from(StoreOrder).where(StoreOrder.payment_status == "Unpaid", StoreOrder.status != "Archived")) or 0,
        "partially_paid_orders": db.scalar(select(func.count()).select_from(StoreOrder).where(StoreOrder.payment_status == "Partially Paid", StoreOrder.status != "Archived")) or 0,
        "paid_orders": db.scalar(select(func.count()).select_from(StoreOrder).where(StoreOrder.payment_status == "Paid", StoreOrder.status != "Archived")) or 0,
        "total_enquiries": db.scalar(select(func.count()).select_from(Lead).where(Lead.source == "Website", Lead.archived_at.is_(None))) or 0,
        "new_enquiries": db.scalar(select(func.count()).select_from(Lead).where(Lead.source == "Website", Lead.status == "New", Lead.archived_at.is_(None))) or 0,
        "due_followups": db.scalar(select(func.count()).select_from(FollowUp).where(FollowUp.status == "Pending", FollowUp.due_at >= start_today, FollowUp.due_at < start_tomorrow)) or 0,
        "overdue_followups": db.scalar(select(func.count()).select_from(FollowUp).where(FollowUp.status == "Pending", FollowUp.due_at < start_today)) or 0,
    }
    leads = db.scalars(select(Lead).where(Lead.archived_at.is_(None)).order_by(Lead.created_at.desc()).limit(5)).all()
    quotes = db.scalars(select(Quotation).options(selectinload(Quotation.customer)).order_by(Quotation.created_at.desc()).limit(5)).all()
    customers = db.scalars(select(Customer).where(Customer.archived_at.is_(None)).order_by(Customer.created_at.desc()).limit(5)).all()
    orders = db.scalars(select(StoreOrder).where(StoreOrder.status != "Archived").order_by(StoreOrder.created_at.desc()).limit(5)).all()
    due_followups = db.execute(
        select(FollowUp, Customer.name, Lead.name)
        .outerjoin(Customer, FollowUp.customer_id == Customer.id)
        .outerjoin(Lead, FollowUp.lead_id == Lead.id)
        .where(FollowUp.status == "Pending", FollowUp.due_at >= start_today, FollowUp.due_at < start_tomorrow)
        .order_by(FollowUp.due_at).limit(5)
    ).all()
    activity: list[tuple[datetime, dict[str, Any]]] = []
    for row in quotes:
        activity.append((row.created_at, {"kind": "Quotation", "title": f"{row.quotation_number} prepared", "detail": row.customer.name, "created_at": _iso(row.created_at)}))
    for row in leads:
        activity.append((row.created_at, {"kind": "Enquiry", "title": f"Enquiry from {row.name}", "detail": row.subject or row.message[:120], "created_at": _iso(row.created_at)}))
    for row in customers:
        activity.append((row.created_at, {"kind": "Customer", "title": f"Customer added: {row.name}", "detail": row.phone, "created_at": _iso(row.created_at)}))
    for row in orders:
        activity.append((row.created_at, {"kind": "Order", "title": f"Order {row.id} received", "detail": f"{row.customer_name} · {row.status}", "created_at": _iso(row.created_at)}))
    for followup, customer_name, lead_name in due_followups:
        target_name = customer_name or lead_name or "Customer or lead"
        activity.append((followup.created_at, {"kind": "Follow-up", "title": f"Follow-up due for {target_name}", "detail": followup.notes, "created_at": _iso(followup.created_at)}))
    activity.sort(key=lambda item: item[0].replace(tzinfo=timezone.utc) if item[0].tzinfo is None else item[0].astimezone(timezone.utc), reverse=True)
    return {"counts": counts, "recent_leads": [_lead_json(row) for row in leads],
            "recent_quotations": [{"id": str(row.id), "quotation_number": row.quotation_number,
                                   "customer_name": row.customer.name, "status": row.status,
                                   "grand_total": str(row.grand_total), "created_at": _iso(row.created_at)} for row in quotes],
            "recent_customers": [{"id": str(row.id), "name": row.name, "phone": row.phone, "created_at": _iso(row.created_at)} for row in customers],
            "recent_orders": [{"id": row.id, "customer_name": row.customer_name, "status": row.status,
                               "total": str(row.total), "currency": row.currency, "created_at": _iso(row.created_at)} for row in orders],
            "due_followups": [{"id": str(row.id), "target_name": customer_name or lead_name or "Customer or lead",
                               "due_at": _iso(row.due_at), "notes": row.notes}
                              for row, customer_name, lead_name in due_followups],
            "recent_activity": [row for _timestamp, row in activity[:10]]}


@router.get("/api/admin/categories")
def list_categories(request: Request, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    _auth(request)
    rows = db.scalars(select(ProductCategory).order_by(ProductCategory.name)).all()
    return [_category_json(row) for row in rows]


@router.post("/api/admin/categories", status_code=status.HTTP_201_CREATED)
async def create_category(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    name = _text(body.get("name"), "Category name", 100, True)
    row = ProductCategory(name=name, slug=_slug(name), description=_text(body.get("description"), "Description", 1000), active=body.get("active", True) is not False)
    db.add(row)
    _commit(db)
    db.refresh(row)
    return _category_json(row)


@router.put("/api/admin/categories/{category_id}")
async def update_category(category_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    row = db.get(ProductCategory, _uuid(category_id, "category"))
    if not row:
        raise HTTPException(404, "Category could not be found.")
    if "name" in body:
        row.name = _text(body["name"], "Category name", 100, True)
        row.slug = _slug(row.name)
    if "description" in body:
        row.description = _text(body["description"], "Description", 1000)
    if "active" in body:
        row.active = bool(body["active"])
    _commit(db)
    return _category_json(row)


@router.delete("/api/admin/categories/{category_id}")
def archive_category(category_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, bool]:
    _auth(request, write=True)
    row = db.get(ProductCategory, _uuid(category_id, "category"))
    if not row:
        raise HTTPException(404, "Category could not be found.")
    row.active = False
    _commit(db)
    return {"ok": True, "archived": True}


@router.get("/api/admin/customers")
def list_customers(request: Request, q: str = Query("", max_length=120), include_archived: bool = False, page: int = Query(1, ge=1), per_page: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    query = select(Customer)
    if not include_archived:
        query = query.where(Customer.archived_at.is_(None))
    needle = q.strip()
    if needle:
        pattern = f"%{needle}%"
        query = query.where(or_(Customer.name.ilike(pattern), Customer.phone.ilike(pattern), Customer.email.ilike(pattern)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    offset, limit = _as_page(page, per_page)
    rows = db.scalars(query.order_by(Customer.name).offset(offset).limit(limit)).all()
    ids = [row.id for row in rows]
    quotations = dict(db.execute(select(Quotation.customer_id, func.count()).where(Quotation.customer_id.in_(ids)).group_by(Quotation.customer_id)).all()) if ids else {}
    orders = dict(db.execute(select(StoreOrder.customer_id, func.count()).where(StoreOrder.customer_id.in_(ids)).group_by(StoreOrder.customer_id)).all()) if ids else {}
    activity: dict[uuid.UUID, list[datetime]] = {customer_id: [] for customer_id in ids}
    for model, stamp in ((Quotation, Quotation.created_at), (Lead, Lead.created_at), (FollowUp, FollowUp.updated_at)):
        if ids:
            for customer_id, latest in db.execute(select(model.customer_id, func.max(stamp)).where(model.customer_id.in_(ids)).group_by(model.customer_id)):
                if latest:
                    activity[customer_id].append(latest)
    if ids:
        related_activity_queries = (
            select(StoreOrder.customer_id, func.max(StoreOrder.created_at)).where(StoreOrder.customer_id.in_(ids)).group_by(StoreOrder.customer_id),
            select(Lead.customer_id, func.max(LeadActivity.created_at)).join(LeadActivity, LeadActivity.lead_id == Lead.id).where(Lead.customer_id.in_(ids)).group_by(Lead.customer_id),
            select(StoreOrder.customer_id, func.max(OrderPayment.recorded_at)).join(OrderPayment, OrderPayment.order_id == StoreOrder.id).where(StoreOrder.customer_id.in_(ids)).group_by(StoreOrder.customer_id),
        )
        for query in related_activity_queries:
            for customer_id, latest in db.execute(query):
                if latest:
                    activity[customer_id].append(latest)
    records = []
    for row in rows:
        record = _customer_json(row)
        times = activity[row.id]
        record.update({"quotation_count": quotations.get(row.id, 0), "order_count": orders.get(row.id, 0),
                       "last_activity": _iso(max(times)) if times else _iso(row.created_at)})
        records.append(record)
    return {"records": records, "total": total, "page": page, "per_page": per_page}


@router.post("/api/admin/customers", status_code=status.HTTP_201_CREATED)
async def create_customer(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    name = _text(body.get("name"), "Customer name", 120, True)
    phone, normalized = _phone(body.get("phone"))
    existing = db.scalar(select(Customer).where(Customer.phone_normalized == normalized, Customer.archived_at.is_(None)))
    if existing:
        return {**_customer_json(existing), "already_exists": True}
    email = _text(body.get("email"), "Email address", 254)
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(400, "Enter a valid email address or leave it blank.")
    row = Customer(name=name, phone=phone, phone_normalized=normalized, email=email,
                   address=_text(body.get("address"), "Address", 500), city=_text(body.get("city"), "City", 120),
                   notes=_text(body.get("notes"), "Notes", 3000), status=_text(body.get("status", "Active"), "Status", 30, True))
    db.add(row)
    _commit(db)
    db.refresh(row)
    return _customer_json(row)


@router.get("/api/admin/customers/{customer_id}")
def get_customer(customer_id: str, request: Request, include_archived: bool = False, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    customer_uuid = _uuid(customer_id, "customer")
    customer = db.get(Customer, customer_uuid) if include_archived else _validate_customer_exists(db, customer_uuid)
    if not customer:
        raise HTTPException(404, "Customer could not be found.")
    quotations = db.scalars(select(Quotation).options(selectinload(Quotation.items), selectinload(Quotation.sales_order)).where(Quotation.customer_id == customer.id).order_by(Quotation.created_at.desc()).limit(50)).all()
    leads = db.scalars(select(Lead).where(Lead.customer_id == customer.id).order_by(Lead.created_at.desc()).limit(50)).all()
    lead_activities = {}
    if leads:
        lead_ids = [lead.id for lead in leads]
        activity_rows = db.scalars(select(LeadActivity).where(LeadActivity.lead_id.in_(lead_ids)).order_by(LeadActivity.created_at.desc())).all()
        for activity in activity_rows:
            lead_activities.setdefault(activity.lead_id, []).append({
                "id": str(activity.id), "activity_type": activity.activity_type, "details": activity.details,
                "created_by": activity.created_by, "created_at": _iso(activity.created_at),
            })
    followups = db.scalars(select(FollowUp).where(FollowUp.customer_id == customer.id).order_by(FollowUp.due_at.desc()).limit(50)).all()
    orders = db.scalars(select(StoreOrder).options(selectinload(StoreOrder.payments)).where(StoreOrder.customer_id == customer.id).order_by(StoreOrder.created_at.desc()).limit(50)).all()
    activity_history = []
    for quote in quotations:
        activity_history.append({"type": "Quotation", "details": f"{quote.quotation_number} · {quote.status}", "created_at": _iso(quote.created_at)})
    for order in orders:
        activity_history.append({"type": "Order", "details": f"{order.id} · {order.status}", "created_at": _iso(order.created_at)})
        for payment in order.payments:
            activity_history.append({"type": "Payment", "details": f"{payment.amount} {order.currency} · {payment.method}", "created_at": _iso(payment.recorded_at)})
    for lead in leads:
        activity_history.append({"type": "Enquiry", "details": lead.subject or lead.message, "created_at": _iso(lead.created_at)})
        for lead_activity in lead_activities.get(lead.id, []):
            activity_history.append({"type": lead_activity["activity_type"], "details": lead_activity["details"], "created_at": lead_activity["created_at"]})
    for followup in followups:
        activity_history.append({"type": "Follow-up", "details": f"{followup.status} · {followup.notes}", "created_at": _iso(followup.completed_at or followup.created_at)})
    activity_history.sort(key=lambda item: item["created_at"] or "", reverse=True)
    result = _customer_json(customer)
    result.update({"quotations": [_quote_json(item) for item in quotations],
                   "leads": [{**_lead_json(item), "activities": lead_activities.get(item.id, [])} for item in leads],
                   "followups": [_follow_up_json(item) for item in followups],
                   "activity_history": activity_history[:100],
                   "orders": [{"id": item.id, "quotation_id": str(item.quotation_id) if item.quotation_id else None,
                               "status": item.status, "payment_status": item.payment_status,
                               "total": str(item.total), "currency": item.currency,
                               "amount_paid": str(sum((payment.amount for payment in item.payments), Decimal("0.00"))),
                               "balance_due": str(max(Decimal("0.00"), item.total - sum((payment.amount for payment in item.payments), Decimal("0.00")))),
                               "delivery_status": item.delivery_status, "scheduled_delivery_date": _iso(item.scheduled_delivery_date),
                               "payments": [_payment_json(payment) for payment in item.payments],
                               "created_at": _iso(item.created_at)} for item in orders]})
    return result


@router.post("/api/admin/customers/{customer_id}/archive")
def archive_customer(customer_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    customer = _validate_customer_exists(db, _uuid(customer_id, "customer"))
    customer.archived_at = datetime.now(timezone.utc)
    _commit(db)
    return {"ok": True, "archived": True, "customer": _customer_json(customer)}


@router.post("/api/admin/customers/{customer_id}/restore")
def restore_customer(customer_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    customer = db.get(Customer, _uuid(customer_id, "customer"))
    if not customer:
        raise HTTPException(404, "Customer could not be found.")
    duplicate = db.scalar(select(Customer.id).where(
        Customer.phone_normalized == customer.phone_normalized,
        Customer.archived_at.is_(None), Customer.id != customer.id,
    ))
    if duplicate:
        raise HTTPException(409, "Another active customer now uses this phone number. Update one record before restoring.")
    customer.archived_at = None
    _commit(db)
    return {"ok": True, "archived": False, "customer": _customer_json(customer)}


@router.put("/api/admin/customers/{customer_id}")
async def update_customer(customer_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    customer = _validate_customer_exists(db, _uuid(customer_id, "customer"))
    if "name" in body:
        customer.name = _text(body["name"], "Customer name", 120, True)
    if "phone" in body:
        phone, normalized = _phone(body["phone"])
        duplicate = db.scalar(select(Customer.id).where(
            Customer.phone_normalized == normalized, Customer.archived_at.is_(None), Customer.id != customer.id,
        ))
        if duplicate:
            raise HTTPException(409, "That phone number already belongs to another customer.")
        customer.phone, customer.phone_normalized = phone, normalized
    if "email" in body:
        email = _text(body["email"], "Email address", 254)
        if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise HTTPException(400, "Enter a valid email address or leave it blank.")
        customer.email = email
    for key, limit in (("address", 500), ("city", 120), ("notes", 3000), ("status", 30)):
        if key in body:
            setattr(customer, key, _text(body[key], key.capitalize(), limit, key == "status"))
    _commit(db)
    return _customer_json(customer)


@router.get("/api/admin/quotations")
def list_quotations(request: Request, q: str = Query("", max_length=120), status_filter: str = Query("", alias="status"), date_from: date | None = None, date_to: date | None = None, min_total: Decimal | None = Query(None, ge=0), max_total: Decimal | None = Query(None, ge=0), page: int = Query(1, ge=1), per_page: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    query = select(Quotation).options(selectinload(Quotation.customer), selectinload(Quotation.items), selectinload(Quotation.sales_order))
    if status_filter:
        if status_filter not in QUOTE_STATUSES:
            raise HTTPException(400, "Choose a valid quotation status.")
        query = query.where(Quotation.status == status_filter)
    if q.strip():
        pattern = f"%{q.strip()}%"
        query = query.join(Customer).where(or_(Quotation.quotation_number.ilike(pattern), Customer.name.ilike(pattern), Customer.phone.ilike(pattern)))
    if date_from and date_to and date_to < date_from:
        raise HTTPException(400, "The end date must be on or after the start date.")
    if date_from:
        query = query.where(Quotation.created_at >= datetime.combine(date_from, time.min, tzinfo=INDIA_TZ).astimezone(timezone.utc))
    if date_to:
        query = query.where(Quotation.created_at < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=INDIA_TZ).astimezone(timezone.utc))
    if min_total is not None:
        query = query.where(Quotation.grand_total >= _money(min_total, "minimum total"))
    if max_total is not None:
        query = query.where(Quotation.grand_total <= _money(max_total, "maximum total"))
    if min_total is not None and max_total is not None and min_total > max_total:
        raise HTTPException(400, "The minimum total must not be greater than the maximum total.")
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    offset, limit = _as_page(page, per_page)
    rows = db.scalars(query.order_by(Quotation.created_at.desc()).offset(offset).limit(limit)).unique().all()
    return {"records": [_quote_json(row) for row in rows], "total": total, "page": page, "per_page": per_page}


@router.post("/api/admin/quotations", status_code=status.HTTP_201_CREATED)
async def create_quotation(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    customer = _validate_customer_exists(db, _uuid(body.get("customer_id"), "customer"))
    quote = _save_quote(db, customer, body, "Owner")
    _commit(db)
    db.refresh(quote)
    return _quote_json(quote)


@router.get("/api/admin/quotations/{quotation_id}")
def get_quotation(quotation_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    quote = db.scalar(select(Quotation).options(selectinload(Quotation.customer), selectinload(Quotation.items), selectinload(Quotation.sales_order)).where(Quotation.id == _uuid(quotation_id, "quotation")))
    if not quote:
        raise HTTPException(404, "Quotation could not be found.")
    return _quote_json(quote)


@router.put("/api/admin/quotations/{quotation_id}")
async def update_quotation(quotation_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    quote = db.scalar(select(Quotation).options(selectinload(Quotation.customer), selectinload(Quotation.items), selectinload(Quotation.sales_order)).where(Quotation.id == _uuid(quotation_id, "quotation")))
    if not quote:
        raise HTTPException(404, "Quotation could not be found.")
    if quote.status != "Draft":
        raise HTTPException(409, "Only draft quotations can be edited. Duplicate this quotation to prepare a new version.")
    customer_id = _uuid(body.get("customer_id", quote.customer_id), "customer")
    customer = _validate_customer_exists(db, customer_id)
    _save_quote(db, customer, body, quote.created_by, old=quote)
    _commit(db)
    db.refresh(quote)
    return _quote_json(quote)


@router.post("/api/admin/quotations/{quotation_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_quotation(quotation_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    quote = db.scalar(select(Quotation).options(selectinload(Quotation.customer), selectinload(Quotation.items), selectinload(Quotation.sales_order)).where(Quotation.id == _uuid(quotation_id, "quotation")))
    if not quote:
        raise HTTPException(404, "Quotation could not be found.")
    duplicate = Quotation(
        quotation_number=f"Q-{datetime.now(INDIA_TZ):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        customer_id=quote.customer_id, created_by=quote.created_by, status="Draft",
        valid_until=date.today() + timedelta(days=30), subtotal=quote.subtotal,
        discount_amount=quote.discount_amount, tax_rate_percent=quote.tax_rate_percent,
        additional_discount_amount=quote.additional_discount_amount,
        tax_amount=quote.tax_amount, tax_mode=quote.tax_mode, grand_total=quote.grand_total,
        notes=quote.notes,
    )
    for old in quote.items:
        duplicate.items.append(QuotationItem(
            product_id=old.product_id, product_name_snapshot=old.product_name_snapshot,
            sku_snapshot=old.sku_snapshot, quantity=old.quantity, unit_price=old.unit_price,
            discount_percent=old.discount_percent, discount_amount=old.discount_amount,
            taxable_amount=old.taxable_amount, tax_rate_percent=old.tax_rate_percent,
            tax_amount=old.tax_amount, line_total=old.line_total, position=old.position,
        ))
    db.add(duplicate)
    _commit(db)
    db.refresh(duplicate)
    return _quote_json(duplicate)


@router.post("/api/admin/quotations/{quotation_id}/convert-to-order", status_code=status.HTTP_201_CREATED)
def convert_quotation_to_order(quotation_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Create a single showroom order from an accepted quotation's saved snapshots."""
    _auth(request, write=True)
    quote = db.scalar(
        select(Quotation)
        .options(selectinload(Quotation.customer), selectinload(Quotation.items), selectinload(Quotation.sales_order))
        .where(Quotation.id == _uuid(quotation_id, "quotation"))
        .with_for_update()
    )
    if not quote:
        raise HTTPException(404, "Quotation could not be found.")
    if quote.sales_order:
        return {"id": quote.sales_order.id, "quotation_id": str(quote.id),
                "status": quote.sales_order.status, "total": str(quote.sales_order.total),
                "already_converted": True}
    if quote.status != "Accepted":
        raise HTTPException(409, "Only an accepted quotation can be converted to an order.")

    customer = quote.customer
    address = ", ".join(part for part in (customer.address, customer.city) if part)
    order = StoreOrder(
        id=f"SO-{datetime.now(INDIA_TZ):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        idempotency_key=str(uuid.uuid4()), quotation_id=quote.id,
        customer_id=customer.id, customer_name=customer.name, phone=customer.phone,
        address=address, city=customer.city, status="Confirmed", payment_status="Unpaid",
        subtotal=quote.subtotal, eligible_subtotal=quote.subtotal, discount_percent=Decimal("0"),
        discount_amount=quote.discount_amount, delivery_charges=None, delivery_note="",
        delivery_notes="", whatsapp_number_used="", total=quote.grand_total,
        currency=_read_setting(db, "quotation_currency", "INR").upper(),
    )
    for item in quote.items:
        gross = (item.unit_price * item.quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        order.items.append(StoreOrderItem(
            product_id=item.product_id, product_name_snapshot=item.product_name_snapshot,
            slug_snapshot="", sku_snapshot=item.sku_snapshot, image_snapshot="",
            options_snapshot="", on_sale_snapshot=False, discount_eligible_snapshot=False,
            quantity=item.quantity, unit_price=item.unit_price, line_total=gross,
            discount_amount=item.discount_amount, total_after_discount=item.line_total,
        ))
    db.add(order)
    _commit(db)
    return {"id": order.id, "quotation_id": str(quote.id), "status": order.status,
            "total": str(order.total), "already_converted": False}


@router.get("/api/admin/orders/{order_id}/payments")
def list_order_payments(order_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    order = db.scalar(select(StoreOrder).options(selectinload(StoreOrder.payments)).where(StoreOrder.id == _text(order_id, "Order number", 32, True)))
    if not order:
        raise HTTPException(404, "Order could not be found.")
    paid = sum((payment.amount for payment in order.payments), Decimal("0.00"))
    return {"order_id": order.id, "currency": order.currency, "total": str(order.total),
            "paid": str(paid), "balance": str(max(Decimal("0.00"), order.total - paid)),
            "payment_status": order.payment_status,
            "payments": [_payment_json(payment) for payment in order.payments]}


@router.post("/api/admin/orders/{order_id}/payments", status_code=status.HTTP_201_CREATED)
async def record_order_payment(order_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    try:
        key = str(uuid.UUID(str(body.get("idempotency_key", ""))))
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Refresh the payment form and try again.")
    amount = _money(body.get("amount"), "payment amount", allow_zero=False)
    method = _text(body.get("method"), "Payment method", 40, True)
    if method not in PAYMENT_METHODS:
        raise HTTPException(400, "Choose a valid payment method.")
    reference = _text(body.get("reference"), "Payment reference", 120)
    notes = _text(body.get("notes"), "Payment notes", 500)
    clean_order_id = _text(order_id, "Order number", 32, True)

    existing = db.scalar(select(OrderPayment).where(OrderPayment.idempotency_key == key))
    if existing:
        same_request = (existing.order_id == clean_order_id and existing.amount == amount
                        and existing.method == method and existing.reference == reference and existing.notes == notes)
        if not same_request:
            raise HTTPException(409, "This payment request key has already been used for different details.")
        return {**_payment_json(existing), "already_recorded": True}

    order = db.scalar(select(StoreOrder).options(selectinload(StoreOrder.payments))
                      .where(StoreOrder.id == clean_order_id).with_for_update())
    if not order:
        raise HTTPException(404, "Order could not be found.")
    if order.status == "Cancelled":
        raise HTTPException(409, "A cancelled order cannot receive a payment.")
    paid = sum((payment.amount for payment in order.payments), Decimal("0.00"))
    balance = max(Decimal("0.00"), order.total - paid)
    if amount > balance:
        raise HTTPException(409, f"Payment exceeds the remaining balance of {balance:.2f} {order.currency}.")

    payment = OrderPayment(order_id=order.id, idempotency_key=key, amount=amount,
                           method=method, reference=reference, notes=notes, recorded_by="Owner")
    order.payments.append(payment)
    new_paid = paid + amount
    order.payment_status = "Paid" if new_paid == order.total else "Partially Paid"
    _commit(db)
    db.refresh(payment)
    return {**_payment_json(payment), "already_recorded": False,
            "payment_status": order.payment_status, "paid": str(new_paid),
            "balance": str(max(Decimal("0.00"), order.total - new_paid)), "currency": order.currency}


@router.get("/api/admin/orders/{order_id}/delivery")
def get_order_delivery(order_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    order = db.get(StoreOrder, _text(order_id, "Order number", 32, True))
    if not order:
        raise HTTPException(404, "Order could not be found.")
    return {"order_id": order.id, "address": order.address, "delivery_notes": order.delivery_notes,
            "status": order.delivery_status, "scheduled_date": _iso(order.scheduled_delivery_date),
            "delivered_at": _iso(order.delivered_at), "confirmation": order.delivery_confirmation}


@router.put("/api/admin/orders/{order_id}/delivery")
async def update_order_delivery(order_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    clean_id = _text(order_id, "Order number", 32, True)
    order = db.scalar(select(StoreOrder).where(StoreOrder.id == clean_id).with_for_update())
    if not order:
        raise HTTPException(404, "Order could not be found.")
    if order.status == "Cancelled":
        raise HTTPException(409, "A cancelled order cannot be scheduled for delivery.")

    next_status = _text(body.get("status", order.delivery_status), "Delivery status", 30, True)
    if next_status not in DELIVERY_STATUSES:
        raise HTTPException(400, "Choose a valid delivery status.")
    if next_status != order.delivery_status and next_status not in DELIVERY_TRANSITIONS[order.delivery_status]:
        raise HTTPException(409, f"Delivery cannot move from {order.delivery_status} to {next_status}.")

    scheduled_value = body.get("scheduled_date", _iso(order.scheduled_delivery_date))
    if scheduled_value in (None, ""):
        scheduled_date = None
    else:
        try:
            scheduled_date = date.fromisoformat(str(scheduled_value))
        except ValueError:
            raise HTTPException(400, "Choose a valid scheduled delivery date.")
    if next_status in {"Scheduled", "Out for Delivery", "Rescheduled"} and scheduled_date is None:
        raise HTTPException(400, "Set the delivery date before scheduling this delivery.")

    order.delivery_status = next_status
    order.scheduled_delivery_date = scheduled_date
    order.delivery_notes = _text(body.get("delivery_notes", order.delivery_notes), "Delivery notes", 1000)
    order.address = _text(body.get("address", order.address), "Delivery address", 1000)
    order.delivery_confirmation = _text(body.get("confirmation", order.delivery_confirmation), "Delivery confirmation", 1000)
    if next_status == "Delivered":
        order.delivered_at = datetime.now(timezone.utc)
        order.status = "Delivered"
    _commit(db)
    return {"order_id": order.id, "status": order.delivery_status,
            "scheduled_date": _iso(order.scheduled_delivery_date), "delivered_at": _iso(order.delivered_at),
            "confirmation": order.delivery_confirmation}


@router.patch("/api/admin/quotations/{quotation_id}/status")
async def change_quotation_status(quotation_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    quote = db.get(Quotation, _uuid(quotation_id, "quotation"))
    if not quote:
        raise HTTPException(404, "Quotation could not be found.")
    next_status = _text(body.get("status"), "Quotation status", 20, True)
    if next_status not in QUOTE_STATUSES:
        raise HTTPException(400, "Choose a valid quotation status.")
    if next_status != quote.status and next_status not in QUOTE_TRANSITIONS[quote.status]:
        raise HTTPException(409, f"A quotation cannot move from {quote.status} to {next_status}.")
    quote.status = next_status
    _commit(db)
    return {"id": str(quote.id), "status": quote.status}


@router.get("/api/admin/tax-settings")
def read_tax_settings(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    return {"gst_enabled": _read_setting(db, "gst_enabled", "false") == "true",
            "gst_rate_percent": _read_setting(db, "gst_rate_percent", "0"),
            "gst_mode": _read_setting(db, "gst_mode", "exclusive"),
            "gstin": _read_setting(db, "gstin", "")}


@router.put("/api/admin/tax-settings")
async def write_tax_settings(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    enabled = bool(body.get("gst_enabled"))
    rate = _percent(body.get("gst_rate_percent", 0), "GST rate")
    mode = str(body.get("gst_mode", "exclusive")).strip().lower()
    gstin = _text(body.get("gstin", _read_setting(db, "gstin", "")), "GST identification number", 32).upper()
    if mode not in {"exclusive", "inclusive"}:
        raise HTTPException(400, "Choose tax included or tax added to the price.")
    values = {"gst_enabled": "true" if enabled else "false", "gst_rate_percent": str(rate), "gst_mode": mode, "gstin": gstin}
    for key, value in values.items():
        row = db.get(BusinessSetting, key)
        if row:
            row.value = value
        else:
            db.add(BusinessSetting(key=key, value=value))
    _commit(db)
    return {"gst_enabled": enabled, "gst_rate_percent": str(rate), "gst_mode": mode, "gstin": gstin}


@router.get("/api/admin/quotation-settings")
def read_quotation_settings(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    _auth(request)
    return {
        "currency": _read_setting(db, "quotation_currency", "INR"),
        "default_notes": _read_setting(db, "quotation_default_notes", ""),
        "footer": _read_setting(db, "quotation_footer", ""),
    }


@router.put("/api/admin/quotation-settings")
async def write_quotation_settings(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    _auth(request, write=True)
    body = await request.json()
    currency = _text(body.get("currency", "INR"), "Currency code", 3, True).upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise HTTPException(400, "Enter a three-letter currency code such as INR.")
    values = {
        "quotation_currency": currency,
        "quotation_default_notes": _text(body.get("default_notes", ""), "Default quotation notes", 2000),
        "quotation_footer": _text(body.get("footer", ""), "Quotation footer", 500),
    }
    for key, value in values.items():
        row = db.get(BusinessSetting, key)
        if row:
            row.value = value
        else:
            db.add(BusinessSetting(key=key, value=value))
    _commit(db)
    return {"currency": currency, "default_notes": values["quotation_default_notes"], "footer": values["quotation_footer"]}


@router.post("/api/leads", status_code=status.HTTP_201_CREATED)
async def create_website_lead(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    body = await request.json()
    if body.get("website"):
        return {"id": "", "message": "Thanks. We will get back to you."}
    import time

    from server import client_address

    host = client_address(request)
    recent = [at for at in _public_lead_attempts.get(host, []) if time.time() - at < 900]
    if len(recent) >= 10:
        raise HTTPException(429, "Too many enquiries were sent from this connection. Please try again later.")
    name = _text(body.get("name"), "Your name", 120, True)
    phone, _normalized = _phone(body.get("phone"))
    email = _text(body.get("email"), "Email address", 254)
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    lead = Lead(name=name, phone=phone, email=email, subject=_text(body.get("subject"), "Subject", 160), message=_text(body.get("message"), "Message", 5000),
                source="Website", status="New", notes="")
    recent.append(time.time())
    _public_lead_attempts[host] = recent
    db.add(lead)
    _commit(db)
    return {"id": str(lead.id), "message": "Thanks. We will get back to you."}


@router.get("/api/admin/leads")
def list_leads(request: Request, q: str = Query("", max_length=120), source: str = Query("", max_length=40), status_filter: str = Query("", alias="status"), page: int = Query(1, ge=1), per_page: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    query = select(Lead).options(selectinload(Lead.interested_products)).where(Lead.archived_at.is_(None))
    if q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(or_(Lead.name.ilike(pattern), Lead.phone.ilike(pattern), Lead.email.ilike(pattern)))
    if source:
        query = query.where(Lead.source == source)
    if status_filter:
        if status_filter not in LEAD_STATUSES:
            raise HTTPException(400, "Choose a valid lead status.")
        query = query.where(Lead.status == status_filter)
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    offset, limit = _as_page(page, per_page)
    rows = db.scalars(query.order_by(Lead.created_at.desc()).offset(offset).limit(limit)).unique().all()
    return {"records": [_lead_json(row) for row in rows], "total": total, "page": page, "per_page": per_page}


@router.post("/api/admin/leads", status_code=status.HTTP_201_CREATED)
async def create_manual_lead(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    source = _text(body.get("source", "Other"), "Lead source", 40, True)
    if source not in LEAD_SOURCES:
        raise HTTPException(400, "Choose a valid lead source.")
    name = _text(body.get("name"), "Customer name", 120, True)
    phone, _ = _phone(body.get("phone"))
    row = Lead(name=name, phone=phone, email=_text(body.get("email"), "Email", 254), subject=_text(body.get("subject"), "Subject", 160),
               message=_text(body.get("message"), "Enquiry", 3000), source=source,
               status="New", assigned_to=_text(body.get("assigned_to"), "Assigned staff", 80),
               notes=_text(body.get("notes"), "Notes", 3000))
    db.add(row)
    _commit(db)
    db.refresh(row)
    return _lead_json(row)


@router.put("/api/admin/leads/{lead_id}")
async def update_lead(lead_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    row = db.scalar(select(Lead).options(selectinload(Lead.interested_products)).where(Lead.id == _uuid(lead_id, "lead")))
    if not row:
        raise HTTPException(404, "Lead could not be found.")
    if "status" in body:
        if body["status"] not in LEAD_STATUSES:
            raise HTTPException(400, "Choose a valid lead status.")
        if body["status"] == "Converted" and not row.customer_id:
            raise HTTPException(409, "Create the customer record before marking this lead converted.")
        row.status = body["status"]
    if "source" in body:
        if body["source"] not in LEAD_SOURCES:
            raise HTTPException(400, "Choose a valid lead source.")
        row.source = body["source"]
    if "assigned_to" in body:
        row.assigned_to = _text(body["assigned_to"], "Assigned staff", 80)
    if "notes" in body:
        row.notes = _text(body["notes"], "Notes", 3000)
    _commit(db)
    return _lead_json(row)


@router.post("/api/admin/leads/{lead_id}/activities", status_code=status.HTTP_201_CREATED)
async def add_lead_activity(lead_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    lead = db.get(Lead, _uuid(lead_id, "lead"))
    if not lead:
        raise HTTPException(404, "Lead could not be found.")
    kind = _text(body.get("activity_type", "Note"), "Activity type", 30, True)
    if kind not in {"Call", "Message", "Visit", "Note"}:
        raise HTTPException(400, "Choose Call, Message, Visit, or Note.")
    activity = LeadActivity(lead_id=lead.id, activity_type=kind,
                            details=_text(body.get("details"), "Details", 2000, True),
                            created_by=_text(body.get("created_by", "Owner"), "Staff member", 80, True))
    db.add(activity)
    _commit(db)
    return {"id": str(activity.id), "lead_id": str(lead.id), "activity_type": kind,
            "details": activity.details, "created_at": _iso(activity.created_at)}


@router.get("/api/admin/leads/{lead_id}")
def get_lead(lead_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    lead = db.scalar(select(Lead).options(selectinload(Lead.interested_products)).where(Lead.id == _uuid(lead_id, "lead")))
    if not lead:
        raise HTTPException(404, "Lead could not be found.")
    data = _lead_json(lead)
    activities = db.scalars(select(LeadActivity).where(LeadActivity.lead_id == lead.id).order_by(LeadActivity.created_at.desc())).all()
    data["activities"] = [{"id": str(row.id), "activity_type": row.activity_type, "details": row.details,
                           "created_by": row.created_by, "created_at": _iso(row.created_at)} for row in activities]
    data["followups"] = [_follow_up_json(row) for row in db.scalars(select(FollowUp).where(FollowUp.lead_id == lead.id).order_by(FollowUp.due_at)).all()]
    return data


@router.post("/api/admin/leads/{lead_id}/convert")
def convert_lead(lead_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    lead = db.get(Lead, _uuid(lead_id, "lead"))
    if not lead:
        raise HTTPException(404, "Lead could not be found.")
    if lead.customer_id:
        return {"lead_id": str(lead.id), "customer": _customer_json(db.get(Customer, lead.customer_id)), "already_converted": True}
    _phone_value, normalized = _phone(lead.phone)
    customer = db.scalar(select(Customer).where(Customer.phone_normalized == normalized, Customer.archived_at.is_(None)))
    if not customer:
        customer = Customer(name=lead.name, phone=lead.phone, phone_normalized=normalized, email=lead.email)
        db.add(customer)
        db.flush()
    lead.customer_id = customer.id
    lead.status = "Converted"
    db.add(LeadActivity(lead_id=lead.id, activity_type="Note", details="Lead converted to customer.", created_by="Owner"))
    _commit(db)
    return {"lead_id": str(lead.id), "customer": _customer_json(customer), "already_converted": False}


def _parse_datetime(value: Any, label: str) -> datetime:
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise HTTPException(400, f"Enter a valid {label.lower()}.")
    if result.tzinfo is None:
        result = result.replace(tzinfo=INDIA_TZ)
    return result.astimezone(timezone.utc)


@router.get("/api/admin/followups")
def list_followups(request: Request, period: str = Query("open", pattern="^(open|today|overdue|upcoming|completed|all)$"), page: int = Query(1, ge=1), per_page: int = Query(50, ge=1, le=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request)
    now = datetime.now(INDIA_TZ)
    today_start = datetime.combine(now.date(), time.min, tzinfo=INDIA_TZ)
    tomorrow_start = today_start + timedelta(days=1)
    query = select(FollowUp)
    if period == "open":
        query = query.where(FollowUp.status == "Pending")
    elif period == "today":
        query = query.where(FollowUp.status == "Pending", FollowUp.due_at >= today_start, FollowUp.due_at < tomorrow_start)
    elif period == "overdue":
        query = query.where(FollowUp.status == "Pending", FollowUp.due_at < today_start)
    elif period == "upcoming":
        query = query.where(FollowUp.status == "Pending", FollowUp.due_at >= tomorrow_start)
    elif period == "completed":
        query = query.where(FollowUp.status == "Completed")
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    offset, limit = _as_page(page, per_page)
    rows = db.scalars(query.order_by(FollowUp.due_at).offset(offset).limit(limit)).all()
    return {"records": [_follow_up_json(row) for row in rows], "total": total,
            "page": page, "per_page": per_page, "period": period}


@router.post("/api/admin/followups", status_code=status.HTTP_201_CREATED)
async def create_followup(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    customer_id = _uuid(body["customer_id"], "customer") if body.get("customer_id") else None
    lead_id = _uuid(body["lead_id"], "lead") if body.get("lead_id") else None
    if not customer_id and not lead_id:
        raise HTTPException(400, "Choose a customer or lead for this follow-up.")
    if customer_id:
        _validate_customer_exists(db, customer_id)
    if lead_id and not db.get(Lead, lead_id):
        raise HTTPException(404, "Lead could not be found.")
    row = FollowUp(customer_id=customer_id, lead_id=lead_id,
                    assigned_to=_text(body.get("assigned_to"), "Assigned staff", 80),
                    due_at=_parse_datetime(body.get("due_at"), "Follow-up date"),
                    notes=_text(body.get("notes"), "Notes", 2000), status="Pending")
    db.add(row)
    _commit(db)
    db.refresh(row)
    return _follow_up_json(row)


@router.put("/api/admin/followups/{followup_id}")
async def update_followup(followup_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    _auth(request, write=True)
    body = await request.json()
    row = db.get(FollowUp, _uuid(followup_id, "follow-up"))
    if not row:
        raise HTTPException(404, "Follow-up could not be found.")
    if "due_at" in body:
        row.due_at = _parse_datetime(body["due_at"], "Follow-up date")
    if "notes" in body:
        row.notes = _text(body["notes"], "Notes", 2000)
    if "assigned_to" in body:
        row.assigned_to = _text(body["assigned_to"], "Assigned staff", 80)
    if "status" in body:
        if body["status"] not in FOLLOW_UP_STATUSES:
            raise HTTPException(400, "Choose a valid follow-up status.")
        row.status = body["status"]
        row.completed_at = datetime.now(timezone.utc) if row.status == "Completed" else None
    _commit(db)
    return _follow_up_json(row)
