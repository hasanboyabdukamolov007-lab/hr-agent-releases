"""3.9.0: «Tabriklar» sahifasi — kontaktlar, bayramlar, sozlamalar va tabriklar navbati."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

from fastapi import Body, Depends, FastAPI, HTTPException

from .. import greet_orders as go
from .. import greetings as gr

_STATUS_FIELDS = ("id", "contact_id", "contact_name", "contact_telegram", "day", "occasions", "text", "source",
                  "status", "error", "sent_at", "chat_id")


def _err(e: Exception) -> HTTPException:
    code = str(e) if str(e).startswith("gr_") else "gr_bad_input"
    return HTTPException(400, code)


def state(rec, lang: str = "uz") -> dict:
    g: gr.Greeter = rec.greeter
    settings = g.settings()
    now = g.today()
    today = now.date()
    since = (today - timedelta(days=30)).isoformat()
    sends = rec.greet.sends(since=since)
    for s in sends:
        s["titles"] = [gr.occasion_title(k, settings, lang) for k in s["occasions"]]
    years = [today.year, today.year + 1]
    hol = [h | {"year": int(h["date"][:4]) if h["date"] else y} for y in years
           for h in gr.holidays(settings, y, lang) if h["kind"] == "lunar" or y == today.year]
    return {
        "enabled": g.enabled(),
        "telegram": rec.role_senders.get("telegram") is not None and rec.greet_resolver is not None,
        "paused": bool(rec.paused),
        "ai": g._ai_ok(settings),
        "today": today.isoformat(),
        "settings": settings,
        "holidays": hol,
        "contacts": rec.greet.contacts(),
        "sends": [{k: s.get(k) for k in _STATUS_FIELDS} | {"titles": s["titles"]} for s in sends],
        "upcoming": gr.upcoming(rec, 60, now, lang),
        "limits": {"contacts": gr.MAX_CONTACTS},
        "orders": orders_state(rec),
    }


_ORDER_FIELDS = ("id", "customer", "recipient", "phone", "occasion", "sender", "details", "greet_lang", "text",
                 "source", "status", "error", "due_at", "created_at")


def orders_state(rec) -> dict:
    o: go.GreetOrders | None = getattr(rec, "greet_orders", None)
    if o is None:
        return {"enabled": False, "items": [], "settings": go.default_settings(), "phone": False}
    off = rec.cfg.company.utc_offset_hours
    items = []
    for r in o.book.list(limit=200):
        d = {k: r.get(k) for k in _ORDER_FIELDS}
        d["when"] = go.local_when(r.get("due_at"), off)
        d["occasion_title"] = go.occasion_name(r.get("occasion") or "")
        items.append(d)
    phone = False
    try:
        from ..phone import service
        svc = service(rec)
        phone = bool(svc.book.api_key() and (svc.book.state().get("number") or {}).get("phone_number_id")
                     and svc.book.settings().get("outbound"))
    except Exception:  # noqa: BLE001
        phone = False
    from ..router import load_routing
    channels = load_routing(rec.db)["channels"]
    return {"enabled": o.enabled(), "items": items, "settings": o.settings(), "phone": phone,
            "bot": rec.role_senders.get("tgbot") is not None, "bound": channels.get("tgbot") == go.ORDER_SLUG,
            "channels": channels, "slug": go.ORDER_SLUG}


def register(app: FastAPI, *, agent_of: Callable, current_user: Callable) -> None:

    def lang_of(user: dict) -> str:
        lang = (user.get("lang") or "uz")
        return lang if lang in gr.LANGS else "uz"

    @app.get("/api/greet")
    def greet_state(user: dict = Depends(current_user), agent=Depends(agent_of)) -> dict:
        return state(agent.rec, lang_of(user))

    @app.post("/api/greet/settings")
    def greet_settings(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "settings": gr.save_settings(agent.rec.db, body or {})}
        except (ValueError, TypeError) as e:
            raise _err(e) from e

    @app.post("/api/greet/contacts")
    def greet_contact_add(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "contact": agent.rec.greet.add_contact(body or {})}
        except (ValueError, TypeError) as e:
            raise _err(e) from e

    @app.put("/api/greet/contacts/{cid}")
    def greet_contact_update(cid: int, body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        try:
            c = agent.rec.greet.update_contact(cid, body or {})
        except (ValueError, TypeError) as e:
            raise _err(e) from e
        if c is None:
            raise HTTPException(404, "not_found")
        return {"ok": True, "contact": c}

    @app.delete("/api/greet/contacts/{cid}")
    def greet_contact_delete(cid: int, agent=Depends(agent_of)) -> dict:
        if not agent.rec.greet.delete_contact(cid):
            raise HTTPException(404, "not_found")
        return {"ok": True}

    @app.post("/api/greet/import")
    def greet_import(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        rows = gr.parse_import(str((body or {}).get("text") or ""))
        added, errors = 0, []
        for i, row in enumerate(rows, 1):
            try:
                agent.rec.greet.add_contact(row)
                added += 1
            except (ValueError, TypeError) as e:
                errors.append({"line": i, "name": row.get("name", ""), "code": str(e)})
                if str(e) == "gr_too_many":
                    break
        return {"ok": True, "added": added, "errors": errors[:50]}

    @app.post("/api/greet/custom")
    def greet_custom_add(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        b = body or {}
        try:
            return {"ok": True, "item": gr.add_custom(agent.rec.db, b.get("name", ""), b.get("date", ""),
                                                      b.get("audience", "all"))}
        except (ValueError, TypeError) as e:
            raise _err(e) from e

    @app.delete("/api/greet/custom/{key}")
    def greet_custom_delete(key: str, agent=Depends(agent_of)) -> dict:
        if not gr.remove_custom(agent.rec.db, key):
            raise HTTPException(404, "not_found")
        return {"ok": True}

    @app.post("/api/greet/prepare")
    async def greet_prepare(agent=Depends(agent_of)) -> dict:
        g: gr.Greeter = agent.rec.greeter
        if not g.enabled():
            raise HTTPException(409, "gr_role_off")
        if agent.rec.paused:
            raise HTTPException(409, "gr_paused")
        return {"ok": True, "made": await g.prepare()}

    def _row(agent, sid: int) -> dict:
        row = agent.rec.greet.send_row(sid)
        if row is None:
            raise HTTPException(404, "not_found")
        return row

    @app.put("/api/greet/sends/{sid}")
    def greet_send_edit(sid: int, body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        row = _row(agent, sid)
        if row["status"] == "sent":
            raise HTTPException(409, "gr_already_sent")
        text = str((body or {}).get("text") or "").strip()[:1500]
        if not text:
            raise HTTPException(400, "gr_empty_text")
        return {"ok": True, "send": agent.rec.greet.update_send(sid, text=text, source="manual")}

    @app.post("/api/greet/sends/{sid}/regen")
    async def greet_send_regen(sid: int, agent=Depends(agent_of)) -> dict:
        row = _row(agent, sid)
        if row["status"] == "sent":
            raise HTTPException(409, "gr_already_sent")
        contact = agent.rec.greet.contact(row["contact_id"])
        if contact is None:
            raise HTTPException(404, "not_found")
        text, source = await agent.rec.greeter.compose(contact, row["occasions"], date.fromisoformat(row["day"]))
        return {"ok": True, "send": agent.rec.greet.update_send(sid, text=text, source=source)}

    def _set(agent, sid: int, status: str) -> dict:
        row = _row(agent, sid)
        if row["status"] == "sent":
            raise HTTPException(409, "gr_already_sent")
        return agent.rec.greet.update_send(sid, status=status, error="")

    @app.post("/api/greet/sends/{sid}/approve")
    def greet_send_approve(sid: int, agent=Depends(agent_of)) -> dict:
        return {"ok": True, "send": _set(agent, sid, "approved")}

    @app.post("/api/greet/sends/{sid}/skip")
    def greet_send_skip(sid: int, agent=Depends(agent_of)) -> dict:
        return {"ok": True, "send": _set(agent, sid, "skipped")}

    @app.post("/api/greet/approve_all")
    def greet_approve_all(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        day = str((body or {}).get("day") or "")
        n = 0
        for row in agent.rec.greet.sends(status="draft", day=day or None):
            agent.rec.greet.update_send(row["id"], status="approved", error="")
            n += 1
        return {"ok": True, "approved": n}

    @app.post("/api/greet/sends/{sid}/send")
    async def greet_send_now(sid: int, agent=Depends(agent_of)) -> dict:
        """Bugungi tabrikni hozir yuborish (soatni kutmasdan). Kelgusi kunnikini oldindan yuborib bo'lmaydi."""
        row = _row(agent, sid)
        if row["status"] == "sent":
            raise HTTPException(409, "gr_already_sent")
        if row["day"] != agent.rec.greeter.today().date().isoformat():
            raise HTTPException(409, "gr_not_today")
        if row["status"] != "approved":
            row = agent.rec.greet.update_send(sid, status="approved", error="")
        try:
            res: Any = await agent.rec.greeter.send_one(row)
        except gr.GreetError as e:
            raise HTTPException(409, str(e)) from e
        if res["status"] != "sent":
            raise HTTPException(502, "gr_send_failed")
        return {"ok": True, "send": res}

    # ---------------------------------------------------------------- buyurtmalar (telefon tabrigi)
    def _orders(agent) -> go.GreetOrders:
        o = getattr(agent.rec, "greet_orders", None)
        if o is None:
            raise HTTPException(404, "not_found")
        return o

    @app.post("/api/greet/orders/settings")
    def greet_orders_settings(body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "settings": go.save_settings(agent.rec.db, body or {})}
        except (ValueError, TypeError) as e:
            raise _err(e) from e

    @app.post("/api/greet/orders/{oid}/approve")
    async def greet_order_approve(oid: int, agent=Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "order": await _orders(agent).approve(oid)}
        except KeyError as e:
            raise HTTPException(404, "not_found") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/greet/orders/{oid}/reject")
    async def greet_order_reject(oid: int, agent=Depends(agent_of)) -> dict:
        try:
            return {"ok": True, "order": await _orders(agent).reject(oid)}
        except KeyError as e:
            raise HTTPException(404, "not_found") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.put("/api/greet/orders/{oid}")
    def greet_order_edit(oid: int, body: dict = Body(...), agent=Depends(agent_of)) -> dict:
        body = body or {}
        try:
            return {"ok": True, "order": _orders(agent).edit(oid, text=body.get("text"), due_local=body.get("due"))}
        except KeyError as e:
            raise HTTPException(404, "not_found") from e
        except (ValueError, TypeError) as e:
            raise _err(e) from e

    @app.post("/api/greet/orders/{oid}/call")
    async def greet_order_call(oid: int, agent=Depends(agent_of)) -> dict:
        o = _orders(agent)
        order = o.book.get(oid)
        if order is None:
            raise HTTPException(404, "not_found")
        if order["status"] != "approved":
            raise HTTPException(409, "gr_bad_status")
        if agent.rec.paused:
            raise HTTPException(409, "gr_paused")
        res = await o.call(order)
        return {"ok": res.get("status") == "calling", "order": res}
