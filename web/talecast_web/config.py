"""Every site setting comes from the environment, with laptop defaults.

Precedence: the dict passed to create_app(), then MYDM_* environment
variables, then the defaults below. Nothing is written into the code folder.
"""
import os
import secrets

from . import game

ENV_KEYS = (
    "MYDM_DATABASE_URL",
    "MYDM_SECRET_KEY",
    "MYDM_AUTO_MIGRATE",
    "MYDM_HOST",
    "MYDM_PORT",
    "MYDM_GAME_URL",
    "MYDM_GAME_PUBLIC_URL",
    "MYDM_PUBLIC_URL",
    "MYDM_COOKIE_SECURE",
    "MYDM_COMPANION",
    "MYDM_SECRETS_KEY",
    "MYDM_SHARED_SECRET",
)


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def default_database_url() -> str:
    folder = game.data_root() / "web"
    folder.mkdir(parents=True, exist_ok=True)
    return "sqlite:///" + (folder / "mydm.db").as_posix()


def _stored_secret_key() -> str:
    """A key made once and kept in the runtime folder, never in the repo."""
    path = game.runtime_dir() / ".mydm_web_key"
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # another process made it first
        return path.read_text(encoding="utf-8").strip()
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


def load(overrides=None) -> dict:
    cfg = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
    cfg.update(overrides or {})
    if not cfg.get("MYDM_DATABASE_URL"):
        cfg["MYDM_DATABASE_URL"] = default_database_url()
    cfg.setdefault("MYDM_AUTO_MIGRATE", "1")
    cfg.setdefault("MYDM_HOST", "0.0.0.0")
    cfg.setdefault("MYDM_PORT", "5000")
    cfg.setdefault("MYDM_GAME_URL", "http://127.0.0.1:5001")
    cfg.setdefault("MYDM_COOKIE_SECURE", "0")
    cfg.setdefault("MYDM_COMPANION", "cli")
    if not cfg.get("MYDM_SECRET_KEY"):
        cfg["MYDM_SECRET_KEY"] = _stored_secret_key()
    cfg["MYDM_AUTO_MIGRATE"] = _truthy(cfg["MYDM_AUTO_MIGRATE"])
    cfg["MYDM_COOKIE_SECURE"] = _truthy(cfg["MYDM_COOKIE_SECURE"])
    cfg["SECRET_KEY"] = cfg["MYDM_SECRET_KEY"]
    return cfg
