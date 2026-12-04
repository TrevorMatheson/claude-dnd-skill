"""Web app plan step S13: the game server's session, seats and host notes.

AC12 — A ticket older than about 60 seconds, reused, or with a bad signature
       is refused by the game server.
AC13 — A seated player who reloads or re-enters the code gets the same seat
       (unit half; the browser half is S14).
D24  — Seats survive drops: they live in rt("session.json"), so a restart of
       the game server keeps them.
Plan "Facts" 6 — host notes reach Claude in front of the next input, like
       sheet notes, and wake nobody on their own.

API this file assumes (plan "Shape"; names are the plan's):

skills/dnd/display/seats.py — module-level state, persisted to
runtime_paths.rt("session.json") on every change. The secret is
seat_ticket.shared_secret(), read when needed.

    class Refused(Exception)        .reason: str (e.g. "expired", "bad",
                                    "used", "code", "taken", "no_session")
    start(code, campaign, site_url, host_identity, rule=None) -> dict
        Begins a session: {code, campaign, site_url, host_identity, rule}.
    current() -> dict | None        The active session, or None.
    redeem(ticket: str) -> dict     Checks the ticket (seat_ticket.read_ticket,
                                    60 s), single use (jti), code == current
                                    code; returns the seat
                                    {id, identity, character, name, host, created}.
                                    The same identity gets its existing seat
                                    back; a character held by another identity
                                    (case-insensitive) is Refused.
    get(seat_id) -> dict | None
    for_character(name) -> dict | None   (case-insensitive)
    all() -> list[dict]
    remove(seat_id) -> bool
    end() -> None                   No session, no seats, on disk too.

    A fresh import of seats.py (a restart) sees the session and seats that
    were in session.json.

skills/dnd/display/host_notes.py — mirrors sheet_notes.py:

    PREFIX = "[Host — private, don't narrate this]: "
    add(rt_dir, text) -> None
    peek(rt_dir) -> list[str]        Pending lines, each PREFIX + text.
    take_lines(rt_dir) -> list[str]  Pending lines, cleared (read once).
    clear(rt_dir) -> None

check_input.py and autorun_wait.py print host_notes.take_lines(RT) in front
of the next queued input, and print nothing (keeping the notes) when there is
no input.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import time
import unittest
import uuid
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
if str(DISPLAY) not in sys.path:
    sys.path.insert(0, str(DISPLAY))

from runtime_paths import rt  # noqa: E402  (sandboxed by tests/__init__.py)

SESSION_FILE = pathlib.Path(rt("session.json"))
RT_DIR = pathlib.Path(rt("x")).parent
HOST_PREFIX = "[Host — private, don't narrate this]: "
SITE = "http://192.168.1.10:5000"


def _fresh_seats():
    """A new copy of seats.py, as a restarted game server would load it. Kept
    out of sys.modules so the app's own `seats` is never swapped."""
    spec = importlib.util.spec_from_file_location(f"_seats_restart_{uuid.uuid4().hex[:8]}",
                                                  str(DISPLAY / "seats.py"))
    if spec is None or not (DISPLAY / "seats.py").exists():
        raise ModuleNotFoundError("No module named 'seats' (skills/dnd/display/seats.py)")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _SeatsBase(unittest.TestCase):
    def setUp(self):
        self.st = importlib.import_module("seat_ticket")
        self.seats = importlib.import_module("seats")
        self.secret = self.st.shared_secret()
        self.seats.end()
        self.addCleanup(self.seats.end)
        self.seats.start("ABCD", "qa-camp", SITE, "user:1", rule={"need": "all"})

    def ticket(self, character="Havoc", identity="user:1", code="ABCD", host=False, jti=None, name="Trev"):
        return self.st.make_ticket(self.secret, {
            "jti": jti or uuid.uuid4().hex, "campaign": "qa-camp", "code": code,
            "character": character, "identity": identity, "name": name, "host": host})


class TestRedeem(_SeatsBase):
    def test_good_ticket_seats_the_character(self):
        seat = self.seats.redeem(self.ticket(host=True))
        self.assertTrue(seat["id"])
        self.assertEqual(seat["character"], "Havoc")
        self.assertEqual(seat["identity"], "user:1")
        self.assertEqual(seat["name"], "Trev")
        self.assertTrue(seat["host"])
        self.assertIn("created", seat)
        self.assertEqual(self.seats.get(seat["id"])["character"], "Havoc")
        self.assertEqual(self.seats.for_character("havoc")["id"], seat["id"])

    def test_same_ticket_twice_is_refused(self):
        t = self.ticket()
        self.seats.redeem(t)
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(t)

    def test_61_second_old_ticket_is_refused(self):
        T0 = time.time()
        with mock.patch("time.time", return_value=T0):
            t = self.ticket()
        with mock.patch("time.time", return_value=T0 + 61):
            with self.assertRaises(self.seats.Refused):
                self.seats.redeem(t)
        self.assertEqual(self.seats.all(), [], "an expired ticket made a seat")

    def test_59_second_old_ticket_is_accepted(self):
        T0 = time.time()
        with mock.patch("time.time", return_value=T0):
            t = self.ticket()
        with mock.patch("time.time", return_value=T0 + 59):
            self.assertEqual(self.seats.redeem(t)["character"], "Havoc")

    def test_tampered_ticket_is_refused(self):
        t = self.ticket()
        i = 5
        bad = t[:i] + ("B" if t[i] != "B" else "C") + t[i + 1:]
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(bad)
        self.assertEqual(self.seats.all(), [])

    def test_ticket_signed_with_another_secret_is_refused(self):
        t = self.st.make_ticket("not-the-shared-secret-" + "w" * 32, {
            "jti": uuid.uuid4().hex, "campaign": "qa-camp", "code": "ABCD",
            "character": "Havoc", "identity": "user:1", "name": "Trev", "host": True})
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(t)

    def test_ticket_for_another_code_is_refused(self):
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(self.ticket(code="WXYZ"))
        self.assertEqual(self.seats.all(), [])

    def test_ticket_after_the_session_ended_is_refused(self):
        t = self.ticket()
        self.seats.end()
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(t)


class TestSameSeat(_SeatsBase):
    """AC13 / D24: one identity, one seat, across reloads and restarts."""

    def test_second_ticket_same_identity_same_seat(self):
        a = self.seats.redeem(self.ticket())
        b = self.seats.redeem(self.ticket())       # re-entered the code: new jti
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(self.seats.all()), 1)

    def test_seat_is_written_to_session_json(self):
        seat = self.seats.redeem(self.ticket())
        self.assertTrue(SESSION_FILE.exists(), "rt('session.json') was not written")
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        blob = json.dumps(data)
        self.assertIn("ABCD", blob)
        self.assertIn(seat["id"], blob)
        self.assertIn("Havoc", blob)

    def test_seat_survives_a_restart(self):
        seat = self.seats.redeem(self.ticket(host=True))
        again = _fresh_seats()
        self.assertEqual((again.current() or {}).get("code"), "ABCD")
        self.assertEqual((again.current() or {}).get("site_url"), SITE)
        got = again.get(seat["id"])
        self.assertIsNotNone(got, "the seat was lost on restart")
        self.assertEqual(got["character"], "Havoc")
        self.assertEqual(got["identity"], "user:1")
        self.assertTrue(got["host"])

    def test_after_a_restart_the_same_identity_gets_the_same_seat(self):
        seat = self.seats.redeem(self.ticket())
        again = _fresh_seats()
        t2 = self.st.make_ticket(self.secret, {
            "jti": uuid.uuid4().hex, "campaign": "qa-camp", "code": "ABCD",
            "character": "Havoc", "identity": "user:1", "name": "Trev", "host": False})
        self.assertEqual(again.redeem(t2)["id"], seat["id"])

    def test_end_clears_the_session_on_disk(self):
        self.seats.redeem(self.ticket())
        self.seats.end()
        self.assertIsNone(self.seats.current())
        self.assertEqual(self.seats.all(), [])
        again = _fresh_seats()
        self.assertIsNone(again.current())
        self.assertEqual(again.all(), [])


class TestTaken(_SeatsBase):
    def test_second_identity_is_refused_a_seated_character(self):
        first = self.seats.redeem(self.ticket(identity="user:1"))
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(self.ticket(identity="guest:k2", name="Sam"))
        self.assertEqual(self.seats.for_character("Havoc")["id"], first["id"])
        self.assertEqual(self.seats.for_character("Havoc")["identity"], "user:1")

    def test_refusal_ignores_name_case(self):
        self.seats.redeem(self.ticket(identity="user:1"))
        with self.assertRaises(self.seats.Refused):
            self.seats.redeem(self.ticket(character="havoc", identity="guest:k2"))

    def test_other_characters_still_seat(self):
        self.seats.redeem(self.ticket(identity="user:1"))
        mira = self.seats.redeem(self.ticket(character="Mira", identity="guest:k2", name="Sam"))
        self.assertEqual(mira["character"], "Mira")
        self.assertEqual(len(self.seats.all()), 2)

    def test_removed_seat_frees_the_character(self):
        seat = self.seats.redeem(self.ticket(identity="user:1"))
        self.assertTrue(self.seats.remove(seat["id"]))
        self.assertIsNone(self.seats.get(seat["id"]))
        self.assertIsNone(self.seats.for_character("Havoc"))
        other = self.seats.redeem(self.ticket(identity="guest:k2"))
        self.assertEqual(other["character"], "Havoc")


class TestRemovedStaysOut(_SeatsBase):
    """Phase 5 verify F1 (D40): a removed identity can't take a seat again for
    the rest of that session; a new session (a new code) forgets the list."""

    def _remove(self, identity="guest:k2", character="Mira"):
        seat = self.seats.redeem(self.ticket(character=character, identity=identity, name="Sam"))
        self.assertTrue(self.seats.remove(seat["id"]))
        return seat

    def test_removed_identity_is_refused_as_removed(self):
        self._remove()
        with self.assertRaises(self.seats.Refused) as cm:
            self.seats.redeem(self.ticket(character="Mira", identity="guest:k2", name="Sam"))
        self.assertEqual(cm.exception.reason, "removed")
        self.assertIsNone(self.seats.for_character("Mira"))

    def test_removed_identity_is_refused_another_character_too(self):
        self._remove()
        with self.assertRaises(self.seats.Refused) as cm:
            self.seats.redeem(self.ticket(character="Brakka", identity="guest:k2", name="Sam"))
        self.assertEqual(cm.exception.reason, "removed")
        self.assertEqual(self.seats.all(), [])

    def test_others_still_seat(self):
        self._remove()
        other = self.seats.redeem(self.ticket(character="Mira", identity="guest:k3", name="Robin"))
        self.assertEqual(other["character"], "Mira")

    def test_restarting_the_same_code_keeps_them_out(self):
        self._remove()
        self.seats.start("ABCD", "qa-camp", SITE, "user:1", rule={"need": "all"})
        with self.assertRaises(self.seats.Refused) as cm:
            self.seats.redeem(self.ticket(character="Mira", identity="guest:k2", name="Sam"))
        self.assertEqual(cm.exception.reason, "removed")

    def test_survives_a_restart_of_the_game_server(self):
        self._remove()
        again = _fresh_seats()
        t = self.st.make_ticket(self.secret, {
            "jti": uuid.uuid4().hex, "campaign": "qa-camp", "code": "ABCD",
            "character": "Mira", "identity": "guest:k2", "name": "Sam", "host": False})
        with self.assertRaises(again.Refused) as cm:
            again.redeem(t)
        self.assertEqual(cm.exception.reason, "removed")

    def test_a_new_session_forgets_the_list(self):
        self._remove()
        self.seats.start("WXYZ", "qa-camp", SITE, "user:1", rule={"need": "all"})
        seat = self.seats.redeem(self.ticket(character="Mira", identity="guest:k2",
                                             code="WXYZ", name="Sam"))
        self.assertEqual(seat["character"], "Mira")

    def test_ending_forgets_the_list(self):
        self._remove()
        self.seats.end()
        self.seats.start("ABCD", "qa-camp", SITE, "user:1", rule={"need": "all"})
        seat = self.seats.redeem(self.ticket(character="Mira", identity="guest:k2", name="Sam"))
        self.assertEqual(seat["character"], "Mira")


# ─── host notes ──────────────────────────────────────────────────────────────

def _run(script: str, timeout: int = 60) -> str:
    r = subprocess.run([sys.executable, str(DISPLAY / script)], capture_output=True,
                       timeout=timeout, env=dict(os.environ), cwd=str(REPO))
    return r.stdout.decode("utf-8", errors="replace")


class _NotesBase(unittest.TestCase):
    def setUp(self):
        self.hn = importlib.import_module("host_notes")
        self.qfile = pathlib.Path(rt(".input_queue"))
        self._wipe()
        self.addCleanup(self._wipe)

    def _wipe(self):
        self.hn.clear(RT_DIR)
        try:
            import sheet_notes
            sheet_notes.clear(RT_DIR)
        except Exception:
            pass
        for n in (".input_queue", ".rewind_note", ".autorun-session"):
            try:
                (RT_DIR / n).unlink()
            except OSError:
                pass

    def queue(self, text="[Mira]: I open the door"):
        RT_DIR.mkdir(parents=True, exist_ok=True)
        self.qfile.write_text(text, encoding="utf-8")


class TestHostNotes(_NotesBase):
    def test_line_format(self):
        self.assertEqual(self.hn.PREFIX, HOST_PREFIX)
        self.hn.add(RT_DIR, "Havoc joined as a level 1 Human Fighter; sheet at characters/Havoc.md")
        self.assertEqual(self.hn.peek(RT_DIR), [
            HOST_PREFIX + "Havoc joined as a level 1 Human Fighter; sheet at characters/Havoc.md"])

    def test_take_lines_reads_once_in_order(self):
        self.hn.add(RT_DIR, "first")
        self.hn.add(RT_DIR, "second")
        self.assertEqual(self.hn.take_lines(RT_DIR), [HOST_PREFIX + "first", HOST_PREFIX + "second"])
        self.assertEqual(self.hn.take_lines(RT_DIR), [])

    def test_check_input_prints_note_before_input_once(self):
        self.hn.add(RT_DIR, "Sam joined as a level 1 Elf Wizard; sheet at characters/Mira.md")
        self.queue()
        out = _run("check_input.py")
        want = HOST_PREFIX + "Sam joined as a level 1 Elf Wizard"
        self.assertIn(want, out, out)
        self.assertIn("[Mira]: I open the door", out, out)
        self.assertLess(out.index(want), out.index("[Mira]: I open"), out)
        self.assertEqual(out.count(HOST_PREFIX), 1, out)
        self.queue("[Mira]: I step in")
        self.assertNotIn(HOST_PREFIX, _run("check_input.py"))
        self.assertEqual(self.hn.peek(RT_DIR), [])

    def test_check_input_with_no_input_prints_nothing_and_keeps_note(self):
        self.hn.add(RT_DIR, "rating is now Kids")
        self.assertEqual(_run("check_input.py").strip(), "", "a host note alone must not wake Claude")
        self.assertEqual(self.hn.peek(RT_DIR), [HOST_PREFIX + "rating is now Kids"])

    def test_autorun_wait_prints_note_before_input(self):
        self.hn.add(RT_DIR, "rating is now Kids")
        self.queue()
        out = _run("autorun_wait.py", timeout=90)
        want = HOST_PREFIX + "rating is now Kids"
        self.assertIn(want, out, out)
        self.assertIn("[Mira]: I open the door", out, out)
        self.assertLess(out.index(want), out.index("[Mira]: I open"), out)
        self.assertEqual(self.hn.peek(RT_DIR), [])


if __name__ == "__main__":
    unittest.main()
