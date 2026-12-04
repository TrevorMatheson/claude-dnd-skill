"""Plain pages: /healthz and the read-only game theme files."""
from flask import (Blueprint, abort, current_app, jsonify, render_template,
                   send_from_directory)
from flask_login import current_user
from werkzeug.security import safe_join

from . import db, game

bp = Blueprint("pages", __name__)


@bp.get("/")
def home():
    """The home screen (D9): a welcome page signed out; signed in, the campaign to
    continue, the campaigns and the cast (host view), or join-first (phone view)."""
    if not current_user.is_authenticated:
        return render_template("home.html")
    from .campaigns.routes import campaign_rows, last_played
    from .creation.routes import character_rows
    camps = campaign_rows(current_user.id)
    return render_template("home.html", campaigns=camps, recent=last_played(camps),
                           characters=character_rows(current_user.id))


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
