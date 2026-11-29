"""Add order payment history and currency snapshot.

Revision ID: 0004_order_payments
Revises: 0003_quote_sales_order
"""

from alembic import op
import sqlalchemy as sa


revision = "0004_order_payments"
down_revision = "0003_quote_sales_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    order_columns = {column["name"] for column in inspector.get_columns("store_orders")}
    if "currency" not in order_columns:
        op.add_column("store_orders", sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"))

    inspector = sa.inspect(op.get_bind())
    if "order_payments" not in inspector.get_table_names():
        op.create_table(
            "order_payments",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("order_id", sa.String(length=32), nullable=False),
            sa.Column("idempotency_key", sa.String(length=36), nullable=False),
            sa.Column("amount", sa.Numeric(14, 2), nullable=False),
            sa.Column("method", sa.String(length=40), nullable=False),
            sa.Column("reference", sa.String(length=120), server_default="", nullable=False),
            sa.Column("notes", sa.String(length=500), server_default="", nullable=False),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("recorded_by", sa.String(length=80), server_default="Owner", nullable=False),
            sa.CheckConstraint("amount > 0", name="ck_order_payments_amount_positive"),
            sa.ForeignKeyConstraint(["order_id"], ["store_orders.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("idempotency_key", name="uq_order_payments_idempotency_key"),
        )
        op.create_index("ix_order_payments_order_recorded", "order_payments", ["order_id", "recorded_at"])


def downgrade() -> None:
    raise RuntimeError("Destructive schema downgrades are disabled. Restore from a verified backup or write a forward migration.")
