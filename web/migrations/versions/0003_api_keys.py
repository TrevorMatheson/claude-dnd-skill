"""Each account's own Claude API key, encrypted (spec D43).

Revision ID: 0003_api_keys
Revises: 0002_characters
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_api_keys"
down_revision = "0002_characters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer,
                  sa.ForeignKey("users.id", name="fk_api_keys_user", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("secret", sa.Text, nullable=False),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", name="uq_api_keys_user"),
    )


def downgrade() -> None:
    op.drop_table("api_keys")
