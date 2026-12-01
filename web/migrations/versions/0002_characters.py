"""Characters.

Revision ID: 0002_characters
Revises: 0001_users
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_characters"
down_revision = "0001_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "characters",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("owner_user_id", sa.Integer,
                  sa.ForeignKey("users.id", name="fk_characters_owner_user", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("owner_guest_id", sa.Integer,
                  sa.ForeignKey("guests.id", name="fk_characters_owner_guest", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("premade_key", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_characters_owner_user_id", "characters", ["owner_user_id"])
    op.create_index("ix_characters_owner_guest_id", "characters", ["owner_guest_id"])


def downgrade() -> None:
    op.drop_index("ix_characters_owner_guest_id", table_name="characters")
    op.drop_index("ix_characters_owner_user_id", table_name="characters")
    op.drop_table("characters")
