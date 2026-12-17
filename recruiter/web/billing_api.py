"""2.14.0: «Tarif va litsenziya» API'si.

Mijoz uchun: litsenziya holati, cheklovlar va foydalanish, kalitni kiritish/olib tashlash.
Sotuvchi uchun («Sotuvchi rejimi»): imzo kaliti, tariflar shabloni, Payme/Click sozlamalari, to'lov havolasi,
buyurtmalar va litsenziya chiqarish. Hammasi faqat admin uchun.

Xatolar `bl_<kod>` ko'rinishida qaytadi, panel ularni tarjima qiladi. Yopiq imzo kaliti hech qachon javobda qaytmaydi.
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..billing import license as lic
from ..billing import limits, pay, plans

log = logging.getLogger("recruiter.web.billing")


def _err(e: Exception) -> HTTPException:
    code = getattr(e, "code", "error")
    detail = getattr(e, "detail", "") or (str(getattr(e, "limit", "")) if getattr(e, "limit", None) is not None else "")
    return HTTPException(400, f"bl_{code}: {detail}" if detail else f"bl_{code}")


# ---------------------------------------------------------------- boshqa API'lar chaqiradi
def check_role_enable(book, slug: str) -> None:
    enabled = set(book.enabled_slugs())
    if slug in enabled:
        return
    try:
        limits.check_roles(len(enabled) + 1)
    except limits.LimitError as e:
        raise _err(e) from e


def check_channel_enable(enabled_after: int) -> None:
    try:
        limits.check_channels(enabled_after)
    except limits.LimitError as e:
        raise _err(e) from e


def check_phone_allowed() -> None:
    try:
        limits.check_phone()
    except limits.LimitError as e:
        raise _err(e) from e


def add_months(d: _dt.date, months: int) -> _dt.date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (_dt.date(y + (m == 12), m % 12 + 1, 1) - _dt.timedelta(days=1)).day
    return _dt.date(y, m, min(d.day, last))


class LicenseIn(BaseModel):
    key: str = Field(max_length=lic.MAX_KEY_LEN)


class KeypairIn(BaseModel):
    replace: bool = False


class PlansIn(BaseModel):
    plans: list[dict] = Field(max_length=plans.MAX_PLANS)


class PaymentIn(BaseModel):
    payme_merchant: str = Field("", max_length=64)
    payme_account_field: str = Field("order_id", max_length=32)
    click_service_id: str = Field("", max_length=12)
    click_merchant_id: str = Field("", max_length=12)
    return_url: str = Field("", max_length=300)


class OrderIn(BaseModel):
    company: str = Field(max_length=120)
    plan: str = Field(max_length=32)
    period: str = Field("month", max_length=8)
    lang: str = Field("uz", max_length=8)


class OrderStatusIn(BaseModel):
    status: str = Field(max_length=16)


class IssueIn(BaseModel):
    company: str = Field("", max_length=120)
    plan: str = Field("", max_length=32)
    months: int = Field(1, ge=1, le=60)
    order_id: str = Field("", max_length=64)


def register(app: FastAPI, *, agent_of: Callable, admin_only: Callable, current_user: Callable) -> None:
    from ..settings import get_store
    store = get_store()

    def signing_secret() -> str:
        from ..store import GLOBAL
        return store.get(GLOBAL, lic.SIGNING_KEY) or ""

    def seller_view() -> dict:
        sk = signing_secret()
        pub = lic.public_of(sk) if sk else ""
        in_build = bool(pub) and any(lic.parse_public_key(pub) == k for k in lic.vendor_keys())
        return {"enabled": bool(sk), "public_key": pub, "in_build": in_build,
                "payment": pay.load_settings(store), "orders": list(reversed(pay.list_orders(store)))[:50]}

    def state(agent) -> dict:
        limits.invalidate()
        st = limits.current()
        return {"status": st.to_dict(), "usage": limits.usage(agent), "plans": plans.load(store),
                "trial_days": lic.TRIAL_DAYS, "grace_days": lic.GRACE_DAYS,
                "vendor_keys": len(lic.vendor_keys()), "seller": seller_view()}

    @app.get("/api/billing")
    def billing_get(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        return state(agent)

    # ------------------------------------------------------------ mijoz: litsenziya
    @app.post("/api/billing/license")
    def license_apply(body: LicenseIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            info = lic.apply(store, body.key)
        except lic.LicenseError as e:
            raise _err(e) from e
        agent.rec.db.log(None, "license", f"{info['id']} {info['plan']} → {info['expires']}")
        return state(agent)

    @app.delete("/api/billing/license")
    def license_remove(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        lic.remove(store)
        agent.rec.db.log(None, "license", "removed")
        return state(agent)

    # ------------------------------------------------------------ sotuvchi rejimi
    @app.post("/api/billing/seller/keypair")
    def seller_keypair(body: KeypairIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        from ..store import GLOBAL
        if signing_secret() and not body.replace:
            raise HTTPException(400, "bl_key_exists")
        sk, _pk = lic.generate_keypair()
        store.set(GLOBAL, lic.SIGNING_KEY, sk)
        agent.rec.db.log(None, "license", "seller key created")
        return state(agent)

    @app.delete("/api/billing/seller/keypair")
    def seller_keypair_off(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        from ..store import GLOBAL
        store.set(GLOBAL, lic.SIGNING_KEY, None)
        return state(agent)

    @app.put("/api/billing/plans")
    def plans_save(body: PlansIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            plans.save(store, body.plans)
        except plans.PlanError as e:
            raise _err(e) from e
        return state(agent)

    @app.post("/api/billing/plans/reset")
    def plans_reset(user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        plans.reset(store)
        return state(agent)

    @app.put("/api/billing/payment")
    def payment_save(body: PaymentIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            pay.save_settings(store, body.model_dump())
        except pay.PayError as e:
            raise _err(e) from e
        return state(agent)

    @app.post("/api/billing/orders")
    def order_create(body: OrderIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        plan = plans.find(plans.load(store), body.plan)
        if plan is None:
            raise HTTPException(400, "bl_no_plan")
        try:
            order = pay.create_order(store, company=body.company, plan=plan, period=body.period, lang=body.lang)
        except pay.PayError as e:
            raise _err(e) from e
        return {"order": order, **state(agent)}

    @app.post("/api/billing/orders/{oid}/status")
    def order_status(oid: str, body: OrderStatusIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        try:
            pay.set_order_status(store, oid[:64], body.status)
        except pay.PayError as e:
            raise _err(e) from e
        return state(agent)

    @app.post("/api/billing/issue")
    def license_issue(body: IssueIn, user: dict = Depends(admin_only), agent=Depends(agent_of)) -> dict:
        sk = signing_secret()
        if not sk:
            raise HTTPException(400, "bl_no_signing_key")
        company, plan_id, months = body.company, body.plan, body.months
        order = None
        if body.order_id:
            try:
                order = pay.get_order(store, body.order_id)
            except pay.PayError as e:
                raise _err(e) from e
            company = company or order["company"]
            plan_id = plan_id or order["plan"]
            if not body.plan:
                months = 12 if order.get("period") == "year" else 1
        plan = plans.find(plans.load(store), plan_id)
        if plan is None:
            raise HTTPException(400, "bl_no_plan")
        today = _dt.datetime.now(_dt.timezone.utc).date()
        try:
            key = lic.issue(sk, company=company, plan=plan["id"], limits=plans.limits_of(plan),
                            expires=add_months(today, months).isoformat())
            info = lic.verify(key, [lic.parse_public_key(lic.public_of(sk))])
        except lic.LicenseError as e:
            raise _err(e) from e
        if order is not None:
            pay.set_order_status(store, order["id"], "paid", license_id=info["id"])
        agent.rec.db.log(None, "license", f"issued {info['id']} {info['plan']} {info['company']} → {info['expires']}")
        return {"key": key, "license": info, **state(agent)}
