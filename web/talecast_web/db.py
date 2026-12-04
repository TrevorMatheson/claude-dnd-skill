"""The engine, sessions and migrations."""
import pathlib

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

WEB_DIR = pathlib.Path(__file__).resolve().parents[1]
ALEMBIC_INI = WEB_DIR / "alembic.ini"
MIGRATIONS = WEB_DIR / "migrations"


def make_engine(url: str) -> sa.Engine:
    if url.startswith("sqlite:"):
        db_file = url.split(":///", 1)[-1]
        if db_file and db_file != ":memory:":
            pathlib.Path(db_file).parent.mkdir(parents=True, exist_ok=True)
        engine = sa.create_engine(url, connect_args={"check_same_thread": False})

        @sa.event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return engine
    return sa.create_engine(url, pool_pre_ping=True)


def alembic_config(url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(engine: sa.Engine, url: str) -> None:
    """alembic upgrade head, on this engine's connection."""
    cfg = alembic_config(url)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")


def init_app(app) -> None:
    url = app.config["MYDM_DATABASE_URL"]
    engine = make_engine(url)
    if app.config["MYDM_AUTO_MIGRATE"]:
        upgrade(engine, url)
    app.config["MYDM_ENGINE"] = engine
    app.extensions["talecast_db"] = engine
    app.extensions["talecast_sessions"] = sessionmaker(bind=engine, expire_on_commit=False)


def check(engine: sa.Engine) -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
        return True
    except Exception:
        return False
