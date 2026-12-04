"""S3: the one launcher, start_talecast.py (D25, AC1 unit part), and the doctor's
firewall check for the site's port 5000.

Plan: docs/specs/2026-11-29-web-app.plan.md, step S3 and "Shape".

What these tests assume about start_talecast.py (repo root):
  * `main(argv=None) -> int` parses `[start|stop|status] [--no-lan]`
    (default start); it may return the code or raise SystemExit with it.
  * module-level callables `start`, `stop`, `status`.
  * Importing it needs only the standard library: flask, sqlalchemy and the
    site package are imported later, so the dependency check can run (and
    print its line) on a machine where they are missing.
  * The dependency check covers the site's packages (sqlalchemy among them).
    When one is missing it prints a line containing exactly
    `pip install -r requirements.txt`, once, and `start` exits nonzero
    before starting anything.
  * `status` exits 0 only when both the site and the game answer, else 1.
    It reads the site port from MYDM_PORT (default 5000) and the game's
    internal URL from MYDM_GAME_URL (default http://127.0.0.1:5001), the
    same settings talecast_web/config.py uses. The status test points both at
    closed ports, so a real game or site running on this machine can't make
    it pass. web.pid/web.log live in the runtime dir, which tests/__init__.py
    sandboxes (DND_RUNTIME_DIR).

Never run `start` or `stop` for real here: start_display's stop kills the PID
in skills/dnd/display/app.pid, which is the real display's. The start test
hides a dependency and fails loudly if anything would be launched.

doctor.py: check_firewall reports a "firewall 5000" result next to
"firewall 5001", OK when an allow rule names the port (or allows this Python
on all ports), WARN with a netsh fix for localport=5000 otherwise.
"""
import contextlib
import importlib
import io
import os
import pathlib
import socket
import subprocess
import sys
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
LAUNCHER = REPO / "start_talecast.py"
sys.path.insert(0, str(REPO / "skills" / "dnd" / "display"))
sys.path.insert(0, str(REPO / "skills" / "dnd" / "scripts"))

import doctor  # noqa: E402

PIP_LINE = "pip install -r requirements.txt"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _env(**extra):
    env = dict(os.environ, PYTHONUTF8="1")
    env.update(extra)
    return env


def _load_launcher():
    """Import start_talecast fresh from the repo root."""
    if not LAUNCHER.exists():
        raise AssertionError(f"{LAUNCHER} does not exist")
    sys.modules.pop("start_talecast", None)
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    return importlib.import_module("start_talecast")


def _run_main(mod, argv):
    out = io.StringIO()
    code = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = mod.main(argv)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def _forbid(*_a, **_k):
    raise AssertionError("the launcher tried to start a process with a dependency missing")


class TestLauncherShape(unittest.TestCase):

    def test_file_exists_at_repo_root(self):
        self.assertTrue(LAUNCHER.exists(), "start_talecast.py is missing from the repo root")

    def test_exposes_start_stop_status_and_main(self):
        mod = _load_launcher()
        for name in ("start", "stop", "status", "main"):
            self.assertTrue(callable(getattr(mod, name, None)), f"start_talecast.{name} missing")

    def test_help_lists_actions_and_no_lan(self):
        self.assertTrue(LAUNCHER.exists(), "start_talecast.py is missing")
        r = subprocess.run([sys.executable, str(LAUNCHER), "--help"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60,
                           env=_env(), cwd=str(REPO))
        self.assertEqual(r.returncode, 0, r.stderr)
        for word in ("start", "stop", "status", "--no-lan"):
            self.assertIn(word, r.stdout)

    def test_imports_without_site_packages(self):
        """Import with flask/sqlalchemy/the site hidden: the dep check must still be reachable."""
        self.assertTrue(LAUNCHER.exists(), "start_talecast.py is missing")
        code = (
            "import sys\n"
            "for m in ('flask', 'flask_login', 'flask_wtf', 'sqlalchemy', 'alembic',"
            " 'argon2', 'talecast_web'):\n"
            "    sys.modules[m] = None\n"
            f"sys.path.insert(0, {str(REPO)!r})\n"
            "import start_talecast\n"
            "print('imported')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, env=_env(),
                           cwd=str(REPO))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("imported", r.stdout)


class TestStatus(unittest.TestCase):

    def test_status_with_nothing_running_exits_1(self):
        self.assertTrue(LAUNCHER.exists(), "start_talecast.py is missing")
        env = _env(MYDM_PORT=str(_free_port()), MYDM_GAME_URL="http://127.0.0.1:9")
        r = subprocess.run([sys.executable, str(LAUNCHER), "status"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60,
                           env=env, cwd=str(REPO))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class TestDependencyCheck(unittest.TestCase):

    def _start_with_sqlalchemy_hidden(self, argv):
        mod = _load_launcher()
        import start_display
        with mock.patch.dict(sys.modules, {"sqlalchemy": None}), \
                mock.patch.object(subprocess, "Popen", _forbid), \
                mock.patch.object(start_display, "start", _forbid), \
                mock.patch.object(start_display, "_stop", _forbid):
            return _run_main(mod, argv)

    def test_missing_sqlalchemy_prints_the_pip_line_and_fails(self):
        code, out = self._start_with_sqlalchemy_hidden(["start"])
        self.assertNotIn(code, (0, None), out)
        lines = [ln for ln in out.splitlines() if PIP_LINE in ln]
        self.assertEqual(len(lines), 1, f"expected the pip line once, got:\n{out}")

    def test_no_lan_is_accepted(self):
        code, out = self._start_with_sqlalchemy_hidden(["start", "--no-lan"])
        self.assertNotEqual(code, 2, f"--no-lan rejected by the argument parser:\n{out}")
        self.assertIn(PIP_LINE, out)


class TestDoctorFirewall5000(unittest.TestCase):

    @staticmethod
    def _rule(port):
        return ("Rule Name:                            test rule\n"
                "Enabled:                              Yes\n"
                "Direction:                            In\n"
                "Protocol:                             TCP\n"
                f"LocalPort:                            {port}\n"
                "Action:                               Allow\n")

    def _results(self, netsh_out):
        results = []
        fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=netsh_out, stderr="")
        with mock.patch.object(doctor.os, "name", "nt"), \
                mock.patch.object(doctor.subprocess, "run", return_value=fake):
            doctor.check_firewall(results)
        return {r["check"]: r for r in results}

    def test_rule_for_5001_only_warns_about_5000(self):
        res = self._results(self._rule(5001))
        self.assertIn("firewall 5001", res)
        self.assertEqual(res["firewall 5001"]["status"], doctor.OK)
        self.assertIn("firewall 5000", res, "doctor has no firewall check for the site's port 5000")
        self.assertEqual(res["firewall 5000"]["status"], doctor.WARN)
        self.assertIn("localport=5000", res["firewall 5000"]["fix"])

    def test_rules_for_both_ports_pass(self):
        res = self._results(self._rule(5000) + "\n\n" + self._rule(5001))
        self.assertEqual(res.get("firewall 5000", {}).get("status"), doctor.OK, res)
        self.assertEqual(res.get("firewall 5001", {}).get("status"), doctor.OK, res)

    def test_rule_for_5000_only_warns_about_5001(self):
        res = self._results(self._rule(5000))
        self.assertEqual(res.get("firewall 5000", {}).get("status"), doctor.OK, res)
        self.assertEqual(res["firewall 5001"]["status"], doctor.WARN)

    def test_firewall_5000_fix_is_shown_not_run(self):
        src = (REPO / "skills" / "dnd" / "scripts" / "doctor.py").read_text(encoding="utf-8")
        self.assertTrue("localport=5000" in src, "doctor.py shows no netsh fix for localport=5000")
        self.assertFalse('"add", "rule"' in src, "doctor.py must not add a firewall rule itself")


if __name__ == "__main__":
    unittest.main()
