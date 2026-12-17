"""Oflayn litsenziya kaliti (Ed25519).

Kalit ko'rinishi:  HRA1.<payload base64url>.<imzo base64url>
payload — JSON: {"v":1,"id","company","plan","limits":{...},"issued":"YYYY-MM-DD","expires":"YYYY-MM-DD"}
Imzo `HRA1.<payload>` baytlari ustidan qo'yiladi.

Dastur faqat `vendor_keys.txt` dagi ochiq kalitlarga ishonadi (dastur bilan birga yig'iladi). Muhit o'zgaruvchisi
yoki sozlama orqali yangi ishonchli kalit qo'shib bo'lmaydi — aks holda har kim o'ziga kalit yozib olardi.

Holatlar:
  open     — dasturda ochiq kalit yo'q: cheklov umuman yo'q (2.13.0 gacha bo'lgan xatti-harakat)
  trial    — sinov muddati (birinchi ishga tushgandan TRIAL_DAYS kun)
  active   — amaldagi litsenziya
  grace    — muddat tugadi, lekin GRACE_DAYS kun hali ishlaydi
  expired  — muddat tugagan: UNLICENSED cheklovlari
  invalid  — kalit buzilgan yoki boshqa sotuvchiniki: UNLICENSED cheklovlari
  none     — kalit yo'q, sinov tugagan: UNLICENSED cheklovlari

Cheklovlar hech narsani o'chirmaydi va yashirmaydi: faqat yangi rol, kanal, telefon ulanishi va oylik AI so'rovlari
cheklanadi. Mavjud ma'lumot joyida qoladi.
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .plans import UNLIMITED, normalize_limits

PREFIX = "HRA1"
LICENSE_KEY = "license_key"
FIRST_RUN_KEY = "license_first_run"
SIGNING_KEY = "license_signing_secret"      # sotuvchi rejimi; _secret bilan tugagani uchun AppStore shifrlaydi
TRIAL_DAYS = 14
GRACE_DAYS = 7
MAX_KEY_LEN = 4096

OPEN_LIMITS = {"roles": UNLIMITED, "channels": UNLIMITED, "ai_requests": UNLIMITED, "phone": True}
TRIAL_LIMITS = {"roles": 5, "channels": 5, "ai_requests": 2000, "phone": True}
UNLICENSED_LIMITS = {"roles": 1, "channels": 1, "ai_requests": 100, "phone": False}

_VENDOR_FILE = Path(__file__).with_name("vendor_keys.txt")


class LicenseError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _today() -> _dt.date:
    return _dt.datetime.now(_dt.timezone.utc).date()


# ---------------------------------------------------------------- kalitlar
def parse_public_key(text: str) -> bytes:
    """Ochiq kalit: 32 bayt, base64 yoki base64url."""
    t = (text or "").strip()
    try:
        raw = base64.b64decode(t + "=" * (-len(t) % 4), altchars=b"-_" if ("-" in t or "_" in t) else None,
                               validate=False)
    except Exception:
        raise LicenseError("bad_public_key") from None
    if len(raw) != 32:
        raise LicenseError("bad_public_key")
    return raw


def vendor_keys(path: Path | None = None) -> list[bytes]:
    p = path or _VENDOR_FILE
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        try:
            out.append(parse_public_key(ln))
        except LicenseError:
            continue
    return out


def generate_keypair() -> tuple[str, str]:
    """(yopiq kalit, ochiq kalit) — ikkalasi base64. Yopiq kalit faqat sotuvchida qoladi."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    priv = Ed25519PrivateKey.generate()
    sk = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    pk = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(sk).decode(), base64.b64encode(pk).decode()


def public_of(secret_b64: str) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    priv = Ed25519PrivateKey.from_private_bytes(_secret_bytes(secret_b64))
    return base64.b64encode(priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def _secret_bytes(secret_b64: str) -> bytes:
    try:
        raw = base64.b64decode((secret_b64 or "").strip())
    except Exception:
        raise LicenseError("bad_signing_key") from None
    if len(raw) != 32:
        raise LicenseError("bad_signing_key")
    return raw


# ---------------------------------------------------------------- chiqarish va tekshirish
def _date(s: Any, field_name: str) -> _dt.date:
    try:
        return _dt.date.fromisoformat(str(s))
    except ValueError:
        raise LicenseError("bad_license", field_name) from None


def issue(secret_b64: str, *, company: str, plan: str, limits: dict, expires: str,
          issued: str | None = None, lic_id: str | None = None) -> str:
    """Sotuvchi tomonida litsenziya chiqarish."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    company = " ".join(str(company or "").split())[:120]
    if not company:
        raise LicenseError("bad_license", "company")
    plan = str(plan or "").strip()[:32]
    if not plan:
        raise LicenseError("bad_license", "plan")
    issued_d = _date(issued or _today().isoformat(), "issued")
    expires_d = _date(expires, "expires")
    if expires_d < issued_d:
        raise LicenseError("bad_license", "expires")
    payload = {"v": 1, "id": lic_id or secrets.token_hex(6), "company": company, "plan": plan,
               "limits": normalize_limits(limits or {}),
               "issued": issued_d.isoformat(), "expires": expires_d.isoformat()}
    body = _b64e(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    head = f"{PREFIX}.{body}"
    sig = Ed25519PrivateKey.from_private_bytes(_secret_bytes(secret_b64)).sign(head.encode("ascii"))
    return f"{head}.{_b64e(sig)}"


def verify(key: str, keys: list[bytes] | None = None) -> dict:
    """Imzo va tuzilmani tekshiradi; muddatga qaramaydi. Xato bo'lsa LicenseError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    key = "".join((key or "").split())
    if not key or len(key) > MAX_KEY_LEN:
        raise LicenseError("bad_license", "format")
    parts = key.split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("bad_license", "format")
    try:
        sig = _b64d(parts[2])
        payload = json.loads(_b64d(parts[1]).decode("utf-8"))
    except Exception:
        raise LicenseError("bad_license", "format") from None
    trusted = vendor_keys() if keys is None else keys
    if not trusted:
        raise LicenseError("no_vendor_key")
    msg = f"{parts[0]}.{parts[1]}".encode("ascii")
    for pk in trusted:
        try:
            Ed25519PublicKey.from_public_bytes(pk).verify(sig, msg)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise LicenseError("bad_license", "signature")
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise LicenseError("bad_license", "version")
    try:
        limits = normalize_limits(payload.get("limits") or {})
    except ValueError:
        raise LicenseError("bad_license", "limits") from None
    return {"id": str(payload.get("id", ""))[:40], "company": str(payload.get("company", ""))[:120],
            "plan": str(payload.get("plan", ""))[:32], "limits": limits,
            "issued": _date(payload.get("issued"), "issued").isoformat(),
            "expires": _date(payload.get("expires"), "expires").isoformat()}


# ---------------------------------------------------------------- holat
@dataclass
class Status:
    state: str
    limits: dict
    company: str = ""
    plan: str = ""
    expires: str = ""
    days_left: int | None = None
    error: str = ""
    lic_id: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def enforced(self) -> bool:
        return self.state != "open"

    def to_dict(self) -> dict:
        return {"state": self.state, "enforced": self.enforced, "limits": dict(self.limits),
                "company": self.company, "plan": self.plan, "expires": self.expires,
                "days_left": self.days_left, "error": self.error, "id": self.lic_id}


def first_run(store, today: _dt.date | None = None) -> _dt.date:
    from ..store import GLOBAL
    raw = store.get(GLOBAL, FIRST_RUN_KEY)
    try:
        return _dt.date.fromisoformat(str(raw))
    except (TypeError, ValueError):
        d = today or _today()
        store.set(GLOBAL, FIRST_RUN_KEY, d.isoformat())
        return d


def status(store, *, keys: list[bytes] | None = None, today: _dt.date | None = None) -> Status:
    from ..store import GLOBAL
    trusted = vendor_keys() if keys is None else keys
    if not trusted:
        return Status("open", dict(OPEN_LIMITS))
    today = today or _today()
    key = store.get(GLOBAL, LICENSE_KEY) or ""
    if key:
        try:
            info = verify(key, trusted)
        except LicenseError as e:
            return Status("invalid", dict(UNLICENSED_LIMITS), error=e.code + (f":{e.detail}" if e.detail else ""))
        exp = _dt.date.fromisoformat(info["expires"])
        left = (exp - today).days
        base = dict(company=info["company"], plan=info["plan"], expires=info["expires"], lic_id=info["id"])
        if left >= 0:
            return Status("active", info["limits"], days_left=left, **base)
        if left >= -GRACE_DAYS:
            return Status("grace", info["limits"], days_left=GRACE_DAYS + left, **base)
        return Status("expired", dict(UNLICENSED_LIMITS), days_left=0, **base)
    start = first_run(store, today)
    left = TRIAL_DAYS - (today - start).days
    if left > 0:
        return Status("trial", dict(TRIAL_LIMITS), days_left=left,
                      expires=(start + _dt.timedelta(days=TRIAL_DAYS)).isoformat())
    return Status("none", dict(UNLICENSED_LIMITS), days_left=0)


def apply(store, key: str, *, keys: list[bytes] | None = None) -> dict:
    """Mijoz kalitni kiritadi: avval tekshiriladi, keyin saqlanadi."""
    from ..store import GLOBAL
    key = "".join((key or "").split())
    info = verify(key, keys)
    store.set(GLOBAL, LICENSE_KEY, key)
    return info


def remove(store) -> None:
    from ..store import GLOBAL
    store.set(GLOBAL, LICENSE_KEY, None)
