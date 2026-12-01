"""Plain pages: /healthz and the read-only game theme files."""
from flask import (Blueprint, abort, current_app, jsonify, render_template,
                   send_from_directory)
from werkzeug.security import safe_join

from . import db, game

bp = Blueprint("pages", __name__)


@bp.get("/")
def home():
    """The home screen (D9). S3 fills in the phone, host and signed-out options."""
    return render_template("home.html")


@bp.get("/healthz")
def healthz():
    ok = db.check(current_app.config["MYDM_ENGINE"])
    return jsonify({"ok": ok, "db": "ok" if ok else "down"}), (200 if ok else 503)


@bp.route("/game-static/<path:filename>", methods=["GET", "HEAD"])
def game_static(filename):
    """The game's theme and shared scripts, served read-only (D4, D11)."""
    if "\\" in filename or safe_join(str(game.DISPLAY_STATIC), filename) is None:
        abort(404)
    return send_from_directory(game.DISPLAY_STATIC, filename)
