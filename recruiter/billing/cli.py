"""2.14.0: sotuvchi uchun litsenziya buyruqlari (panelsiz, terminalda).

    python -m recruiter.billing.cli keygen --out sotuvchi.key
    python -m recruiter.billing.cli issue --key sotuvchi.key --company "Kompaniya MChJ" --plan biznes --months 12
    python -m recruiter.billing.cli verify --pub <ochiq kalit> HRA1....

Yopiq kalit fayli faqat sotuvchida qoladi. Ochiq kalitni recruiter/billing/vendor_keys.txt ga yozing va dasturni
qayta yig'ing. Chegaralar standart tarif shablonidan olinadi; --roles/--channels/--ai/--phone bilan o'zgartirish mumkin
(shablonda yo'q tarif uchun to'rttasi ham majburiy).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from pathlib import Path

from . import license as L
from . import plans as P


def _add_months(d: _dt.date, months: int) -> _dt.date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    import calendar
    return _dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _read_secret(path: str) -> str:
    text = Path(path).read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise L.LicenseError("bad_signing_key")
    return lines[0]


def cmd_keygen(a) -> int:
    out = Path(a.out)
    if out.exists() and not a.force:
        print(f"{out} allaqachon bor. Ustidan yozish uchun --force qo'shing.", file=sys.stderr)
        return 2
    sk, pk = L.generate_keypair()
    # Fayl boshidanoq faqat egasiga ochiq bo'lib yaratiladi (POSIX). Windows'da
    # bu bitlar ishlamaydi: u yerda kalitni foydalanuvchi papkasida saqlang.
    fd = os.open(str(out), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"# HR-Agent sotuvchi yopiq kaliti. Hech kimga bermang.\n{sk}\n")
    try:
        os.chmod(out, 0o600)                # --force bilan eski fayl ustiga yozilganda ham
    except OSError:
        pass
    print(f"Yopiq kalit: {out}")
    print("Ochiq kalit (vendor_keys.txt ga yozing):")
    print(pk)
    return 0


def cmd_issue(a) -> int:
    secret = _read_secret(a.key)
    plan = P.find(P.DEFAULT_PLANS, a.plan)
    if plan is None and None in (a.roles, a.channels, a.ai, a.phone):
        # Shablonda yo'q tarif: xato yozilgan nom cheksiz litsenziyaga aylanib ketmasin — hamma chegara aniq berilsin.
        raise P.PlanError("bad_plan", f"'{a.plan}' shablonda yo'q: --roles, --channels, --ai va --phone ni bering")
    limits = P.limits_of(plan) if plan else {}
    for k, v in (("roles", a.roles), ("channels", a.channels), ("ai_requests", a.ai)):
        if v is not None:
            limits[k] = v
    if a.phone is not None:
        limits["phone"] = a.phone == "yes"
    start = _dt.date.fromisoformat(a.start) if a.start else _dt.date.today()
    expires = a.expires or _add_months(start, a.months).isoformat()
    key = L.issue(secret, company=a.company, plan=a.plan, limits=limits, expires=expires, issued=start.isoformat())
    info = L.verify(key, keys=[L.parse_public_key(L.public_of(secret))])
    print(key)
    print(json.dumps(info, ensure_ascii=False), file=sys.stderr)
    return 0


def cmd_verify(a) -> int:
    keys = [L.parse_public_key(a.pub)] if a.pub else None
    print(json.dumps(L.verify(a.license, keys=keys), ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hr-license", description="HR-Agent litsenziya kalitlari (sotuvchi uchun)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("keygen", help="imzo kalitlari juftini yaratish")
    k.add_argument("--out", required=True, help="yopiq kalit yoziladigan fayl")
    k.add_argument("--force", action="store_true")
    k.set_defaults(fn=cmd_keygen)

    i = sub.add_parser("issue", help="mijoz uchun litsenziya chiqarish")
    i.add_argument("--key", required=True, help="yopiq kalit fayli")
    i.add_argument("--company", required=True)
    i.add_argument("--plan", required=True, help="tarif id: start, biznes, korporativ yoki o'zingizniki")
    i.add_argument("--months", type=int, default=12)
    i.add_argument("--start", help="boshlanish sanasi YYYY-MM-DD (standart: bugun)")
    i.add_argument("--expires", help="tugash sanasi YYYY-MM-DD (--months o'rniga)")
    i.add_argument("--roles", type=int)
    i.add_argument("--channels", type=int)
    i.add_argument("--ai", type=int, help="oyiga AI so'rovlari (-1 cheksiz)")
    i.add_argument("--phone", choices=("yes", "no"))
    i.set_defaults(fn=cmd_issue)

    v = sub.add_parser("verify", help="kalitni tekshirish")
    v.add_argument("license")
    v.add_argument("--pub", help="ochiq kalit (bo'lmasa vendor_keys.txt)")
    v.set_defaults(fn=cmd_verify)

    a = ap.parse_args(argv)
    if getattr(a, "months", 1) is not None and getattr(a, "months", 1) < 1:
        ap.error("--months 1 dan kichik bo'lmasin")
    try:
        return a.fn(a)
    except (L.LicenseError, P.PlanError, ValueError, OSError) as e:
        print(f"Xato: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
