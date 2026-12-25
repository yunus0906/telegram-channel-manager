"""Drop unused message raw_metadata column.

Revision ID: 0003_drop_raw_metadata
Revises: 0002_public_api
"""
import sqlalchemy as sa
from alembic import op

revision = "0003_drop_raw_metadata"
down_revision = "0002_public_api"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("messages", "raw_metadata")


def downgrade() -> None:
    op.add_column("messages", sa.Column("raw_metadata", sa.JSON(), nullable=False, server_default=sa.text("(JSON_OBJECT())")))
