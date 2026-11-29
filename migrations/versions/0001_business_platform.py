"""Create the initial business platform schema.

Revision ID: 0001_business_platform
Revises:
"""
from alembic import op

from models import Base


revision = "0001_business_platform"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # create_all only creates missing tables and indexes. It never drops or resets data.
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    raise RuntimeError("Destructive schema downgrades are disabled. Restore from a verified backup or write a forward migration.")
