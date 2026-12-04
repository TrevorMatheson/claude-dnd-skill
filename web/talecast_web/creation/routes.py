"""Characters: quick build, My characters and the sheet page (plan S6; spec D11, D15, D17).

Every route needs a signed-in user. Every POST needs the CSRF token: JSON
POSTs send it in the X-CSRFToken header, read from the page's
<meta name="csrf-token">. The sign-in check runs before the CSRF check, so a
signed-out POST gets 401 rather than a CSRF error.

4d6 rolls are made here and kept in the signed session. A client never
supplies `rolled`: the save drops it and, for the "roll" method, puts in the
session's roll before validate().
"""
import datetime as dt

import sqlalchemy as sa
from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template,
                   request, session)
from flask_login import current_user

from .. import csrf, game
from ..models import Character
from . import data as creation_data
from . import premades, rules
from .render import render_md

bp = Blueprint("characters", __name__, url_prefix="/characters")
csrf.exempt(bp)   # checked in _guard(), after the sign-in check

# Outside a campaign the creator uses 2024 (D17). The 2014 switch arrives in M2.
RULESET = "2024"
QUICK_DEFAULT = ("Fighter", "Human", "Soldier")
ROLL_KEY = "mydm_roll"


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


def _bad(message, field="draft", code="not_allowed"):
    return jsonify({"errors": [{"field": field, "code": code, "message": message}]}), 400


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _draft_from(body):
    draft = body.get("draft") if body else None
    return draft if isinstance(draft, dict) else None


def _with_server_roll(draft):
    """A copy of the draft with any client `rolled` replaced by the session's roll."""
    draft = dict(draft)
    draft.pop("rolled", None)
    stored = session.get(ROLL_KEY)
    if draft.get("ability_method") == "roll" and stored is not None:
        draft["rolled"] = list(stored)
    return draft


def _own(char_id) -> Character:
    with _sessions()() as s:
        ch = s.get(Character, char_id)
        if ch is None or ch.owner_user_id != _uid():
            abort(404)
        return ch


# ── Pages ───────────────────────────────────────────────────────────────────

def character_rows(uid):
    """The account's characters as list rows, last changed first (also used by the home page)."""
    with _sessions()() as s:
        chars = list(s.scalars(sa.select(Character)
                               .where(Character.owner_user_id == uid)
                               .order_by(Character.updated_at.desc(), Character.id.desc())))
    rows = []
    for ch in chars:
        built = (ch.data or {}).get("built") or {}
        hp = built.get("hp")
        rows.append({
            "id": ch.id, "name": ch.name,
            "line": " · ".join(x for x in (built.get("species"), built.get("class") and
                                            f"{built['class']} {built.get('level', 1)}",
                                            built.get("background")) if x),
            "short": built.get("class") and f"{built['class']} {built.get('level', 1)}" or "",
            "hp": hp.get("max") if isinstance(hp, dict) else hp,
            "ac": built.get("ac"),
            "caster": bool(built.get("spellcasting")),
        })
    return rows


@bp.get("")
def index():
    return render_template("characters/list.html", characters=character_rows(_uid()))


def _equipment_text(opt):
    items = []
    for it in opt.get("items", []):
        qty = it.get("qty", 1)
        items.append(f"{qty} × {it['item']}" if qty and qty > 1 else it["item"])
    if opt.get("gp"):
        items.append(f"{opt['gp']} gp")
    return ", ".join(items) or "Nothing"


def _labels():
    """Readable text for choice values the options list only names by id."""
    d = creation_data.load(RULESET)
    return {
        "class_equipment": {k: {o["id"]: _equipment_text(o) for o in c["equipment"]["options"]}
                            for k, c in d["classes"].items()},
        "background_equipment": {k: {o["id"]: _equipment_text(o)
                                     for o in (b.get("equipment") or {}).get("options", [])}
                                 for k, b in d["backgrounds"].items()},
    }


@bp.get("/new")
def new():
    cls, species, background = QUICK_DEFAULT
    draft = rules.defaults(RULESET, cls, species, background)
    opts = rules.options(RULESET, draft)
    return render_template(
        "characters/new.html", ruleset=RULESET, draft=draft, options=opts,
        classes=opts["class"]["values"], species=opts["species"]["values"],
        backgrounds=opts["background"]["values"],
        personality_max=rules.PERSONALITY_MAX, backstory_max=rules.BACKSTORY_MAX,
        attribution=_attribution(), srd_line=_srd_line(),
        boot={"ruleset": RULESET, "draft": draft, "options": opts, "labels": _labels(),
              "standard_array": list(rules.STANDARD_ARRAY),
              "point_buy": {"cost": rules.POINT_BUY_COST, "budget": rules.POINT_BUY_BUDGET},
              "grants": rules.grants(RULESET, draft), "catalog": _catalog(),
              "return_to": _return_to()},
    )


def _return_to():
    """Quick build from a join page goes back there once saved (S14). Only a
    join page is accepted."""
    import re
    value = (request.args.get("return") or "").strip()
    return value if re.fullmatch(r"/join/[A-Za-z]{4}", value) else None


@bp.get("/premades")
def premades_page():
    cards = []
    for row in premades.list_premades():
        e = premades.entry(row["key"])
        built = rules.build(RULESET, e["draft"])
        cards.append({**row, "backstory": e["backstory"], "hp": built["hp"]["max"],
                      "ac": built["ac"], "caster": bool(built["spellcasting"])})
    return render_template("characters/premades.html", premades=cards)


@bp.get("/<int:char_id>")
def sheet_page(char_id):
    ch = _own(char_id)
    return render_template("characters/sheet.html", character=ch, attribution=_attribution(),
                           srd_line=_srd_line())


@bp.get("/<int:char_id>/sheet.json")
def sheet_json(char_id):
    ch = _own(char_id)
    data = ch.data or {}
    return jsonify(game.sheet_parse(render_md(data["built"], personality=data.get("personality"),
                                              backstory=data.get("backstory"))))


# ── Full rules text (plan S8a; spec D44) ────────────────────────────────────

def _attribution():
    return creation_data.load(RULESET)["attribution"]


def _srd_line():
    """The short attribution shown beside rules text; the full one is on the page."""
    d = creation_data.load(RULESET)
    return f"Rules text from the {d['source']} by Wizards of the Coast LLC, licensed {d['license']}."


def _catalog():
    """Which names belong to which details kind, so the page knows what a
    choice's value is (a Fighting Style, an invocation, a spell...)."""
    d = creation_data.load(RULESET)
    return {"fighting_style": list(d["fighting_styles"]), "invocation": list(d["invocations"]),
            "feat": list(d["origin_feats"]), "spell": list(d["spells"]), "item": list(d["items"])}


@bp.get("/details/<kind>/<path:key>")
def details(kind, key):
    ruleset = request.args.get("ruleset", RULESET)
    try:
        body = rules.details(ruleset, kind, key)
    except ValueError:
        abort(404)
    return jsonify({"details": body, "attribution": creation_data.load(ruleset)["attribution"]})


@bp.post("/grants")
def grants():
    draft = _draft_from(_json_body())
    return jsonify({"grants": rules.grants(RULESET, draft) if draft is not None else []})


def _sheet_entries(built):
    """{name as on the sheet: {kind, name, text, source}} for every feature,
    spell and inventory item of a built character."""
    d = creation_data.load(RULESET)
    kinds = {built.get("class"): "feature", built.get("species"): "trait",
             built.get("background"): "feat"}
    feats = set(d["origin_feats"])
    out = {}
    for f in built.get("features") or []:
        kind = kinds.get(f.get("source"), "feature")
        if f["name"].split(" (", 1)[0] in feats:
            kind = "feat"
        out[f["name"]] = {"kind": kind, "name": f["name"], "text": f.get("text") or "",
                          "source": f.get("source")}
    sc = built.get("spellcasting") or {}
    groups = [(built.get("class"), sc.get(k) or []) for k in
              ("cantrips", "prepared", "always_prepared", "spellbook")]
    groups += [(g.get("source"), (g.get("cantrips") or []) + (g.get("spells") or []))
               for g in built.get("innate_spells") or []]
    for source, names in groups:
        for n in names:
            row = d["spells"].get(n)
            if row and n not in out:
                out[n] = {"kind": "spell", "name": n, "text": row["text"], "source": source,
                          "details": rules.details(RULESET, "spell", n)}
    for it in built.get("inventory") or []:
        text = rules.item_text(RULESET, it.get("item"))
        if text:
            out[it["name"]] = {"kind": "item", "name": it["name"], "text": text,
                               "source": "equipment",
                               "details": rules.details(RULESET, "item", it["item"])}
    return out


@bp.get("/<int:char_id>/details.json")
def sheet_details(char_id):
    ch = _own(char_id)
    built = (ch.data or {}).get("built") or {}
    return jsonify({"attribution": _attribution(), "entries": _sheet_entries(built)})


# ── JSON ────────────────────────────────────────────────────────────────────

@bp.post("/options")
def options():
    draft = _draft_from(_json_body())
    if draft is None:
        return _bad("Send a draft.")
    try:
        return jsonify({"options": rules.options(RULESET, _with_server_roll(draft))})
    except (ValueError, TypeError, KeyError) as exc:
        return _bad(str(exc))


@bp.post("/defaults")
def defaults():
    body = _json_body() or {}
    try:
        draft = rules.defaults(RULESET, body.get("class"), body.get("species"),
                               body.get("background"))
    except ValueError as exc:
        return _bad(str(exc), field="class")
    return jsonify({"draft": draft})


@bp.post("/roll")
def roll():
    rolled = rules.roll_4d6()
    session[ROLL_KEY] = rolled          # a new roll replaces the old one
    return jsonify({"rolled": rolled})


_NOTES = {"personality": ("Personality", rules.PERSONALITY_MAX),
          "backstory": ("Backstory", rules.BACKSTORY_MAX)}


def _notes_from(body):
    """The optional personality and backstory sent beside the draft (plan S8).

    They live in Character.data, not in the draft, so rules.validate() never
    sees them. Returns (notes, errors); blank text is left out.
    """
    notes, errors = {}, []
    for key, (label, cap) in _NOTES.items():
        value = body.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            errors.append({"field": key, "code": "not_allowed", "message": f"{label} must be text."})
        elif len(value.strip()) > cap:
            errors.append({"field": key, "code": "too_long",
                           "message": f"Keep the {label.lower()} to {cap} characters."})
        elif value.strip():
            notes[key] = value.strip()
    return notes, errors


@bp.post("")
def create():
    body = _json_body()
    draft = _draft_from(body)
    if draft is None:
        return _bad("Send a draft.")
    notes, note_errors = _notes_from(body)
    draft = _with_server_roll(draft)
    errors = rules.validate(RULESET, draft) + note_errors
    if errors:
        return jsonify({"errors": errors}), 400
    built = rules.build(RULESET, draft)
    now = dt.datetime.now(dt.timezone.utc)
    with _sessions()() as s:
        ch = Character(owner_user_id=_uid(), name=draft["name"].strip(),
                       data={"choices": draft, "built": built, **notes},
                       created_at=now, updated_at=now)
        s.add(ch)
        s.commit()
        char_id = ch.id
    if draft.get("ability_method") == "roll":
        session.pop(ROLL_KEY, None)     # one roll, one character
    return jsonify({"id": char_id, "url": f"/characters/{char_id}"}), 201


@bp.post("/premades/<key>")
def pick_premade(key):
    """Copy a premade to the picker's account (D36, AC19). The file is never written.

    A JSON POST (the page's script) gets 201 {"id", "url"}; a plain form POST
    (no script) is sent on to the new sheet.
    """
    try:
        e = premades.entry(key)
    except KeyError:
        abort(404)
    draft = e["draft"]
    built = rules.build(RULESET, draft)
    now = dt.datetime.now(dt.timezone.utc)
    with _sessions()() as s:
        ch = Character(owner_user_id=_uid(), premade_key=key, name=draft["name"].strip(),
                       data={"choices": draft, "built": built,
                             "personality": e["personality"], "backstory": e["backstory"]},
                       created_at=now, updated_at=now)
        s.add(ch)
        s.commit()
        char_id = ch.id
    url = f"/characters/{char_id}"
    if request.is_json:
        return jsonify({"id": char_id, "url": url}), 201
    return redirect(url, code=303)
