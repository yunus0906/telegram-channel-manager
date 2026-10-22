"""Add reviewed public API content, credentials and access records.

Revision ID: 0002_public_api
Revises: 0001_initial
"""
import sqlalchemy as sa
from alembic import op

revision = "0002_public_api"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("api_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("api_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), unique=True),
        sa.Column("source_fingerprint", sa.String(64)),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("links", sa.JSON(), nullable=False),
        sa.Column("content_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_type", sa.String(20), nullable=False),
        sa.Column("media_name", sa.String(255)),
        sa.Column("media_mime", sa.String(255)),
        sa.Column("media_size", sa.BigInteger()),
        sa.Column("media_checksum", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_api_items_time", "api_items", ["content_time", "id"])
    op.create_table("api_item_groups",
        sa.Column("item_id", sa.String(36), sa.ForeignKey("api_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("api_groups.id", ondelete="CASCADE"), primary_key=True))
    op.create_index("ix_api_item_groups_group", "api_item_groups", ["group_id", "item_id"])
    op.create_table("api_review_decisions",
        sa.Column("source_message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("api_clients",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("allowed_origins", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("api_client_groups",
        sa.Column("client_id", sa.String(36), sa.ForeignKey("api_clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("api_groups.id", ondelete="CASCADE"), primary_key=True))
    op.create_table("api_access_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("api_clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origin", sa.String(255), nullable=False),
        sa.Column("group_ids", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_api_tokens_expires", "api_access_tokens", ["expires_at"])
    op.create_table("api_access_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("api_clients.id", ondelete="SET NULL")),
        sa.Column("client_name", sa.String(120), nullable=False),
        sa.Column("group_slug", sa.String(64)),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_api_logs_created", "api_access_logs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_api_logs_created", table_name="api_access_logs")
    op.drop_table("api_access_logs")
    op.drop_index("ix_api_tokens_expires", table_name="api_access_tokens")
    op.drop_table("api_access_tokens")
    op.drop_table("api_client_groups")
    op.drop_table("api_clients")
    op.drop_table("api_review_decisions")
    op.drop_index("ix_api_item_groups_group", table_name="api_item_groups")
    op.drop_table("api_item_groups")
    op.drop_index("ix_api_items_time", table_name="api_items")
    op.drop_table("api_items")
    op.drop_table("api_groups")
