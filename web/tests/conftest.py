"""pytest setup for the web app: keep every test away from real data.

This mirrors tests/__init__.py for the game suite. At import time (before any
test module imports mydm_web) it points the data root, runtime dir, TTS cache
and home directory at a throwaway temp directory, so neither the site nor the
repo game code it imports can touch ~/.claude/dnd or the code folder.

It also puts web/ on sys.path so tests can `import mydm_web`.

Run from the repo (worktree) root:

    python -m pytest web/tests

Do not add an __init__.py to web/tests: the repo's own tests/ package is named
"tests" and the two would clash.
"""
import atexit
import os
import pathlib
import shutil
import sys
import tempfile

import pytest

WEB_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = WEB_DIR.parent

if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))

REAL_HOME = os.path.expanduser("~")

if not os.environ.get("DND_TEST_SANDBOX"):
    _sandbox = pathlib.Path(tempfile.mkdtemp(prefix="mydm-web-tests-"))
    _home = _sandbox / "home"
    _home.mkdir()
    os.environ["DND_TEST_SANDBOX"] = str(_sandbox)
    os.environ["DND_TEST_REAL_HOME"] = REAL_HOME
    os.environ["DND_CAMPAIGN_ROOT"] = str(_sandbox / "dnd")
    os.environ["DND_RUNTIME_DIR"] = str(_sandbox / "dnd" / ".runtime")
    os.environ["DND_TTS_CACHE_DIR"] = str(_sandbox / "tts-cache")
    # Nothing listens on the discard port: a call to the live TV/game server
    # gets "connection refused" instead of reaching a real game.
    os.environ["DND_DISPLAY_URL"] = "http://127.0.0.1:9"
    for _k in ("GEMINI_API_KEY", "DND_TTS_KEY", "GOOGLE_API_KEY"):
        os.environ.pop(_k, None)
    os.environ["HOME"] = str(_home)
    os.environ["USERPROFILE"] = str(_home)
    atexit.register(shutil.rmtree, str(_sandbox), ignore_errors=True)

# No site setting may leak in from the developer's shell.
for _k in list(os.environ):
    if _k.startswith("MYDM_"):
        os.environ.pop(_k)
os.environ["MYDM_GAME_URL"] = "http://127.0.0.1:9"
os.environ["MYDM_COMPANION"] = "fake"

SANDBOX = pathlib.Path(os.environ["DND_TEST_SANDBOX"])
DATA_ROOT = pathlib.Path(os.environ["DND_CAMPAIGN_ROOT"])
RUNTIME_DIR = pathlib.Path(os.environ["DND_RUNTIME_DIR"])


@pytest.fixture
def sandbox():
    """The temp data root, runtime dir and repo root the tests run against."""
    return {
        "sandbox": SANDBOX,
        "data_root": DATA_ROOT,
        "runtime_dir": RUNTIME_DIR,
        "repo_root": REPO_ROOT,
        "web_dir": WEB_DIR,
    }


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "mydm-test.db"


@pytest.fixture
def db_url(db_path):
    return "sqlite:///" + db_path.as_posix()


@pytest.fixture
def make_app(db_url):
    """Build an app on a temp SQLite file; extra config overrides defaults."""
    from mydm_web import create_app

    def _make(**overrides):
        config = {
            "TESTING": True,
            "MYDM_DATABASE_URL": db_url,
            "MYDM_SECRET_KEY": "test-secret-key",
        }
        config.update(overrides)
        return create_app(config)

    return _make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return app.test_client()
