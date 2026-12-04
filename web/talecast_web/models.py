"""Database tables. Plain SQLAlchemy 2.0; JSON columns work on SQLite and Postgres."""
import datetime as dt

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    age_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Guest(Base):
    __tablename__ = "guests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Character(Base):
    """A player's character (spec D12). data = {"choices": draft, "built": character}.

    Owned by a user or a guest. No ruleset column: the ruleset belongs to the
    campaign, not the character (D17).
    """
    __tablename__ = "characters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    owner_guest_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("guests.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    premade_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                    onupdate=_now)


class ApiKey(Base):
    """An account's own Claude API key (spec D43), Fernet-encrypted (secrets.py).

    One per account; deleting the account deletes it (ON DELETE CASCADE).
    Only last4 is ever shown.
    """
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    secret: Mapped[str] = mapped_column(Text, nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Campaign(Base):
    """A campaign record (spec D13). Its world files stay in `folder` under the
    campaigns dir. settings = what the host picked; applied_settings = what was
    last written to state.md (D35: edits apply at the next session start)."""
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    folder: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), nullable=False)
    length: Mapped[str] = mapped_column(String(16), nullable=False)
    ruleset: Mapped[str] = mapped_column(String(8), nullable=False)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)
    applied_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    room_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    code_started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True),
                                                                nullable=True)
    last_session_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True),
                                                                nullable=True)
    imported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Membership(Base):
    """A character in a campaign: its file is characters/<md_name>.md there (D12)."""
    __tablename__ = "memberships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    character_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    md_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Who holds the seat: "user:<id>" or "guest:<key>" (S14). None: nobody yet.
    identity: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    seated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EndedCode(Base):
    """A room code that has ended (verify F1): /join/<CODE> says so on every
    visit until rooms.new_code issues the code again. Stored upper case."""
    __tablename__ = "ended_codes"

    code: Mapped[str] = mapped_column(String(8), primary_key=True)
    ended_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ImportRun(Base):
    """One run of the one-time import of existing campaigns (D14, AC10).

    While no row exists, the first loopback sign-in or sign-up imports the
    campaign folders for that account; afterwards only the CLI imports."""
    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ran_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
