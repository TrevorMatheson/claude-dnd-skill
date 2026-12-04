"""Ended room codes (Phase 4 verify F1; spec AC11, D22).

A code the host ended on the site, or that the game ended or replaced, is
remembered here so /join/<CODE> keeps saying "That code has ended" on every
later visit, not "No game with that code". When rooms.new_code hands the same
code out again it is removed, and the code is live again.

Revision ID: 0007_ended_codes
Revises: 0006_rooms
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_ended_codes"
down_revision = "0006_rooms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ended_codes",
        sa.Column("code", sa.String(8), primary_key=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ended_codes")
