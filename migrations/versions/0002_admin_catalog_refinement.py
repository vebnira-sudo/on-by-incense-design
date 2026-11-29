"""Add optional catalog details for showroom products.

Revision ID: 0002_admin_catalog_refinement
Revises: 0001_business_platform
"""

from alembic import op
import sqlalchemy as sa


revision = "0002_admin_catalog_refinement"
down_revision = "0001_business_platform"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fresh installations may already have these columns because the original
    # baseline creates missing tables from current metadata. Existing installs
    # receive only the missing, additive columns.
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("products")}
    if "dimensions" not in columns:
        op.add_column("products", sa.Column("dimensions", sa.String(length=180), nullable=False, server_default=""))
    if "materials" not in columns:
        op.add_column("products", sa.Column("materials", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    raise RuntimeError("Destructive schema downgrades are disabled. Restore from a verified backup or write a forward migration.")
