"""Room codes: who holds each campaign character (plan S14; spec D12, D24).

A Membership gains the identity that holds its seat ("user:<id>" or
"guest:<key>") and when it was last handed to the game, so re-entering the
code can offer "Back to your seat as <Name>" first.

Revision ID: 0006_rooms
Revises: 0005_import_run
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_rooms"
down_revision = "0005_import_run"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("memberships") as batch:
        batch.add_column(sa.Column("identity", sa.String(80), nullable=True))
        batch.add_column(sa.Column("seated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_memberships_identity", "memberships", ["identity"])


def downgrade() -> None:
    op.drop_index("ix_memberships_identity", table_name="memberships")
    with op.batch_alter_table("memberships") as batch:
        batch.drop_column("seated_at")
        batch.drop_column("identity")
