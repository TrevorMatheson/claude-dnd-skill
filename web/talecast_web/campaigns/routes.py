"""Campaign pages: list, create, "Shape your game" settings, delete, start
(plan S9; spec D8, D10, D13, D28-D35, AC9, AC15).

Every route needs a signed-in user; every POST needs the CSRF token (form
posts: the hidden csrf_token field; JSON posts: the X-CSRFToken header). The
sign-in check runs first, so a signed-out POST gets 401, not a CSRF error.

Only the owner sees, edits, deletes or starts a campaign (D8). Deleting
removes the record only; the folder stays on disk. Saving settings stores
Campaign.settings only: state.md is written at session start (S14) and a
rating change at once (S18), per D35.

Resume (POST /<id>/start) copies settings to applied_settings, writes them to
state.md and display.json, makes a room code and starts the game server's
session (S14). When the game isn't running it says so (502) and writes nothing.
"""

import datetime as dt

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

def _edit_page(camp, settings, errors=(), status=200, game_unreachable=False):
    meta = {"name": camp.name, "difficulty": camp.difficulty, "length": camp.length,
            "ruleset": camp.ruleset}
    pending = (camp.applied_settings or None) != (camp.settings or None)
    with _sessions()() as s:
        members = [{"id": m.id, "name": m.md_name, "seated": bool(m.identity)}
                   for m in s.scalars(sa.select(Membership)
                                      .where(Membership.campaign_id == camp.id)
                                      .order_by(Membership.id))]
    return render_template("campaigns/edit.html",
                           **_form_ctx(settings, meta=meta, errors=list(errors), camp=camp,
                                       pending=pending, members=members,
                                       game_unreachable=game_unreachable,
                                       folder_path=str(game.campaigns_dir() / camp.folder))), status


@bp.get("/<int:cid>")
def edit(cid):
    from .. import rooms
    with _sessions()() as s:
        camp = _owned(s, cid)
        # Phase 5 verify F2: a session the game ended stops showing as running.
        unreachable = rooms.check_running(s, camp)
    return _edit_page(camp, camp.settings, game_unreachable=unreachable)


@bp.post("/<int:cid>")
def save(cid):
    settings = st.parse_form(request.form)
    with _sessions()() as s:
        camp = _owned(s, cid)
        errors = st.validate(settings)
        if errors:
            return _edit_page(camp, settings, errors, 400)
        camp.settings = settings
        applied = dict(camp.applied_settings or {})
        rating = settings.get("rating")
        rating_now = rating != applied.get("rating") and bool(applied or camp.room_code)
        if rating_now:   # D35: the content rating applies at once; the rest waits for Resume
            state = game.campaigns_dir() / camp.folder / "state.md"
            if state.is_file():
                files.write_rating_line(state, st.rating_line(rating))
            applied["rating"] = rating
            camp.applied_settings = applied
        live = bool(camp.room_code)
        s.commit()
    if not rating_now:
        flash("Saved. The changes reach the DM when the next session starts.")
    elif not live:
        flash("Saved. The new content rating is in the campaign's files now; "
              "other changes reach the DM when the next session starts.")
    else:
        try:
            _game().note(st.rating_note(rating))
            flash("Saved. The new content rating applies now: the DM will see this before "
                  "its next turn. Other changes reach the DM when the next session starts.")
        except game.GameError:
            flash("Saved, and the new content rating is in the campaign's files, but the game "
                  "wasn't reachable to tell the DM now. It reads the rating at its next load.")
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


# ── sessions: Resume, the session page, End (S14; D22, D27, D35) ────────────

GAME_DOWN = ("The game isn't running. Start it with start_talecast.py on this "
             "computer, then press Resume again.")


def _game():
    return current_app.extensions["talecast_game"]


def _rule(settings) -> dict:
    r = _display(settings)["response"]
    return {"who": r.get("who"), "n": r.get("n"), "limit": r.get("limit")}


def _apply(camp, applied) -> list:
    """Write the settings the session runs on: state.md's `## Table Settings`
    and flags, and the narrator in display.json. Returns warnings for the host.

    An imported campaign whose settings were never set on the site keeps its
    own state.md and narrator."""
    if not applied:
        return []
    state = game.campaigns_dir() / camp.folder / "state.md"
    files.write_table_settings(state, st.dm_text(applied, camp.ruleset, camp.length))
    files.set_flag(state, "difficulty", camp.difficulty)
    files.set_flag(state, "story_tone", "classic")
    narrator = _display(applied).get("narrator")
    if narrator:
        try:
            game.set_narrator(camp.folder, narrator)
        except ValueError as e:
            return [f"The narrator voice wasn't changed: {e}."]
    return []


def _game_down(message=GAME_DOWN, status=502):
    return render_template("game_down.html", message=message), status


@bp.post("/<int:cid>/start")
def start(cid):
    """Resume (owner only): apply the settings, make a code, start the game's session."""
    from .. import rooms
    with _sessions()() as s:
        camp = _owned(s, cid)
        state = game.campaigns_dir() / camp.folder / "state.md"
        if not state.is_file():
            return _game_down(f"This campaign's folder ({camp.folder}) or its state.md is "
                              "missing from your campaigns folder, so it can't start.", 409)
        try:
            _game().status()          # is the game there at all? Nothing is written if not.
        except game.GameError:
            return _game_down()
        applied = dict(camp.settings or {})
        warnings = _apply(camp, applied)
        code = camp.room_code or rooms.new_code(s)
        try:
            got = _game().start(code, camp.folder, rooms.site_url(), f"user:{camp.owner_id}",
                                _rule(applied))
        except game.GameError as e:
            return _game_down(GAME_DOWN if e.unreachable
                              else f"The game wouldn't start the session: {e}.")
        if isinstance(got, dict) and got.get("ok") is False:
            return _game_down(f"The game wouldn't start the session: {got.get('reason')}.")
        now = dt.datetime.now(dt.timezone.utc)
        # One game server runs one session: any other campaign's code has ended.
        for other in s.scalars(sa.select(Campaign.room_code).where(
                Campaign.id != cid, Campaign.room_code.is_not(None))).all():
            rooms.mark_ended(s, other)
        s.execute(sa.update(Campaign).where(Campaign.id != cid, Campaign.room_code.is_not(None))
                  .values(room_code=None))
        camp.applied_settings = applied
        camp.room_code = code
        camp.code_started_at = now
        camp.last_session_at = now
        s.commit()
    for w in warnings:
        flash(w)
    return redirect(f"/campaigns/{cid}/session", code=303)


@bp.get("/<int:cid>/session")
def session_page(cid):
    from .. import rooms
    with _sessions()() as s:
        camp = _owned(s, cid)
        unreachable = rooms.check_running(s, camp)   # Phase 5 verify F2
    if not camp.room_code:
        flash("No session is running. Press Start a session to make a room code.")
        return redirect(f"/campaigns/{cid}", code=303)
    return render_template("session.html", camp=camp, code=camp.room_code,
                           join_url=rooms.join_url(camp.room_code), tv_url=rooms.tv_url(),
                           host_url=rooms.host_url(), game_unreachable=unreachable,
                           notices=get_flashed_messages())


@bp.post("/<int:cid>/end")
def end(cid):
    from .. import rooms
    with _sessions()() as s:
        camp = _owned(s, cid)
        if camp.room_code:
            try:
                _game().end()
            except game.GameError:
                flash("The game wasn't reachable. The code is closed here; the game's "
                      "own session ends when you end it there or start a new one.")
            rooms.mark_ended(s, camp.room_code)
        camp.room_code = None
        s.commit()
    flash("Session ended. The room code no longer works.")
    return redirect(f"/campaigns/{cid}", code=303)


# ── the host edits a member's campaign copy (S18; D37, AC20) ────────────────
#
# Only the file <folder>/characters/<md>.md is read or written here: never the
# account's Character row (D12). A save carries the file's mtime and hash from
# when the page was opened and is refused (409) if either has moved since.

STALE = "This sheet changed in play; reload"
MAX_SHEET = 200_000


def _member_copy(session, cid, mid):
    """(campaign, membership, copy path) for the owner, else 403/404."""
    from .. import rooms
    camp = _owned(session, cid)
    m = session.get(Membership, mid)
    if m is None or m.campaign_id != camp.id:
        abort(404)
    path = rooms._files(camp).get(rooms.file_stem(m.md_name).lower())
    if path is None:
        abort(404, description=f"{m.md_name}'s sheet isn't in this campaign's characters folder.")
    return camp, m, path


def _member_page(camp, m, path, error=None, mine=None, status=200):
    text = game.utf8io.read_text(path)
    mtime, hsh = files.sheet_stamp(path)
    return render_template("campaigns/member.html", camp=camp, member=m, text=text,
                           mtime=mtime, hash=hsh, error=error, mine=mine,
                           notices=get_flashed_messages()), status


@bp.get("/<int:cid>/members/<int:mid>")
def member(cid, mid):
    with _sessions()() as s:
        camp, m, path = _member_copy(s, cid, mid)
    return _member_page(camp, m, path)


@bp.get("/<int:cid>/members/<int:mid>/sheet.json")
def member_sheet(cid, mid):
    with _sessions()() as s:
        _camp, _m, path = _member_copy(s, cid, mid)
    return jsonify(game.sheet_parse(game.utf8io.read_text(path)))


@bp.post("/<int:cid>/members/<int:mid>/sheet.json")
def member_preview(cid, mid):
    """The live preview: the posted text parsed the way the game reads it. Writes nothing."""
    with _sessions()() as s:
        _member_copy(s, cid, mid)
    body = request.get_json(silent=True)
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or len(text) > MAX_SHEET:
        return jsonify({"error": "Send {text: \"...\"}."}), 400
    return jsonify(game.sheet_parse(text.replace("\r\n", "\n")))


@bp.post("/<int:cid>/members/<int:mid>")
def member_save(cid, mid):
    with _sessions()() as s:
        camp, m, path = _member_copy(s, cid, mid)
    text = request.form.get("text")
    if text is None or len(text) > MAX_SHEET:
        return _member_page(camp, m, path, error="The sheet text is missing or too long.",
                            mine=text, status=400)
    if (request.form.get("mtime"), request.form.get("hash")) != files.sheet_stamp(path):
        return _member_page(camp, m, path, error=STALE, mine=text, status=409)
    files.write_sheet(path, text)
    flash(f"Saved {m.md_name}'s sheet in this campaign. Their own character on their "
          "account is unchanged.")
    return redirect(f"/campaigns/{cid}/members/{mid}", code=303)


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
