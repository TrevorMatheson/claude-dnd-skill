"""Web app plan step S13: signed tickets and site-to-game commands.

AC12 — A ticket older than about 60 seconds, reused, or with a bad signature
       is refused by the game server. (Reuse is seats.redeem's job: see
       tests/test_seats.py. This file pins the signature and the clock.)
D23  — A valid code gets the player a signed ticket that lasts about 60
       seconds, signed with a secret both servers share.

API this file assumes (skills/dnd/display/seat_ticket.py, plan "Shape"):

    class BadTicket(ValueError)
        Raised by read_ticket and read_command for an expired, tampered,
        malformed or wrongly-signed string.

    make_ticket(secret: str, payload: dict) -> str
        payload = {jti, campaign, code, character, identity, name, host}.
        Returns a URL-safe string (it rides in /phone?ticket=...).
    read_ticket(secret: str, s: str, max_age: int = 60) -> dict
        The payload back, or BadTicket. Age is measured with time.time()
        (itsdangerous's own clock), so a test freezes it by patching
        time.time.

    make_command(secret: str, payload: dict) -> str
    read_command(secret: str, s: str, max_age: int = 30) -> dict
        Site-to-game calls (/session/start, /session/end, /session/note).
        Tickets and commands are signed apart (different salt): a ticket,
        which a player carries in a URL, is never accepted as a command,
        and a command is never accepted as a ticket.

    shared_secret() -> str
        MYDM_SHARED_SECRET when set; otherwise the contents of
        runtime_paths.rt(".mydm_secret"), created once (O_EXCL) by whichever
        process asks first, then read by every later call.
"""
from __future__ import annotations

import importlib
import os
import pathlib
import sys
import unittest
import uuid
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
if str(DISPLAY) not in sys.path:
    sys.path.insert(0, str(DISPLAY))

SECRET = "qa-shared-secret-" + "x" * 32
T0 = 1_800_000_000.0


def _ticket_payload(**over):
    p = {"jti": uuid.uuid4().hex, "campaign": "qa-camp", "code": "ABCD",
         "character": "Havoc", "identity": "user:1", "name": "Trev", "host": False}
    p.update(over)
    return p


def _flip(s: str, i: int) -> str:
    """s with the character at i swapped for a different URL-safe one."""
    c = s[i]
    new = "B" if c != "B" else "C"
    return s[:i] + new + s[i + 1:]


class _Base(unittest.TestCase):
    def setUp(self):
        # Imported per test: while the module is missing, every test fails on
        # its own with "No module named 'seat_ticket'".
        self.st = importlib.import_module("seat_ticket")


class TestTicket(_Base):
    def test_good_ticket_round_trips(self):
        p = _ticket_payload(host=True)
        s = self.st.make_ticket(SECRET, p)
        self.assertIsInstance(s, str)
        self.assertEqual(self.st.read_ticket(SECRET, s), p)

    def test_ticket_is_url_safe(self):
        s = self.st.make_ticket(SECRET, _ticket_payload(name="Ève & Zoë?/=+"))
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
        self.assertTrue(set(s) <= allowed, f"ticket needs URL escaping: {s!r}")

    def test_59_seconds_old_is_accepted(self):
        p = _ticket_payload()
        with mock.patch("time.time", return_value=T0):
            s = self.st.make_ticket(SECRET, p)
        with mock.patch("time.time", return_value=T0 + 59):
            self.assertEqual(self.st.read_ticket(SECRET, s), p)

    def test_61_seconds_old_is_refused(self):
        with mock.patch("time.time", return_value=T0):
            s = self.st.make_ticket(SECRET, _ticket_payload())
        with mock.patch("time.time", return_value=T0 + 61):
            with self.assertRaises(self.st.BadTicket):
                self.st.read_ticket(SECRET, s)

    def test_tampered_payload_is_refused(self):
        s = self.st.make_ticket(SECRET, _ticket_payload())
        with self.assertRaises(self.st.BadTicket):
            self.st.read_ticket(SECRET, _flip(s, 5))

    def test_tampered_signature_is_refused(self):
        s = self.st.make_ticket(SECRET, _ticket_payload())
        cut = s.rfind(".")
        self.assertGreater(cut, 0, "expected payload.timestamp.signature")
        mid = cut + 1 + (len(s) - cut - 1) // 2
        with self.assertRaises(self.st.BadTicket):
            self.st.read_ticket(SECRET, _flip(s, mid))

    def test_other_secret_is_refused(self):
        s = self.st.make_ticket("some-other-secret-" + "y" * 32, _ticket_payload())
        with self.assertRaises(self.st.BadTicket):
            self.st.read_ticket(SECRET, s)

    def test_garbage_is_refused(self):
        for junk in ("", "abc", "a.b.c", "....", "%00"):
            with self.subTest(junk=junk):
                with self.assertRaises(self.st.BadTicket):
                    self.st.read_ticket(SECRET, junk)


class TestCommand(_Base):
    def test_command_round_trips(self):
        p = {"op": "start", "code": "ABCD", "campaign": "qa-camp"}
        self.assertEqual(self.st.read_command(SECRET, self.st.make_command(SECRET, p)), p)

    def test_31_seconds_old_command_is_refused(self):
        p = {"op": "end"}
        with mock.patch("time.time", return_value=T0):
            s = self.st.make_command(SECRET, p)
        with mock.patch("time.time", return_value=T0 + 29):
            self.assertEqual(self.st.read_command(SECRET, s), p)
        with mock.patch("time.time", return_value=T0 + 31):
            with self.assertRaises(self.st.BadTicket):
                self.st.read_command(SECRET, s)

    def test_a_ticket_is_not_a_command(self):
        # A player holds their ticket in a URL; it must never end the session.
        t = self.st.make_ticket(SECRET, _ticket_payload())
        with self.assertRaises(self.st.BadTicket):
            self.st.read_command(SECRET, t)

    def test_a_command_is_not_a_ticket(self):
        c = self.st.make_command(SECRET, _ticket_payload())
        with self.assertRaises(self.st.BadTicket):
            self.st.read_ticket(SECRET, c)


class TestSharedSecret(_Base):
    def test_env_wins(self):
        with mock.patch.dict(os.environ, {"MYDM_SHARED_SECRET": "from-the-env-" + "z" * 32}):
            self.assertEqual(self.st.shared_secret(), "from-the-env-" + "z" * 32)

    def test_file_created_once_in_runtime_dir_and_reused(self):
        from runtime_paths import rt
        path = pathlib.Path(rt(".mydm_secret"))
        old = path.read_bytes() if path.exists() else None

        def restore():
            if old is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(old)
        self.addCleanup(restore)
        path.unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if k != "MYDM_SHARED_SECRET"}
        with mock.patch.dict(os.environ, env, clear=True):
            first = self.st.shared_secret()
            self.assertTrue(path.exists(), "the secret file was not written to rt('.mydm_secret')")
            self.assertGreaterEqual(len(first), 32, "the secret is too short")
            self.assertEqual(path.read_text(encoding="utf-8").strip(), first)
            self.assertEqual(self.st.shared_secret(), first)

    def test_existing_file_is_read_not_replaced(self):
        from runtime_paths import rt
        path = pathlib.Path(rt(".mydm_secret"))
        old = path.read_bytes() if path.exists() else None
        self.addCleanup(lambda: path.write_bytes(old) if old is not None else path.unlink(missing_ok=True))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("written-by-the-site-" + "q" * 32, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "MYDM_SHARED_SECRET"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.st.shared_secret(), "written-by-the-site-" + "q" * 32)


class TestGitignore(unittest.TestCase):
    def test_secret_file_is_ignored(self):
        text = (REPO / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".mydm_secret", text)


if __name__ == "__main__":
    unittest.main()
