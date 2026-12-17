"""Ilova ombori (app.db): panel foydalanuvchilari, kirish sessiyalari va sozlamalar.

Barcha sozlamalar (Gemini kaliti, Telegram sessiyasi, ovoz, kanallar ...) panelning "Sozlamalar" bo'limidan
o'zgartiriladi va shu yerda saqlanadi — .env fayllarini qo'lda tahrirlash shart emas.

Sozlama ko'lami: avval agent (workspace) ning o'zi, topilmasa umumiy ("_global") qiymat, u ham bo'lmasa .env.
Maxfiy qiymatlar (barcha API kalitlari, Telegram sessiyasi) shifrlanadi:
- Windows'da DPAPI — fayl boshqa kompyuterga yoki boshqa Windows foydalanuvchisiga ko'chirilsa ochilmaydi;
- boshqa tizimlarda (yoki DPAPI ishlamasa) AES-256-GCM — kalit app.db yonidagi `app.db.key` faylida (faqat egasi
  o'qiy oladi, 0600). app.db yolg'iz o'zi (zaxira nusxa, yuborilgan fayl) kalitlarni ochib bermaydi.
Eski "b64:" yozuvlar (2.x, shifrlanmagan) ombor ochilganda avtomatik qayta shifrlanadi.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

GLOBAL = "_global"
SECRET_KEYS = {"gemini_api_key", "tg_api_hash", "tg_session"}
SECRET_SUFFIXES = ("_api_key", "_secret", "_access_token")   # 3.0: har qanday provayder/kanal kaliti
SESSION_DAYS = 30


def is_secret(key: str) -> bool:
    return key in SECRET_KEYS or key.endswith(SECRET_SUFFIXES)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'hr',          -- admin | hr
    lang TEXT NOT NULL DEFAULT 'uz',          -- uz | uz_cyrl | ru | en
    workspace TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (scope, key)
);
"""


# ----------------------------------------------------------------------- shifrlash
def _dpapi(data: bytes, encrypt: bool) -> bytes | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = Blob(len(data), buf), Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, None, None, None, 0x01, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        return None
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _aes(key: bytes | None):
    if not key:
        return None
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:          # kutubxona yo'q — eski usul (b64) qoladi
        return None
    return AESGCM(key)


def seal(value: str, aes_key: bytes | Callable[[], bytes | None] | None = None) -> str:
    """Maxfiy qiymatni saqlash shakli: dpapi: (Windows) → aes: (kalit fayli bilan) → b64: (shifrlanmagan, eski).
    aes_key funksiya bo'lishi mumkin — kalit fayli faqat DPAPI ishlamaganda yaratiladi."""
    raw = value.encode("utf-8")
    enc = _dpapi(raw, True)
    if enc is not None:
        sealed = "dpapi:" + base64.b64encode(enc).decode()
        if unseal(sealed) == value:      # Windows shifrlash ishlamasa kalit yo'qolmasin
            return sealed
    if callable(aes_key):
        aes_key = aes_key()
    aead = _aes(aes_key)
    if aead is not None:
        nonce = secrets.token_bytes(12)
        sealed = "aes:" + base64.b64encode(nonce + aead.encrypt(nonce, raw, b"hr-agent")).decode()
        if unseal(sealed, aes_key) == value:
            return sealed
    return "b64:" + base64.b64encode(raw).decode()


def unseal(value: str, aes_key: bytes | None = None) -> str:
    kind, _, body = value.partition(":")
    try:
        if kind == "dpapi":
            dec = _dpapi(base64.b64decode(body), False)
            return dec.decode("utf-8") if dec is not None else ""
        if kind == "aes":
            aead = _aes(aes_key)
            if aead is None:
                return ""
            blob = base64.b64decode(body)
            return aead.decrypt(blob[:12], blob[12:], b"hr-agent").decode("utf-8")
        if kind == "b64":
            return base64.b64decode(body).decode("utf-8")
    except Exception:  # noqa: BLE001 — buzilgan qiymat yoki boshqa kalit — bo'sh deb hisoblanadi
        return ""
    return value


def _load_key(path: Path, *, create: bool) -> bytes | None:
    """AES kaliti (32 bayt) fayldan; yo'q bo'lsa va create=True — yangisini yaratadi (0600)."""
    try:
        data = path.read_bytes()
        if len(data) == 32:
            return data
    except FileNotFoundError:
        pass
    except OSError:
        return None
    if not create:
        return None
    key = secrets.token_bytes(32)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
    except OSError:
        return None
    return key


# ------------------------------------------------------------------------- parol
def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 200_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(pw, bytes.fromhex(salt)).split("$")[2], dk)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AppStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        self.key_path = self.path.with_name(self.path.name + ".key")
        self._key: bytes | None = _load_key(self.key_path, create=False)
        self._upgrade_secrets()

    def _aes_key(self) -> bytes | None:
        if self._key is None:
            self._key = _load_key(self.key_path, create=True)
        return self._key

    def _upgrade_secrets(self) -> None:
        """2.x dan qolgan "b64:" (shifrlanmagan) maxfiy qiymatlarni shifrlab qayta yozish."""
        for r in self._q("SELECT scope, key, value FROM settings"):
            if not is_secret(r["key"]):
                continue
            try:
                stored = json.loads(r["value"])
            except ValueError:
                continue
            if not isinstance(stored, str) or (stored.startswith(("dpapi:", "aes:")) and unseal(stored, self._key)):
                continue
            plain = unseal(stored, self._key)
            if not plain:
                continue
            sealed = seal(plain, self._aes_key)
            if sealed != stored and not sealed.startswith("b64:"):
                self._x("UPDATE settings SET value=? WHERE scope=? AND key=?",
                        (json.dumps(sealed), r["scope"], r["key"]))

    def _q(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def _x(self, sql: str, params: tuple = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, params)
            return cur.lastrowid or cur.rowcount

    # ----------------------------------------------------------------- sozlamalar
    def get(self, scope: str, key: str, default: Any = None, *, inherit: bool = True) -> Any:
        for sc in ([scope, GLOBAL] if inherit and scope != GLOBAL else [scope]):
            rows = self._q("SELECT value FROM settings WHERE scope=? AND key=?", (sc, key))
            if rows:
                raw = rows[0]["value"]
                if is_secret(key):
                    return unseal(json.loads(raw), self._key) or default
                return json.loads(raw)
        return default

    def set(self, scope: str, key: str, value: Any) -> None:
        if value is None or value == "":
            self._x("DELETE FROM settings WHERE scope=? AND key=?", (scope, key))
            return
        stored = seal(str(value), self._aes_key) if is_secret(key) else value
        self._x("INSERT INTO settings (scope, key, value) VALUES (?,?,?) ON CONFLICT(scope, key) "
                "DO UPDATE SET value=excluded.value", (scope, key, json.dumps(stored, ensure_ascii=False)))

    def has(self, scope: str, key: str) -> bool:
        return bool(self._q("SELECT 1 FROM settings WHERE scope=? AND key=?", (scope, key)))

    def scope_items(self, scope: str) -> dict[str, Any]:
        out = {}
        for r in self._q("SELECT key FROM settings WHERE scope=?", (scope,)):
            out[r["key"]] = self.get(scope, r["key"], inherit=False)
        return out

    # ------------------------------------------------------------ foydalanuvchilar
    def user_count(self) -> int:
        return int(self._q("SELECT COUNT(*) n FROM users")[0]["n"])

    def create_user(self, username: str, name: str, password: str, *, workspace: str, role: str = "hr",
                    lang: str = "uz") -> dict:
        if len(password) < 6:
            raise ValueError("password_short")
        if self._q("SELECT 1 FROM users WHERE username=?", (username.strip(),)):
            raise ValueError("username_taken")
        uid = self._x("INSERT INTO users (username, name, pw_hash, role, lang, workspace, created_at) "
                      "VALUES (?,?,?,?,?,?,?)", (username.strip(), name.strip() or username.strip(),
                                                hash_password(password), role, lang, workspace,
                                                _now().isoformat(timespec="seconds")))
        return self.user(uid)  # type: ignore[return-value]

    def user(self, uid: int) -> dict | None:
        rows = self._q("SELECT id, username, name, role, lang, workspace, created_at FROM users WHERE id=?", (uid,))
        return dict(rows[0]) if rows else None

    def users(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT id, username, name, role, lang, workspace, created_at FROM users "
                                         "ORDER BY id")]

    def update_user(self, uid: int, **fields: Any) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in ("name", "lang", "role", "workspace") and v is not None}
        if "password" in fields and fields["password"]:
            if len(fields["password"]) < 6:
                raise ValueError("password_short")
            allowed["pw_hash"] = hash_password(fields["password"])
        if allowed:
            sets = ", ".join(f"{k}=?" for k in allowed)
            self._x(f"UPDATE users SET {sets} WHERE id=?", (*allowed.values(), uid))
        return self.user(uid)

    def delete_user(self, uid: int) -> None:
        self._x("DELETE FROM sessions WHERE user_id=?", (uid,))
        self._x("DELETE FROM users WHERE id=?", (uid,))

    def login(self, username: str, password: str) -> str | None:
        rows = self._q("SELECT id, pw_hash FROM users WHERE username=?", (username.strip(),))
        if not rows or not check_password(password, rows[0]["pw_hash"]):
            return None
        return self.new_session(int(rows[0]["id"]))

    def new_session(self, uid: int) -> str:
        token = secrets.token_urlsafe(32)
        self._x("INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)",
                (token, uid, (_now() + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")))
        self._x("DELETE FROM sessions WHERE expires_at<?", (_now().isoformat(timespec="seconds"),))
        return token

    def session_user(self, token: str | None) -> dict | None:
        if not token:
            return None
        rows = self._q("SELECT user_id, expires_at FROM sessions WHERE token=?", (token,))
        if not rows or rows[0]["expires_at"] < _now().isoformat(timespec="seconds"):
            return None
        return self.user(int(rows[0]["user_id"]))

    def logout(self, token: str) -> None:
        self._x("DELETE FROM sessions WHERE token=?", (token,))
