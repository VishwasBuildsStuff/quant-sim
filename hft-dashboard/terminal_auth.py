"""Local account storage for the EXCHEQUER terminal UI."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path
from datetime import datetime

PBKDF2_ITERATIONS = 310_000
USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}\Z")
MAX_PASSWORD_LENGTH = 128


class AccountError(ValueError):
    pass


def account_file() -> Path:
    appdata = os.environ.get("LOCALAPPDATA")
    base = Path(appdata) if appdata else Path.home() / ".local" / "share"
    return base / "EXCHEQUER" / "accounts.json"


class AccountStore:
    """Store per-machine accounts with salted PBKDF2-HMAC-SHA256 hashes."""

    def __init__(self, path: Path | None = None):
        self.path = path or account_file()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise AccountError("The local account file could not be read.") from exc
        if not isinstance(data, dict):
            raise AccountError("The local account file has an invalid format.")
        return data

    def _write(self, accounts: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(accounts, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    @staticmethod
    def _derive(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)

    def register(self, username: str, password: str, confirmation: str) -> str:
        username = username.strip()
        if not USERNAME_RE.fullmatch(username):
            raise AccountError("Use 3–32 letters, numbers, dots, dashes, or underscores for the username.")
        if not password or len(password) < 12 or len(password) > MAX_PASSWORD_LENGTH:
            raise AccountError("Password must be 12–128 characters.")
        if password != confirmation:
            raise AccountError("Passwords do not match.")
        accounts = self._read()
        existing = next((name for name in accounts if name.casefold() == username.casefold()), None)
        if existing:
            raise AccountError("That username is already registered on this computer.")
        salt = secrets.token_bytes(16)
        accounts[username] = {
            "salt": salt.hex(),
            "password_hash": self._derive(password, salt).hex(),
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "kdf": "pbkdf2_hmac_sha256",
            "iterations": PBKDF2_ITERATIONS,
        }
        self._write(accounts)
        return username

    def authenticate(self, username: str, password: str) -> str:
        accounts = self._read()
        saved_name = next((name for name in accounts if name.casefold() == username.strip().casefold()), None)
        if saved_name is None or not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
            raise AccountError("Username or password is incorrect.")
        try:
            record = accounts[saved_name]
            salt = bytes.fromhex(record["salt"])
            iterations = int(record.get("iterations", PBKDF2_ITERATIONS))
            if iterations < 100_000 or iterations > 2_000_000:
                raise ValueError("Unsupported KDF settings")
            actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()
            expected = str(record["password_hash"])
        except (KeyError, ValueError, TypeError) as exc:
            raise AccountError("The local account record is invalid.") from exc
        if not hmac.compare_digest(actual, expected):
            raise AccountError("Username or password is incorrect.")
        return saved_name
