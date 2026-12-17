"""3.0.0: «Kontaktlar» — barcha kanallardagi suhbatdoshlar bir joyda.

Manbalar: nomzodlar (simulyatordan tashqari), rollar suhbatlari va telefon qo'ng'iroqlari (faqat admin ko'radi —
qo'ng'iroqlar jurnali admin sahifasi). Yangi jadval yo'q: kontakt har safar mavjud ma'lumotdan yig'iladi, shuning
uchun eski bazada ham darhol ishlaydi va hech narsa ikki joyda saqlanmaydi.

Bir odamni birlashtirish qoidasi:
- telefon raqami bir xil (oxirgi 9 raqam bo'yicha: "+998 90 123-45-67" va "901234567" bir odam);
- yoki kanal va kanal ichidagi ID bir xil (bitta Telegram akkaunti HR bilan ham, sotuv roli bilan ham yozishgan);
- qo'ng'iroq nomzodga bog'langan bo'lsa — o'sha nomzodga qo'shiladi.

Kontakt kaliti — uning eng kichik manba havolasi (`c12`, `r5`, `p3`), tafsilot shu kalit bo'yicha olinadi.
"""
from __future__ import annotations

import re
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException

MAX_ROWS = 5000
TIMELINE = 150
_REF = re.compile(r"^[crp]\d{1,12}$")


def norm_phone(phone: str | None) -> str:
    d = re.sub(r"\D", "", phone or "")
    return d[-9:] if len(d) >= 9 else ""


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _has_table(db, name: str) -> bool:
    return bool(db._q("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def _ref_key(ref: str) -> tuple[int, int]:
    return ("crp".index(ref[0]), int(ref[1:]))


def collect(rec, *, with_calls: bool) -> list[dict]:
    """Barcha kontaktlar (oxirgi faollik bo'yicha, yangisi birinchi)."""
    db = rec.db
    items: dict[str, dict] = {}
    for c in db.list_candidates(limit=MAX_ROWS, order="updated"):
        if c["channel"] == "simulator":
            continue
        items[f"c{c['id']}"] = {"type": "candidate", "id": c["id"], "channel": c["channel"],
                                "external_id": str(c.get("external_id") or ""), "name": c.get("full_name") or "",
                                "username": c.get("username") or "", "phone": c.get("phone") or "",
                                "stage": c.get("stage") or "", "vacancy": c.get("vacancy") or "",
                                "at": c.get("last_candidate_at") or c.get("updated_at") or c.get("created_at") or ""}
    for r in rec.role_chats.list(limit=MAX_ROWS):
        items[f"r{r['id']}"] = {"type": "role_chat", "id": r["id"], "channel": r["channel"],
                                "external_id": str(r.get("external_id") or ""), "name": r.get("name") or "",
                                "username": r.get("username") or "", "phone": r.get("phone") or "",
                                "role": r.get("role") or "", "status": r.get("status") or "",
                                "at": r.get("last_in_at") or r.get("updated_at") or ""}
    if with_calls and _has_table(db, "phone_calls"):
        rows = db._q("SELECT id, direction, number, candidate_id, status, result, duration, title, created_at, "
                     "started_at FROM phone_calls WHERE direction!='web' ORDER BY id DESC LIMIT ?", (MAX_ROWS,))
        for p in rows:
            p = dict(p)
            items[f"p{p['id']}"] = {"type": "call", "id": p["id"], "channel": "phone", "external_id": "",
                                    "name": "", "username": "", "phone": p.get("number") or "",
                                    "direction": p.get("direction") or "", "result": p.get("result") or "",
                                    "title": p.get("title") or "", "candidate_id": p.get("candidate_id"),
                                    "at": p.get("started_at") or p.get("created_at") or ""}
    u = _Union()
    for ref, it in items.items():
        it["ref"] = ref
        u.find(ref)
        ph = norm_phone(it["phone"])
        if ph:
            u.join(ref, "tel:" + ph)
        if it["external_id"]:
            u.join(ref, f"x:{it['channel']}:{it['external_id']}")
        cid = it.get("candidate_id")
        if cid and f"c{cid}" in items:
            u.join(ref, f"c{cid}")
    groups: dict[str, list[str]] = {}
    for ref in items:
        groups.setdefault(u.find(ref), []).append(ref)
    out = []
    for refs in groups.values():
        refs.sort(key=_ref_key)
        its = sorted((items[r] for r in refs), key=lambda x: x["at"] or "", reverse=True)
        name = next((i["name"] for i in its if i["name"].strip()), "")
        username = next((i["username"] for i in its if i["username"]), "")
        phones = sorted({i["phone"].strip() for i in its if i["phone"].strip()},
                        key=lambda p: (-len(re.sub(r"\D", "", p)), p))
        out.append({"key": refs[0], "name": name, "username": username, "phones": phones,
                    "channels": sorted({i["channel"] for i in its}), "last_at": its[0]["at"],
                    "items": [{k: v for k, v in i.items() if k != "external_id"} for i in its]})
    out.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return out


def _match(c: dict, q: str) -> bool:
    if not q:
        return True
    hay = " ".join([c["name"], c["username"], *c["phones"]]).lower()
    digits = re.sub(r"\D", "", q)
    return q in hay or (len(digits) >= 4 and digits in re.sub(r"\D", "", " ".join(c["phones"])))


def timeline(rec, contact: dict) -> list[dict]:
    """Kontaktning barcha manbalaridagi xabarlar va qo'ng'iroqlar, vaqt bo'yicha (oxirgi TIMELINE tasi)."""
    ev: list[dict] = []
    for it in contact["items"]:
        if it["type"] == "candidate":
            for m in rec.db.get_messages(it["id"], limit=TIMELINE):
                if m["role"] == "note":
                    continue
                ev.append({"at": m["created_at"], "dir": "in" if m["role"] == "candidate" else "out",
                           "text": m["text"], "kind": m.get("kind") or "text", "channel": it["channel"],
                           "ref": it["ref"], "source": "hr"})
        elif it["type"] == "role_chat":
            for m in rec.role_chats.messages(it["id"], limit=TIMELINE):
                ev.append({"at": m["at"], "dir": "in" if m["direction"] == "in" else "out", "text": m["text"],
                           "kind": m.get("kind") or "text", "channel": it["channel"], "ref": it["ref"],
                           "source": it.get("role") or ""})
        elif it["type"] == "call":
            ev.append({"at": it["at"], "dir": "in" if it.get("direction") == "inbound" else "out",
                       "text": it.get("title") or "", "kind": "call", "channel": "phone", "ref": it["ref"],
                       "source": it.get("result") or ""})
    ev.sort(key=lambda e: e["at"] or "")
    return ev[-TIMELINE:]


def register(app: FastAPI, *, agent_of: Callable, current_user: Callable) -> None:

    @app.get("/api/contacts")
    def contacts(q: str = "", channel: str = "", limit: int = 300, user: dict = Depends(current_user),
                 agent=Depends(agent_of)) -> dict:
        allc = collect(agent.rec, with_calls=user.get("role") == "admin")
        chans = sorted({ch for c in allc for ch in c["channels"]})
        ql = q.strip().lower().lstrip("@")
        rows = [c for c in allc if _match(c, ql) and (not channel or channel in c["channels"])]
        lim = max(1, min(int(limit or 300), 1000))
        return {"total": len(rows), "all": len(allc), "channels": chans,
                "contacts": [{k: v for k, v in c.items() if k != "items"} | {"sources": len(c["items"])}
                             for c in rows[:lim]]}

    @app.get("/api/contacts/{key}")
    def contact(key: str, user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        if not _REF.match(key or ""):
            raise HTTPException(404, "not_found")
        if key.startswith("p") and user.get("role") != "admin":
            raise HTTPException(404, "not_found")
        allc = collect(agent.rec, with_calls=user.get("role") == "admin")
        found = next((c for c in allc if any(i["ref"] == key for i in c["items"])), None)
        if found is None:
            raise HTTPException(404, "not_found")
        return {"contact": found, "timeline": timeline(agent.rec, found)}
