"""Link an accepted quotation to its sales order.

Revision ID: 0003_quote_sales_order
Revises: 0002_admin_catalog_refinement
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_quote_sales_order"
down_revision = "0002_admin_catalog_refinement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("store_orders")}
    if "quotation_id" not in columns:
        op.add_column(
            "store_orders",
            sa.Column("quotation_id", sa.Uuid(), nullable=True),
        )

    inspector = sa.inspect(op.get_bind())
    foreign_keys = {key.get("name") for key in inspector.get_foreign_keys("store_orders")}
    if "fk_store_orders_quotation_id_quotations" not in foreign_keys:
        op.create_foreign_key(
            "fk_store_orders_quotation_id_quotations",
            "store_orders", "quotations", ["quotation_id"], ["id"],
            ondelete="RESTRICT",
        )

    inspector = sa.inspect(op.get_bind())
    unique_constraints = {constraint.get("name") for constraint in inspector.get_unique_constraints("store_orders")}
    if "uq_store_orders_quotation_id" not in unique_constraints:
        op.create_unique_constraint("uq_store_orders_quotation_id", "store_orders", ["quotation_id"])


def downgrade() -> None:
    raise RuntimeError("Destructive schema downgrades are disabled. Restore from a verified backup or write a forward migration.")
