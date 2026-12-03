"""Encryption for secrets kept in the database: each account's Claude API key (spec D43).

Fernet (AES-128-CBC + HMAC-SHA256) from `cryptography`. The key is
MYDM_SECRETS_KEY (a Fernet key: urlsafe base64 of 32 bytes), or, without one,
a key made once into <runtime>/.mydm_secrets_key and reused. Losing that file
means saved API keys can't be read back; users just add theirs again.
"""
import os

from cryptography.fernet import Fernet

from . import game

KEY_FILE = ".mydm_secrets_key"


def _stored_key() -> bytes:
    """Made once with O_EXCL (like the site's cookie key in config.py)."""
    path = game.runtime_dir() / KEY_FILE
    try:
        return path.read_bytes().strip()
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:   # another process made it first
        return path.read_bytes().strip()
    with os.fdopen(fd, "wb") as fh:
        fh.write(key)
    return key


def _fernet(app) -> Fernet:
    key = app.config.get("MYDM_SECRETS_KEY")
    if key:
        return Fernet(key.encode() if isinstance(key, str) else key)
    return Fernet(_stored_key())


def encrypt(app, text: str) -> str:
    return _fernet(app).encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(app, blob) -> str:
    """Raises cryptography.fernet.InvalidToken on a blob made with another key."""
    if isinstance(blob, str):
        blob = blob.encode("ascii")
    return _fernet(app).decrypt(bytes(blob)).decode("utf-8")
