"""The companion through the Claude API on the account's own key (spec D43).

One messages call per reply: claude-opus-5-5 (or MYDM_COMPANION_MODEL) at low
effort, with the server-side refusal fallback on (beta endpoint). Thinking is
left out on purpose: Opus 5.5 rejects {"type": "disabled"}, and low effort
keeps it short. The answer is read with cli.parse_reply, the same as the CLI
backend. At most MAX_PER_ACCOUNT replies run at once per account, across
every ApiCompanion. Every failure becomes a plain reason (map_error) that
never carries the key.
"""
import os
import threading
from collections import defaultdict

from .base import Companion, CompanionUnavailable
from .cli import parse_reply
from .prompts import creator_prompt, creator_system_prompt

DEFAULT_MODEL = "claude-opus-5-5"
MAX_TOKENS = 4096
MAX_PER_ACCOUNT = 3
TIMEOUT = 60.0
FALLBACK_BETA = "server-side-fallback-2026-07-01"

REFUSED_KEY = "Claude refused your API key. Check it in Settings."
NO_CREDIT = "Your Claude account is out of credit."
BUSY = "Claude is busy right now (too many requests on your key). Try again in a moment."
OVERLOADED = "Claude is busy right now. Try again in a moment."
NO_NETWORK = "Couldn't reach Claude."
REFUSED = "The helper can't help with that one."
NOT_ALLOWED = "Your API key isn't allowed to use this model. Check it in Settings."
NO_MODEL = "That Claude model isn't available on your key."
FAILED = "Claude couldn't answer just now. Try again in a moment."

_in_use = defaultdict(int)
_in_use_lock = threading.Lock()


def default_client_factory(api_key):
    import anthropic
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT)


def _body_error_type(body):
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("type") or "")
    return ""


def _mentions_credit(exc):
    parts = [str(getattr(exc, "message", "") or ""), repr(getattr(exc, "body", "") or "")]
    return "credit balance" in " ".join(parts).lower()


def map_error(exc) -> CompanionUnavailable:
    """A plain reason for any error from the client (SDK classes or not)."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        kind = _body_error_type(getattr(exc, "body", None))
        if status == 401 or kind == "authentication_error":
            return CompanionUnavailable(REFUSED_KEY)
        if status == 402 or kind == "billing_error" or (status == 400 and _mentions_credit(exc)):
            return CompanionUnavailable(NO_CREDIT)
        if status == 429:
            return CompanionUnavailable(BUSY)
        if status == 403:
            return CompanionUnavailable(NOT_ALLOWED)
        if status == 404:
            return CompanionUnavailable(NO_MODEL)
        if status >= 500:
            return CompanionUnavailable(OVERLOADED)
        return CompanionUnavailable(FAILED)
    try:
        import anthropic
    except ImportError:   # pragma: no cover - anthropic is in requirements
        anthropic = None
    if anthropic is not None and isinstance(exc, anthropic.APIConnectionError):
        return CompanionUnavailable(NO_NETWORK)   # APITimeoutError is a subclass
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return CompanionUnavailable(NO_NETWORK)
    return CompanionUnavailable(FAILED)


def check_key(api_key, client_factory=None):
    """The default key check: one free Models-list call. Raises ValueError(reason)."""
    factory = client_factory or default_client_factory
    try:
        factory(api_key).models.list()
    except Exception as exc:  # noqa: BLE001 - every failure refuses the key
        raise ValueError(map_error(exc).reason) from None


class ApiCompanion(Companion):
    def __init__(self, api_key, *, client_factory=None, model=None, account=None):
        self._api_key = api_key
        self._factory = client_factory or default_client_factory
        self.model = (model or os.environ.get("MYDM_COMPANION_MODEL", "").strip()
                      or DEFAULT_MODEL)
        self.account = account if account is not None else id(self)

    def __repr__(self):   # never show the key
        return f"ApiCompanion(model={self.model!r}, account={self.account!r})"

    def _take_slot(self):
        with _in_use_lock:
            if _in_use[self.account] >= MAX_PER_ACCOUNT:
                return False
            _in_use[self.account] += 1
            return True

    def _free_slot(self):
        with _in_use_lock:
            _in_use[self.account] -= 1
            if _in_use[self.account] <= 0:
                del _in_use[self.account]

    def reply(self, messages, context):
        if not self._take_slot():
            raise CompanionUnavailable(BUSY)
        try:
            response = self._call(messages, context)
        finally:
            self._free_slot()
        if getattr(response, "stop_reason", None) == "refusal":
            raise CompanionUnavailable(REFUSED)
        text = "".join(getattr(b, "text", "") or "" for b in (response.content or [])
                       if getattr(b, "type", None) == "text")
        return parse_reply(text)

    def _call(self, messages, context):
        kw = dict(
            model=self.model,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": "low"},
            system=creator_system_prompt(context.get("ruleset"), context.get("tone")),
            messages=[{"role": "user", "content": creator_prompt(messages, context)}],
        )
        try:
            client = self._factory(self._api_key)
            return client.beta.messages.create(**kw)
        except CompanionUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure gets plain words
            raise map_error(exc) from None
