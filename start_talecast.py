#!/usr/bin/env python3
"""
start_talecast.py — start, stop or check Talecast on this computer: the site and the game.

    python start_talecast.py              # start both, reachable from phones on this network
    python start_talecast.py --no-lan     # this computer only
    python start_talecast.py status       # exit 0 when both answer, 1 otherwise
    python start_talecast.py stop

The site (accounts, characters, campaigns, room codes) runs on :5000 and the
game (TV and phones) on :5001 (spec 2026-11-29, D25). They are separate
processes, so stopping or losing the site never stops a running game.

Only the standard library is imported up front, so a missing package gives
the one install line instead of a traceback.
"""
from __future__ import annotations

import argparse
import importlib
import os
import pathlib
import signal
import subprocess
import sys
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent
WEB_DIR = REPO / "web"
DISPLAY_DIR = REPO / "skills" / "dnd" / "display"
SCRIPTS_DIR = REPO / "skills" / "dnd" / "scripts"
for _p in (DISPLAY_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import paths  # noqa: E402  (stdlib only)
import start_display  # noqa: E402  (stdlib only)

# Everything the site and the game import. Module name, not package name.
REQUIRED = ("flask", "flask_cors", "sqlalchemy", "alembic", "flask_login", "flask_wtf", "argon2",
            "cryptography", "anthropic")
PIP_LINE = "pip install -r requirements.txt"


def _site_port() -> int:
    return int(os.environ.get("MYDM_PORT") or 5000)


def _game_url() -> str:
    return (os.environ.get("MYDM_GAME_URL") or f"http://127.0.0.1:{start_display.PORT}").rstrip("/")


def _pid_file() -> pathlib.Path:
    return paths.runtime_dir() / "web.pid"


def _log_file() -> pathlib.Path:
    return paths.runtime_dir() / "web.log"


def missing_packages() -> list:
    # find_spec, not import: the game's scripts folder (on sys.path here) has a
    # calendar.py that hides the stdlib one, and importing anthropic needs it.
    import importlib.util
    missing = []
    for name in REQUIRED:
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(name)
    return missing


def _answers(url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _site_up() -> bool:
    return _answers(f"http://127.0.0.1:{_site_port()}/healthz")


def _game_up() -> bool:
    return _answers(f"{_game_url()}/ping")


def _stop_site() -> bool:
    pid_file = _pid_file()
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass
    try:
        pid_file.unlink()
    except OSError:
        pass
    return True


def _start_site(lan: bool) -> int:
    _stop_site()
    env = dict(os.environ, PYTHONUTF8="1")
    env.setdefault("MYDM_HOST", "0.0.0.0" if lan else "127.0.0.1")
    env["PYTHONPATH"] = str(WEB_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    log_path = _log_file()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "w", encoding="utf-8")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
                               | subprocess.CREATE_NO_WINDOW)
    else:
        kw["start_new_session"] = True
    proc = subprocess.Popen([sys.executable, "-m", "talecast_web"], stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=env, cwd=str(WEB_DIR), **kw)
    _pid_file().write_text(str(proc.pid), encoding="utf-8")
    for _ in range(120):  # the first start also creates and migrates the database
        time.sleep(0.25)
        if _site_up():
            return 0
        if proc.poll() is not None:
            print(f"The site stopped right away. Last lines of {log_path}:")
            try:
                print("".join(log_path.read_text(encoding="utf-8", errors="replace")
                              .splitlines(keepends=True)[-15:]))
            except OSError:
                pass
            return 1
    print(f"The site did not answer within 30 s - see {log_path}")
    return 1


def start(lan: bool = True) -> int:
    missing = missing_packages()
    if missing:
        print(f"Talecast needs some Python packages first (missing: {', '.join(missing)}).")
        print(f"From {REPO}, run once:")
        print(f"    {PIP_LINE}")
        return 1
    code = start_display.start(lan)
    if code != 0:
        return code
    code = _start_site(lan)
    if code != 0:
        print("The game is running; the site is not.")
        return code
    port = _site_port()
    print(f"Site running - this computer: http://localhost:{port}")
    if lan:
        ip = start_display.lan_ip()
        if ip:
            print(f"  Phones (same network):      http://{ip}:{port}")
            if not _answers(f"http://{ip}:{port}/healthz", timeout=2):
                print("  ! That address doesn't answer from this machine - check the firewall "
                      "(`python skills/dnd/scripts/doctor.py` explains the rule).")
    print("Stop both with: python start_talecast.py stop")
    return 0


def stop() -> int:
    site = _stop_site()
    game = start_display._stop()
    print("Site stopped." if site else "Site was not running.")
    print("Game stopped." if game else "Game was not running.")
    return 0


def status() -> int:
    site, game = _site_up(), _game_up()
    print(f"Site: {'running' if site else 'not running'} (localhost:{_site_port()})")
    print(f"Game: {'running' if game else 'not running'} ({_game_url()})")
    return 0 if site and game else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python start_talecast.py",
                                description="Start, stop or check Talecast: the site (:5000) and the game (:5001).")
    p.add_argument("action", nargs="?", default="start", choices=["start", "stop", "status"],
                   help="start (default), stop or status")
    p.add_argument("--no-lan", action="store_true",
                   help="this computer only; phones and the TV can't connect")
    a = p.parse_args(sys.argv[1:] if argv is None else argv)
    if a.action == "stop":
        return stop()
    if a.action == "status":
        return status()
    return start(lan=not a.no_lan)


if __name__ == "__main__":
    sys.exit(main())
