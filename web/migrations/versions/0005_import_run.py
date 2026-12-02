"""The one-time import of existing campaigns (plan S12; spec D14, AC10).

Revision ID: 0005_import_run
Revises: 0004_campaigns
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_import_run"
down_revision = "0004_campaigns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "import_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("owner_id", sa.Integer,
                  sa.ForeignKey("users.id", name="fk_import_runs_owner", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ran_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("import_runs")
