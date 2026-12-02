"""Campaigns and memberships (plan S9; spec D13).

Revision ID: 0004_campaigns
Revises: 0003_api_keys
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_campaigns"
down_revision = "0003_api_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("owner_id", sa.Integer,
                  sa.ForeignKey("users.id", name="fk_campaigns_owner", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("folder", sa.String(64), nullable=False),
        sa.Column("difficulty", sa.String(16), nullable=False),
        sa.Column("length", sa.String(16), nullable=False),
        sa.Column("ruleset", sa.String(8), nullable=False),
        sa.Column("settings", sa.JSON, nullable=False),
        sa.Column("applied_settings", sa.JSON, nullable=True),
        sa.Column("room_code", sa.String(8), nullable=True),
        sa.Column("code_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_session_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("imported", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("folder", name="uq_campaigns_folder"),
    )
    op.create_index("ix_campaigns_owner_id", "campaigns", ["owner_id"])
    op.create_table(
        "memberships",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("campaign_id", sa.Integer,
                  sa.ForeignKey("campaigns.id", name="fk_memberships_campaign",
                                ondelete="CASCADE"),
                  nullable=False),
        sa.Column("character_id", sa.Integer,
                  sa.ForeignKey("characters.id", name="fk_memberships_character",
                                ondelete="SET NULL"),
                  nullable=True),
        sa.Column("md_name", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_memberships_campaign_id", "memberships", ["campaign_id"])


def downgrade() -> None:
    op.drop_index("ix_memberships_campaign_id", table_name="memberships")
    op.drop_table("memberships")
    op.drop_index("ix_campaigns_owner_id", table_name="campaigns")
    op.drop_table("campaigns")
