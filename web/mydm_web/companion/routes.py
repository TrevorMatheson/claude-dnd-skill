"""POST /companion/creator: the panel beside the creator (plan S8; AC6, AC7).

Same guard as /characters: sign-in first (401), then CSRF (400). A reply is
{"text", "chips"} with chips filtered to what the creator can apply; it never
carries or changes the draft. An unavailable companion is a 200
{"unavailable": reason}, so the page can say why and the form keeps working.
"""
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from .. import csrf
from ..creation import rules
from . import backend_for
from .base import CompanionUnavailable
from .chips import filter_chips

bp = Blueprint("companion", __name__, url_prefix="/companion")
csrf.exempt(bp)   # checked in _guard(), after the sign-in check

# Outside a campaign the creator uses 2024 (D17); campaigns (S9) add their tone.
RULESET = "2024"
MAX_MESSAGES = 40
MAX_CONTENT = 4000
NOTES_MAX = {"personality": rules.PERSONALITY_MAX, "backstory": rules.BACKSTORY_MAX}


@bp.before_request
def _guard():
    if not current_user.is_authenticated:
        return jsonify({"errors": [{"field": "", "code": "signed_out",
                                    "message": "Sign in first."}]}), 401
    csrf.protect()
    return None


def _bad(field, message):
    return jsonify({"errors": [{"field": field, "code": "not_allowed", "message": message}]}), 400


def _messages_ok(messages):
    if not isinstance(messages, list) or not messages or len(messages) > MAX_MESSAGES:
        return False
    return all(isinstance(m, dict) and m.get("role") in ("user", "assistant")
               and isinstance(m.get("content"), str) and m["content"].strip()
               and len(m["content"]) <= MAX_CONTENT for m in messages)


@bp.post("/creator")
def creator():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    messages, draft = body.get("messages"), body.get("draft")
    if not _messages_ok(messages):
        return _bad("messages", "Send the conversation as a list of messages.")
    if not isinstance(draft, dict):
        return _bad("draft", "Send a draft.")
    try:
        options = rules.options(RULESET, draft)
    except (ValueError, TypeError, KeyError, AttributeError):
        return _bad("draft", "That draft can't be read.")
    messages = [{"role": m["role"], "content": m["content"]} for m in messages]
    context = {"ruleset": RULESET, "draft": draft, "options": options, "tone": None}
    for k, cap in NOTES_MAX.items():
        v = body.get(k)
        if isinstance(v, str) and v.strip():
            context[k] = v.strip()[:cap]
    try:
        reply = backend_for(current_app, current_user).reply(messages, context)
    except CompanionUnavailable as exc:
        return jsonify({"unavailable": exc.reason})
    try:
        chips = filter_chips(RULESET, draft, reply.chips)
    except (ValueError, TypeError, KeyError, AttributeError):
        chips = []
    return jsonify({"text": reply.text, "chips": chips})
