"""MyDM's site: accounts, characters, campaigns and room codes (spec 2026-11-29)."""
import pathlib

from flask import Flask

from . import config as _config
from . import db

WEB_DIR = pathlib.Path(__file__).resolve().parents[1]


def create_app(config=None) -> Flask:
    app = Flask(__name__, template_folder=str(WEB_DIR / "templates"),
                static_folder=str(WEB_DIR / "static"))
    app.config.update(_config.load(config))
    db.init_app(app)

    from .pages import bp as pages_bp
    app.register_blueprint(pages_bp)
    return app
