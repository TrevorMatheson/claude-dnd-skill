"""The companion through `claude -p` on the host's Claude Code sign-in (spec D21).

The same Windows-safe call DM Help makes (skills/dnd/display/dm_help.py):
shutil.which("claude") finds claude.cmd, a timeout, and every failure turned
into a plain reason. At most `max_concurrent` calls run at once; one more is
told the companion is busy without starting a process.
"""
import json
import os
import re
import shutil
import subprocess
import threading

from .base import Companion, CompanionUnavailable, Reply
from .prompts import creator_prompt, creator_system_prompt

NOT_INSTALLED = "claude isn't installed on this computer (or isn't on its PATH)."
TOO_LONG = "Claude took too long to answer. Try again in a moment."
BUSY = "The companion is busy helping other players. Try again in a moment."
GARBLED = "The companion's answer came back garbled. Try asking again."

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


class CliCompanion(Companion):
    def __init__(self, timeout=60, max_concurrent=3):
        self.timeout = timeout
        self._slots = threading.BoundedSemaphore(max_concurrent)

    def reply(self, messages, context):
        exe = shutil.which("claude")
        if not exe:
            raise CompanionUnavailable(NOT_INSTALLED)
        if not self._slots.acquire(blocking=False):
            raise CompanionUnavailable(BUSY)
        try:
            out = self._run(exe, messages, context)
        finally:
            self._slots.release()
        return parse_reply(out)

    def _run(self, exe, messages, context):
        cmd = [exe, "-p"]
        model = os.environ.get("MYDM_COMPANION_MODEL", "").strip()
        if model:   # otherwise the CLI's own default model
            cmd += ["--model", model]
        cmd += ["--system-prompt", creator_system_prompt(context.get("ruleset"), context.get("tone")),
                creator_prompt(messages, context)]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                    timeout=self.timeout)
        except FileNotFoundError:
            raise CompanionUnavailable(NOT_INSTALLED) from None
        except subprocess.TimeoutExpired:
            raise CompanionUnavailable(TOO_LONG) from None
        except OSError:
            raise CompanionUnavailable("claude couldn't be started on this computer.") from None
        if result.returncode != 0:
            lines = [ln.strip() for ln in (result.stderr or "").splitlines() if ln.strip()]
            if lines:
                raise CompanionUnavailable(lines[-1][:200])
            raise CompanionUnavailable(f"claude stopped with exit code {result.returncode}.")
        return result.stdout or ""


def parse_reply(stdout):
    """A Reply from claude's answer: a JSON object, maybe inside a ```json fence."""
    text = (stdout or "").strip()
    candidates = [m.group(1).strip() for m in _FENCE.finditer(text)] + [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        if (isinstance(obj, dict) and isinstance(obj.get("text"), str) and obj["text"].strip()
                and isinstance(obj.get("chips", []), list)):
            return Reply(text=obj["text"].strip(), chips=obj.get("chips", []))
    raise CompanionUnavailable(GARBLED)
