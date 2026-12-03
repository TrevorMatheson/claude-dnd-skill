"""The AI companion beside the creator (plan S8, S8b; spec D19-D21, D43).

One swap-out interface (base.Companion). A signed-in account with its own
Claude API key gets the API backend (api.ApiCompanion) on that key. Otherwise
MYDM_COMPANION picks the server's backend: "cli" runs `claude -p` on the
host's Claude Code sign-in, "fake" is for tests and for trying the page
without Claude, "none" asks the player to add their key in Settings.
"""
from .base import Companion, CompanionUnavailable

SETTINGS_MESSAGE = "Add your Claude API key in Settings to use the helper."


class NoCompanion(Companion):
    """MYDM_COMPANION=none: no server backend, only accounts' own keys."""

    def reply(self, messages, context):
        raise CompanionUnavailable(SETTINGS_MESSAGE)


def make_backend(name):
    name = (name or "cli").strip().lower()
    if name == "cli":
        from .cli import CliCompanion
        return CliCompanion()
    if name == "fake":
        from .fake import FakeCompanion
        return FakeCompanion()
    if name == "none":
        return NoCompanion()
    raise ValueError(f'MYDM_COMPANION must be "cli", "fake" or "none", not {name!r}')


def _user_id(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    try:
        return int(user.id)
    except (TypeError, ValueError, AttributeError):
        return None


def backend_for(app, user):
    """The account's API backend when it has a key, else the server backend."""
    uid = _user_id(user)
    if uid is not None:
        from ..account import saved_key
        key = saved_key(app, uid)
        if key:
            from .api import ApiCompanion
            return ApiCompanion(key, client_factory=app.extensions.get("talecast_anthropic_client"),
                                account=str(uid))
    return app.extensions["talecast_companion"]
