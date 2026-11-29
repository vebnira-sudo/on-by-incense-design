"""Add basic delivery scheduling and confirmation fields to sales orders.

Revision ID: 0005_delivery_tracking
Revises: 0004_order_payments
"""

from alembic import op
import sqlalchemy as sa


revision = "0005_delivery_tracking"
down_revision = "0004_order_payments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("store_orders")}
    if "delivery_status" not in columns:
        op.add_column("store_orders", sa.Column("delivery_status", sa.String(length=30), nullable=False, server_default="Pending"))
    if "scheduled_delivery_date" not in columns:
        op.add_column("store_orders", sa.Column("scheduled_delivery_date", sa.Date(), nullable=True))
    if "delivered_at" not in columns:
        op.add_column("store_orders", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
    if "delivery_confirmation" not in columns:
        op.add_column("store_orders", sa.Column("delivery_confirmation", sa.Text(), nullable=False, server_default=""))

    # Existing order status already said Delivered; preserve that fact in the
    # more specific delivery field without inventing a delivery timestamp.
    op.execute(sa.text("UPDATE store_orders SET delivery_status = 'Delivered' WHERE status = 'Delivered' AND delivery_status = 'Pending'"))

    inspector = sa.inspect(op.get_bind())
    checks = {constraint.get("name") for constraint in inspector.get_check_constraints("store_orders")}
    if "ck_store_orders_delivery_status" not in checks:
        op.create_check_constraint(
            "ck_store_orders_delivery_status", "store_orders",
            "delivery_status IN ('Pending','Scheduled','Out for Delivery','Delivered','Failed','Rescheduled')",
        )


def downgrade() -> None:
    raise RuntimeError("Destructive schema downgrades are disabled. Restore from a verified backup or write a forward migration.")
