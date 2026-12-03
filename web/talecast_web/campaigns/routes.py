"""Campaign pages: list, create, "Shape your game" settings, delete, start
(plan S9; spec D8, D10, D13, D28-D35, AC9, AC15).

Every route needs a signed-in user; every POST needs the CSRF token (form
posts: the hidden csrf_token field; JSON posts: the X-CSRFToken header). The
sign-in check runs first, so a signed-out POST gets 401, not a CSRF error.

Only the owner sees, edits, deletes or starts a campaign (D8). Deleting
removes the record only; the folder stays on disk. Saving settings stores
Campaign.settings only: state.md is written at session start (S14) and a
rating change at once (S18), per D35.
"""

import sqlalchemy as sa
from flask import (Blueprint, abort, current_app, flash, get_flashed_messages, jsonify,
                   redirect, render_template, request)
from flask_login import current_user

from .. import csrf, game
from ..models import Campaign, Membership
from . import files
from . import settings as st

bp = Blueprint("campaigns", __name__, url_prefix="/campaigns")
csrf.exempt(bp)   # checked in _guard(), after the sign-in check

MAX_NAME = 120
LIMIT_CHOICES = (30, 45, 60, 90, 120, 180, 240, 300)
LENGTH_LABELS = {"one-shot": "One-shot (one session)", "short": "Short (3–5 sessions)",
                 "ongoing": "Ongoing"}
DIFFICULTY_LABELS = {"easy": "Easy", "standard": "Standard", "hard": "Hard", "deadly": "Deadly"}
TONE_LABELS = {"silly": "Silly", "lighthearted": "Lighthearted", "serious": "Serious",
               "dark": "Dark"}
FOCUS_LABELS = {"combat": "Combat", "mystery": "Mystery", "exploration": "Exploration",
                "intrigue": "Intrigue", "romance": "Romance"}
RATING_HELP = {
    "kids": "No crude jokes, no gore, no dark tone.",
    "teen": "PG-13: a little swearing and mess, nothing on screen.",
    "adult": "Crude humour allowed, never explicit.",
}


@bp.before_request
def _guard():
    if not current_user.is_authenticated:
        if request.method == "GET":
            from ..auth import login_manager
            return login_manager.unauthorized()
        return jsonify({"errors": [{"field": "", "code": "signed_out",
                                    "message": "Sign in first."}]}), 401
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        csrf.protect()
    return None


def _sessions():
    return current_app.extensions["talecast_sessions"]


def _uid() -> int:
    return int(current_user.id)


def _owned(session, cid) -> Campaign:
    camp = session.get(Campaign, cid)
    if camp is None:
        abort(404)
    if camp.owner_id != _uid():
        abort(403)
    return camp


# ── page data ───────────────────────────────────────────────────────────────

def _limit_choices(current):
    out = list(LIMIT_CHOICES)
    if isinstance(current, int) and not isinstance(current, bool) and current not in out:
        out.append(current)
        out.sort()
    return out


def _display(settings):
    """The settings with every key present and lists as lists, for the form."""
    s = st.defaults()
    if isinstance(settings, dict):
        s.update(settings)
    for key in ("focus", "mechanics"):
        if not isinstance(s.get(key), list):
            s[key] = []
    r = s.get("response")
    s["response"] = dict(st.defaults()["response"], **(r if isinstance(r, dict) else {}))
    return s


def _form_ctx(settings, **extra):
    s = _display(settings)
    voices = st.voices()
    ctx = dict(
        s=s, tones=st.TONES, tone_labels=TONE_LABELS, focuses=st.FOCUSES,
        focus_labels=FOCUS_LABELS, ratings=st.RATINGS, rating_labels=st.RATING_LABELS,
        rating_help=RATING_HELP, setting_choices=st.SETTINGS, mechanics=st.MECHANICS,
        voices=voices, limit_choices=_limit_choices(s["response"].get("limit")),
        difficulties=st.DIFFICULTIES, difficulty_labels=DIFFICULTY_LABELS,
        lengths=st.LENGTHS, length_labels=LENGTH_LABELS, rulesets=st.RULESETS,
        max_other=st.MAX_OTHER, max_custom=st.MAX_CUSTOM,
        errors=[], error_fields=set(), notices=get_flashed_messages(),
    )
    ctx.update(extra)
    ctx["error_fields"] = {e.get("field") for e in ctx["errors"]}
    return ctx


def _last_date(camp):
    date = files.last_session(game.campaigns_dir() / camp.folder / "state.md")
    if date:
        return date
    if camp.last_session_at:
        return camp.last_session_at.date().isoformat()
    return None


# ── list and new ────────────────────────────────────────────────────────────

def campaign_rows(uid):
    """The account's campaigns as list rows, newest first (also used by the home page)."""
    with _sessions()() as s:
        camps = list(s.scalars(sa.select(Campaign).where(Campaign.owner_id == uid)
                               .order_by(Campaign.created_at.desc(), Campaign.id.desc())))
        members = {}
        if camps:
            for m in s.scalars(sa.select(Membership).where(
                    Membership.campaign_id.in_([c.id for c in camps]))
                    .order_by(Membership.id)):
                members.setdefault(m.campaign_id, []).append(m.md_name)
    rows = []
    for c in camps:
        folder = game.campaigns_dir() / c.folder
        settings = c.settings or {}
        rows.append({
            "id": c.id, "name": c.name, "folder": c.folder, "ruleset": c.ruleset,
            "party": files.party(folder, members.get(c.id, [])),
            "last": _last_date(c),
            "missing": not folder.is_dir(),
            "rating": st.RATING_LABELS.get(settings.get("rating"), ""),
            "tone": TONE_LABELS.get(settings.get("tone"), ""),
            "setting": settings.get("setting"),
        })
    return rows


def last_played(rows):
    """The row to continue: the most recently played, else the newest."""
    played = [r for r in rows if r["last"]]
    if played:
        return max(played, key=lambda r: r["last"])
    return rows[0] if rows else None


@bp.get("")
def index():
    rows = campaign_rows(_uid())
    recent = last_played(rows)
    return render_template("campaigns/list.html", campaigns=rows,
                           recent_id=recent["id"] if recent and recent["last"] else None,
                           notices=get_flashed_messages())


@bp.get("/new")
def new():
    return render_template("campaigns/new.html",
                           **_form_ctx(st.defaults(), meta=_meta_defaults()))


def _meta_defaults():
    return {"name": "", "difficulty": "standard", "length": "short", "ruleset": "2024"}


def _meta_from(form):
    return {k: (form.get(k) or "").strip() for k in ("name", "difficulty", "length", "ruleset")}


def _meta_errors(meta):
    errors = []
    name = meta["name"]
    if not name:
        errors.append(st._err("name", "required", "Give the campaign a name."))
    elif len(name) > MAX_NAME:
        errors.append(st._err("name", "too_long", f"Keep the name to {MAX_NAME} characters."))
    else:
        try:
            files.folder_name(name)
        except ValueError:
            errors.append(st._err("name", "no_letters", "Use at least one letter or number in the name."))
    if meta["difficulty"] not in st.DIFFICULTIES:
        errors.append(st._err("difficulty", "not_allowed", "Pick a difficulty."))
    if meta["length"] not in st.LENGTHS:
        errors.append(st._err("length", "not_allowed", "Pick a length."))
    if meta["ruleset"] not in st.RULESETS:
        errors.append(st._err("ruleset", "not_allowed", "Pick the 2014 or 2024 rules."))
    return errors


def _taken(_meta=None):
    return st._err("name", "taken",
                   "That name is already used by a campaign folder. Pick another name.")


@bp.post("")
def create():
    meta = _meta_from(request.form)
    settings = st.parse_form(request.form)
    errors = _meta_errors(meta) + st.validate(settings)

    def again(errs):
        return render_template("campaigns/new.html",
                               **_form_ctx(settings, meta=meta, errors=errs)), 400

    if errors:
        return again(errors)
    folder = files.folder_name(meta["name"])
    with _sessions()() as s:
        used = s.scalar(sa.select(sa.func.count()).select_from(Campaign)
                        .where(sa.func.lower(Campaign.folder) == folder.lower()))
    if used or (game.campaigns_dir() / folder).exists():
        return again([_taken(meta)])
    try:
        path = files.create_folder(folder, name=meta["name"], ruleset=meta["ruleset"],
                                   difficulty=meta["difficulty"], length=meta["length"],
                                   settings=settings)
    except FileExistsError:
        return again([_taken(meta)])
    try:
        with _sessions()() as s:
            camp = Campaign(owner_id=_uid(), name=meta["name"], folder=folder,
                            difficulty=meta["difficulty"], length=meta["length"],
                            ruleset=meta["ruleset"], settings=settings,
                            applied_settings=settings, imported=False)
            s.add(camp)
            s.commit()
            cid = camp.id
    except sa.exc.IntegrityError:
        import shutil
        shutil.rmtree(path, ignore_errors=True)   # we made it a moment ago
        return again([_taken(meta)])
    flash("Campaign created. The DM builds the world from these settings at the first session.")
    return redirect(f"/campaigns/{cid}", code=303)


# ── edit, delete, start ─────────────────────────────────────────────────────

def _edit_page(camp, settings, errors=(), status=200):
    meta = {"name": camp.name, "difficulty": camp.difficulty, "length": camp.length,
            "ruleset": camp.ruleset}
    pending = (camp.applied_settings or None) != (camp.settings or None)
    return render_template("campaigns/edit.html",
                           **_form_ctx(settings, meta=meta, errors=list(errors), camp=camp,
                                       pending=pending,
                                       folder_path=str(game.campaigns_dir() / camp.folder))), status


@bp.get("/<int:cid>")
def edit(cid):
    with _sessions()() as s:
        camp = _owned(s, cid)
    return _edit_page(camp, camp.settings)


@bp.post("/<int:cid>")
def save(cid):
    settings = st.parse_form(request.form)
    with _sessions()() as s:
        camp = _owned(s, cid)
        errors = st.validate(settings)
        if errors:
            return _edit_page(camp, settings, errors, 400)
        camp.settings = settings
        s.commit()
    flash("Saved. The changes reach the DM when the next session starts.")
    return redirect(f"/campaigns/{cid}", code=303)


@bp.post("/<int:cid>/delete")
def delete(cid):
    with _sessions()() as s:
        camp = _owned(s, cid)
        name, folder = camp.name, camp.folder
        s.execute(sa.delete(Membership).where(Membership.campaign_id == cid))
        s.execute(sa.delete(Campaign).where(Campaign.id == cid))
        s.commit()
    flash(f"“{name}” was removed from the site. Its folder ({folder}) is still on disk.")
    return redirect("/campaigns", code=303)


@bp.post("/<int:cid>/start")
def start(cid):
    with _sessions()() as s:
        _owned(s, cid)
    flash("Sessions arrive in the next phase.")
    return redirect(f"/campaigns/{cid}", code=303)


# ── live checks as the host types (D33) ─────────────────────────────────────

def _check(settings, ruleset):
    merged = st.defaults()
    merged.update(settings)
    return jsonify({"warnings": st.clashes(settings, ruleset),
                    "errors": st.validate(merged)})


def _body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("settings"), dict):
        return None
    return body


@bp.post("/settings/check")
def check_new():
    body = _body()
    if body is None or body.get("ruleset") not in st.RULESETS:
        return jsonify({"error": "Send {settings: {...}, ruleset: 2014|2024}."}), 400
    return _check(body["settings"], body["ruleset"])


@bp.post("/<int:cid>/settings/check")
def check_campaign(cid):
    with _sessions()() as s:
        camp = _owned(s, cid)
    body = _body()
    if body is None:
        return jsonify({"error": "Send {settings: {...}}."}), 400
    return _check(body["settings"], camp.ruleset)
