"""Talecast's site: accounts, characters, campaigns and room codes (spec 2026-11-29)."""
import pathlib

from flask import Flask
from flask_wtf.csrf import CSRFProtect

from . import config as _config
from . import db

WEB_DIR = pathlib.Path(__file__).resolve().parents[1]

csrf = CSRFProtect()


def create_app(config=None) -> Flask:
    app = Flask(__name__, template_folder=str(WEB_DIR / "templates"),
                static_folder=str(WEB_DIR / "static"))
    app.config.update(_config.load(config))
    # The site's own cookie name: the game server on :5001 shares cookies with
    # this host, so the names must never overlap (plan, Risks).
    app.config.update(
        SESSION_COOKIE_NAME="mydm_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=app.config["MYDM_COOKIE_SECURE"],
        REMEMBER_COOKIE_NAME="mydm_remember",
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE="Lax",
        REMEMBER_COOKIE_SECURE=app.config["MYDM_COOKIE_SECURE"],
    )
    db.init_app(app)
    csrf.init_app(app)

    from . import art
    art.init_app(app)

    from .auth import bp as auth_bp, login_manager
    login_manager.init_app(app)
    app.register_blueprint(auth_bp)

    from .pages import bp as pages_bp
    app.register_blueprint(pages_bp)

    from .creation.routes import bp as characters_bp
    app.register_blueprint(characters_bp)

    from .campaigns.routes import bp as campaigns_bp
    app.register_blueprint(campaigns_bp)

    from .voices import bp as voices_bp
    app.register_blueprint(voices_bp)

    from .account import bp as account_bp
    app.register_blueprint(account_bp)

    from . import game
    from .rooms import bp as rooms_bp
    # The game server's /session client. Routes read it from here on every
    # request, so tests can put a fake in its place.
    app.extensions["talecast_game"] = game.GameClient(
        app.config["MYDM_GAME_URL"],
        lambda: app.config.get("MYDM_SHARED_SECRET") or game.shared_secret())
    app.register_blueprint(rooms_bp)

    from .companion import make_backend
    from .companion.routes import bp as companion_bp
    app.extensions["talecast_companion"] = make_backend(app.config["MYDM_COMPANION"])
    app.register_blueprint(companion_bp)
    return app
