"""Private notes from the host to Claude (web app plan S13), like sheet_notes.

The game server records a line when something happens that Claude should
know but the table shouldn't hear: a player joined mid-session, the rating
changed. check_input.py and autorun_wait.py print the pending lines in front
of the next player input and clear them. A note alone never wakes Claude,
and nothing here is broadcast. Stdlib only: the input scripts import this
without Flask.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import sheet_notes

NOTES_NAME = ".host_notes.json"
PREFIX = "[Host — private, don't narrate this]: "
_MAX = 50          # the oldest are dropped past this


class _Lock(sheet_notes._Lock):
    """sheet_notes' cross-process lock, on this file's own lock file."""

    def __init__(self, rt_dir):
        super().__init__(rt_dir)
        self.path = Path(rt_dir) / (NOTES_NAME + ".lock")


def _path(rt_dir) -> Path:
    return Path(rt_dir) / NOTES_NAME


def _load(rt_dir) -> list:
    try:
        data = json.loads(_path(rt_dir).read_text(encoding="utf-8"))
        return [str(x) for x in data] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(rt_dir, notes: list) -> None:
    p = _path(rt_dir)
    if not notes:
        try:
            p.unlink()
        except OSError:
            pass
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".host_notes.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(notes, f, ensure_ascii=False)
    os.replace(tmp, str(p))


def add(rt_dir, text: str) -> None:
    text = " ".join(str(text or "").split())
    if not text:
        return
    with _Lock(rt_dir):
        notes = _load(rt_dir)
        notes.append(text)
        _save(rt_dir, notes[-_MAX:])


def peek(rt_dir) -> list:
    """The pending lines, without clearing them."""
    with _Lock(rt_dir):
        return [PREFIX + n for n in _load(rt_dir)]


def take_lines(rt_dir) -> list:
    """The pending lines, cleared (read once, by the next input)."""
    with _Lock(rt_dir):
        notes = _load(rt_dir)
        _save(rt_dir, [])
    return [PREFIX + n for n in notes]


def clear(rt_dir) -> None:
    with _Lock(rt_dir):
        _save(rt_dir, [])
