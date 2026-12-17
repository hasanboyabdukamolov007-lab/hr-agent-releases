"""2.14.0 (3.0 yo'lidagi 7a-faza): tariflar shabloni, imzoli litsenziya, Payme/Click havolalari va tarif cheklovlari.

Tekshiriladi: tariflar tekshiruvi, litsenziya chiqarish/tekshirish va barcha holatlar (open, trial, active, grace,
expired, invalid, none), Payme/Click havolalari (rasmiy hujjatdagi format), rol/kanal/telefon cheklovlari API orqali,
oylik AI so'rovlari kvotasi (LLM._guard), sotuvchi rejimi oqimi, huquqlar, CLI, panel tarjimalari va qo'llanma.
Tarmoqqa chiqmaydi, pul yoki kredit sarflanmaydi.

Ishga tushirish:  python -m pytest tests/test_v2140.py -q
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from test_v260 import rec, run  # noqa: F401  (rec — fixture)

from recruiter.billing import cli, limits, pay, plans
from recruiter.billing import license as lic
from recruiter.help import center, content
from recruiter.llm import LLMQuotaError

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "recruiter" / "web" / "static"
D = dt.date


class MemStore:
    """AppStore o'rniga: faqat get/set (None — o'chiradi)."""

    def __init__(self):
        self.data = {}

    def get(self, scope, key, default=None):
        return self.data.get((scope, key), default)

    def set(self, scope, key, value):
        if value is None:
            self.data.pop((scope, key), None)
        else:
            self.data[(scope, key)] = value


@pytest.fixture()
def vendor():
    sk, pk = lic.generate_keypair()
    return sk, [lic.parse_public_key(pk)]


def _key(sk, *, expires="2027-01-31", issued="2026-01-31", plan="biznes", limits_=None, company="Nur Print"):
    return lic.issue(sk, company=company, plan=plan, expires=expires, issued=issued,
                     limits=limits_ or {"roles": 2, "channels": 1, "ai_requests": 50, "phone": False})


# ------------------------------------------------------------------ tariflar shabloni
def test_default_plans_and_validation():
    st = MemStore()
    ps = plans.load(st)
    assert [p["id"] for p in ps] == ["start", "biznes", "korporativ"]
    assert ps[2]["roles"] == plans.UNLIMITED and ps[0]["phone"] is False and ps[1]["phone"] is True
    assert plans.title(ps[1], "uz_cyrl") == "Biznes" and plans.title(ps[1], "ru") == "Бизнес"
    assert plans.limits_of(ps[0]) == {"roles": 1, "channels": 2, "ai_requests": 1000, "phone": False}

    saved = plans.save(st, [{"id": " Pro ", "name": "Pro", "roles": "3", "channels": 2, "ai_requests": -1,
                             "phone": 1, "price_month": 490000, "price_year": 4900000}])
    assert saved[0]["id"] == "pro" and saved[0]["name"] == {"uz": "Pro", "ru": "Pro", "en": "Pro"}
    assert saved[0]["roles"] == 3 and saved[0]["phone"] is True and plans.load(st) == saved
    named = plans.normalize_plan({"id": "x", "name": {"ru": "Икс"}})
    assert named["name"] == {"uz": "Икс", "ru": "Икс", "en": "Икс"}

    bad = [([], "empty"), ([{"id": "a", "name": "A"}] * 2, "duplicate_id"),
           ([{"id": "a", "name": "A"}] * 13, "too_many"), ([{"id": "Yo'q!", "name": "A"}], "id"),
           ([{"id": "a", "name": ""}], "name"), ([{"id": "a", "name": "A", "roles": -2}], "roles"),
           ([{"id": "a", "name": "A", "ai_requests": "ko'p"}], "ai_requests"),
           ([{"id": "a", "name": "A", "price_month": -1}], "price_month"),
           ([{"id": "a", "name": "A", "price_year": plans.MAX_PRICE + 1}], "price_year")]
    for items, detail in bad:
        with pytest.raises(plans.PlanError) as e:
            plans.save(st, items)
        assert (e.value.code, e.value.detail) == ("bad_plan", detail), items
    assert plans.load(st) == saved                         # xato saqlangan tarifni buzmaydi
    st.set("_global", plans.PLANS_KEY, [{"id": "!!"}])      # buzilgan yozuv → standart shablon
    assert [p["id"] for p in plans.load(st)] == ["start", "biznes", "korporativ"]
    assert [p["id"] for p in plans.reset(st)] == ["start", "biznes", "korporativ"]


# ------------------------------------------------------------------ litsenziya
def test_issue_and_verify(vendor):
    sk, keys = vendor
    key = _key(sk)
    assert key.startswith("HRA1.") and key.count(".") == 2
    info = lic.verify(key, keys)
    assert info["company"] == "Nur Print" and info["plan"] == "biznes" and info["expires"] == "2027-01-31"
    assert info["limits"] == {"roles": 2, "channels": 1, "ai_requests": 50, "phone": False} and len(info["id"]) == 12
    assert lic.verify(" " + key[:40] + "\n" + key[40:] + " ", keys)["id"] == info["id"]   # nusxadagi bo'shliqlar

    other_sk, other_pk = lic.generate_keypair()
    assert lic.verify(key, keys + [lic.parse_public_key(other_pk)])["id"] == info["id"]   # bir nechta ishonchli kalit
    head, body, sig = key.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["limits"]["roles"] = -1                                                  # cheklovni o'zgartirish urinishi
    forged = ".".join([head, base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("="), sig])
    cases = [(key, [lic.parse_public_key(other_pk)], "signature"), (forged, keys, "signature"),
             ("HRA2." + body + "." + sig, keys, "format"), ("HRA1.abc", keys, "format"), ("", keys, "format"),
             ("HRA1.!!.!!", keys, "format"), ("x" * (lic.MAX_KEY_LEN + 1), keys, "format")]
    for k, ks, detail in cases:
        with pytest.raises(lic.LicenseError) as e:
            lic.verify(k, ks)
        assert (e.value.code, e.value.detail) == ("bad_license", detail)
    with pytest.raises(lic.LicenseError) as e:
        lic.verify(key, [])
    assert e.value.code == "no_vendor_key"

    for kw, detail in (({"company": " "}, "company"), ({"plan": ""}, "plan"),
                       ({"expires": "2025-01-01"}, "expires"), ({"expires": "ertaga"}, "expires")):
        with pytest.raises(lic.LicenseError) as e:
            _key(sk, **kw)
        assert e.value.detail == detail
    with pytest.raises(lic.LicenseError) as e:
        lic.issue("yaroqsiz", company="A", plan="p", limits={}, expires="2030-01-01")
    assert e.value.code == "bad_signing_key"
    with pytest.raises(lic.LicenseError):
        lic.parse_public_key("abc")
    assert lic.public_of(sk) and lic.parse_public_key(lic.public_of(sk)) == keys[0]


def test_vendor_keys_file(tmp_path):
    _, pk = lic.generate_keypair()
    f = tmp_path / "keys.txt"
    f.write_text(f"# izoh\n\n{pk}\n  # yana izoh\n", encoding="utf-8")
    assert lic.vendor_keys(f) == [lic.parse_public_key(pk)]
    assert lic.vendor_keys(tmp_path / "yoq.txt") == []
    shipped = lic.vendor_keys()           # repodagi fayl: faqat izohlar → «ochiq» rejim, eski mijozlarga cheklov yo'q
    assert shipped == []
    assert all(ln.startswith("#") or not ln.strip()
               for ln in (ROOT / "recruiter/billing/vendor_keys.txt").read_text(encoding="utf-8").splitlines())


def test_status_states(vendor):
    sk, keys = vendor
    st = MemStore()
    s = lic.status(st, keys=[])
    assert s.state == "open" and not s.enforced and s.limits == lic.OPEN_LIMITS

    s = lic.status(st, keys=keys, today=D(2026, 2, 1))          # birinchi ishga tushish shu kun yoziladi
    assert s.state == "trial" and s.days_left == 14 and s.limits == lic.TRIAL_LIMITS and s.expires == "2026-02-15"
    assert lic.status(st, keys=keys, today=D(2026, 2, 14)).days_left == 1
    s = lic.status(st, keys=keys, today=D(2026, 2, 15))
    assert s.state == "none" and s.limits == lic.UNLICENSED_LIMITS and s.enforced

    info = lic.apply(st, _key(sk), keys=keys)
    s = lic.status(st, keys=keys, today=D(2027, 1, 30))
    assert (s.state, s.days_left, s.plan, s.company, s.lic_id) == ("active", 1, "biznes", "Nur Print", info["id"])
    assert s.limits["roles"] == 2
    assert lic.status(st, keys=keys, today=D(2027, 1, 31)).state == "active"
    s = lic.status(st, keys=keys, today=D(2027, 2, 1))
    assert s.state == "grace" and s.days_left == 6 and s.limits["roles"] == 2
    assert lic.status(st, keys=keys, today=D(2027, 2, 7)).state == "grace"
    s = lic.status(st, keys=keys, today=D(2027, 2, 8))
    assert s.state == "expired" and s.limits == lic.UNLICENSED_LIMITS
    d = s.to_dict()
    assert d["enforced"] is True and d["id"] == info["id"] and d["state"] == "expired"

    other_sk, _ = lic.generate_keypair()
    st.set("_global", lic.LICENSE_KEY, _key(other_sk))            # boshqa sotuvchining kaliti
    s = lic.status(st, keys=keys, today=D(2026, 6, 1))
    assert s.state == "invalid" and s.error == "bad_license:signature" and s.limits == lic.UNLICENSED_LIMITS
    with pytest.raises(lic.LicenseError):
        lic.apply(st, "HRA1.x.y", keys=keys)
    lic.remove(st)
    assert lic.status(st, keys=keys, today=D(2026, 6, 1)).state == "none"


# ------------------------------------------------------------------ Payme / Click
def test_payme_link_matches_docs():
    url = pay.payme_link("587f72c72cac0d162c722ae2", "197", 500, lang="ru")
    assert url.startswith("https://checkout.paycom.uz/")
    decoded = base64.b64decode(url.rsplit("/", 1)[1]).decode()
    assert decoded == "m=587f72c72cac0d162c722ae2;ac.order_id=197;a=50000;l=ru"   # so'm → tiyin
    url = pay.payme_link("m1", "HRA-1", "12000", field="invoice", lang="de", return_url="https://nurprint.uz/ok")
    assert base64.b64decode(url.rsplit("/", 1)[1]).decode() == \
        "m=m1;ac.invoice=HRA-1;a=1200000;l=uz;c=https://nurprint.uz/ok"
    for kw, code in (({"merchant": "bad id"}, "bad_payme_merchant"), ({"field": "1x"}, "bad_payme_field"),
                     ({"order_id": "a;b"}, "bad_order_id"), ({"amount_som": 0}, "bad_amount"),
                     ({"amount_som": "ko'p"}, "bad_amount"), ({"return_url": "http://x.uz"}, "bad_return_url"),
                     ({"return_url": "https://x.uz/;a=1"}, "bad_return_url")):
        args = {"merchant": "m1", "order_id": "o1", "amount_som": 100, **kw}
        with pytest.raises(pay.PayError) as e:
            pay.payme_link(args.pop("merchant"), args.pop("order_id"), args.pop("amount_som"), **args)
        assert e.value.code == code, kw


def test_click_link_matches_docs():
    url = pay.click_link("12345", "678", "HRA-NUR-1", 150000, return_url="https://nurprint.uz/ok")
    u = urlparse(url)
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://my.click.uz/services/pay"
    assert parse_qs(u.query) == {"service_id": ["12345"], "merchant_id": ["678"], "amount": ["150000.00"],
                                 "transaction_param": ["HRA-NUR-1"], "return_url": ["https://nurprint.uz/ok"]}
    for args, code in ((("x1", "678", "o", 1), "bad_click_service"), (("1", "", "o", 1), "bad_click_merchant"),
                       (("1", "2", "o o", 1), "bad_order_id"), (("1", "2", "o", -5), "bad_amount")):
        with pytest.raises(pay.PayError) as e:
            pay.click_link(*args)
        assert e.value.code == code


def test_orders_flow():
    st = MemStore()
    plan = {**plans.DEFAULT_PLANS[1], "price_month": 300000, "price_year": 3000000}
    with pytest.raises(pay.PayError) as e:
        pay.create_order(st, company="Nur Print", plan=plan, period="month")
    assert e.value.code == "no_pay_settings"
    s = pay.save_settings(st, {"payme_merchant": "m1", "click_service_id": "11", "click_merchant_id": "22"})
    assert s["payme_account_field"] == "order_id" and s["return_url"] == ""
    for body, code in (({"payme_merchant": "a b"}, "bad_payme_merchant"), ({"click_service_id": "x"}, "bad_click_service"),
                       ({"click_merchant_id": "1.5"}, "bad_click_merchant"), ({"return_url": "ftp://a"}, "bad_return_url"),
                       ({"payme_account_field": "a-b"}, "bad_payme_field")):
        with pytest.raises(pay.PayError) as e:
            pay.save_settings(st, body)
        assert e.value.code == code
    assert pay.load_settings(st)["payme_merchant"] == "m1"           # xato saqlanmadi

    o = pay.create_order(st, company="Nur Print MChJ", plan=plan, period="year", lang="en")
    assert re.fullmatch(r"HRA-NURPRINT-\d{6}-[0-9A-F]{4}", o["id"]) and o["amount"] == 3000000
    assert set(o["links"]) == {"payme", "click"} and o["status"] == "pending" and o["currency"] == "UZS"
    assert ";a=300000000;l=en" in base64.b64decode(o["links"]["payme"].rsplit("/", 1)[1]).decode()
    assert "amount=3000000.00" in o["links"]["click"]
    for kw, code in (({"company": " "}, "bad_company"), ({"period": "week"}, "bad_period"),
                     ({"plan": plans.DEFAULT_PLANS[0]}, "no_price")):
        with pytest.raises(pay.PayError) as e:
            pay.create_order(st, **{"company": "A", "plan": plan, "period": "month", **kw})
        assert e.value.code == code
    assert pay.set_order_status(st, o["id"], "paid", license_id="abc")["license_id"] == "abc"
    assert pay.get_order(st, o["id"])["status"] == "paid"
    with pytest.raises(pay.PayError):
        pay.set_order_status(st, o["id"], "refunded")
    with pytest.raises(pay.PayError):
        pay.get_order(st, "yoq")
    for _ in range(pay.MAX_ORDERS + 5):
        pay.create_order(st, company="B", plan=plan, period="month")
    assert len(pay.list_orders(st)) == pay.MAX_ORDERS


# ------------------------------------------------------------------ oylik AI kvotasi
class _Db:
    def __init__(self, calls):
        self.calls = calls

    def usage_since(self, days):
        month = limits.utc_month()
        return [{"day": month + "-01", "calls": self.calls}, {"day": "1999-01-01", "calls": 999}]


def _st(state, ai):
    return lic.Status(state, {"roles": 1, "channels": 1, "ai_requests": ai, "phone": False})


def test_monthly_quota():
    q = limits.MonthlyQuota(_Db(9), lambda: _st("active", 10))
    assert q.limit() == 10 and q.used() == 9 and not q.exceeded()
    q.add()
    assert q.used() == 10 and q.exceeded() and "(10)" in q.message()
    assert not limits.MonthlyQuota(_Db(10**6), lambda: _st("open", 10)).exceeded()          # ochiq rejim
    assert not limits.MonthlyQuota(_Db(10**6), lambda: _st("active", -1)).exceeded()        # cheksiz tarif

    def broken():
        raise RuntimeError("store o'qilmadi")
    assert not limits.MonthlyQuota(_Db(10**6), broken).exceeded()      # holat o'qilmasa agent to'xtamaydi
    assert limits.MonthlyQuota(None, lambda: _st("active", 0)).exceeded()
    assert 0 < limits.seconds_to_month_end() <= 31 * 86400
    end = limits.seconds_to_month_end(dt.datetime(2026, 12, 31, 23, 0, tzinfo=dt.timezone.utc))
    assert end == pytest.approx(3600)
    assert limits.utc_month(dt.datetime(2026, 3, 5, tzinfo=dt.timezone.utc)) == "2026-03"


def test_llm_guard_stops_at_monthly_quota(rec):
    llm = rec.llm
    llm.quota.status_fn = lambda: _st("active", 1)
    llm.quota._month, llm.quota._used, llm.quota._at = limits.utc_month(), 1, 1e18
    sent = []

    async def call():
        sent.append(1)
        return "ok"

    with pytest.raises(LLMQuotaError) as e:
        asyncio.run(llm._guard(call()))
    assert sent == [] and e.value.daily is False and "oylik AI so'rovlari" in str(e.value)
    assert llm.blocked() and llm.status()["kind"] == "quota"
    llm.blocked_until = 0.0
    llm.quota.status_fn = lambda: _st("open", 1)
    assert asyncio.run(llm._guard(call())) == "ok" and sent == [1]


def test_limit_checks():
    on = lic.Status("active", {"roles": 2, "channels": 0, "ai_requests": 5, "phone": False})
    limits.check_roles(2, on)
    with pytest.raises(limits.LimitError) as e:
        limits.check_roles(3, on)
    assert (e.value.code, e.value.limit) == ("limit_roles", 2)
    with pytest.raises(limits.LimitError):
        limits.check_channels(1, on)
    with pytest.raises(limits.LimitError) as e:
        limits.check_phone(on)
    assert e.value.code == "no_phone"
    free = lic.Status("open", {"roles": 0, "channels": 0, "ai_requests": 0, "phone": False})
    limits.check_roles(50, free), limits.check_channels(50, free), limits.check_phone(free)
    unl = lic.Status("active", {"roles": -1, "channels": -1, "ai_requests": -1, "phone": True})
    limits.check_roles(10**6, unl), limits.check_channels(10**6, unl), limits.check_phone(unl)


# ------------------------------------------------------------------ panel API
@pytest.fixture()
def api(monkeypatch):
    os.environ["HR_AGENT_DATA"] = tempfile.mkdtemp()
    sk, pk = lic.generate_keypair()
    trusted = []                              # bo'sh — «ochiq» rejim; test kerak bo'lsa kalit qo'shadi
    monkeypatch.setattr(lic, "vendor_keys", lambda path=None: list(trusted))
    limits.invalidate()
    from recruiter.web.app import create_app
    app = create_app()
    client = TestClient(app, base_url="https://panel.test")
    assert client.post("/api/auth/register", json={"name": "HR", "username": "hr", "password": "parol123",
                                                   "company": "Nur Print", "template": "gift-master"}).status_code == 200
    ws = client.get("/api/me").json()["user"]["workspace"]
    client.get("/api/overview")

    def enforce(**lim):
        trusted[:] = [lic.parse_public_key(pk)]
        key = lic.issue(sk, company="Nur Print", plan="start", expires="2099-01-01",
                        limits={"roles": 1, "channels": 1, "ai_requests": 100, "phone": False, **lim})
        r = client.post("/api/billing/license", json={"key": key})
        assert r.status_code == 200, r.text
        return r.json()

    yield client, app, ws, enforce
    limits.invalidate()


def test_api_open_mode_has_no_limits(api):
    client, app, ws, enforce = api
    d = client.get("/api/billing").json()
    assert d["status"]["state"] == "open" and d["status"]["enforced"] is False and d["vendor_keys"] == 0
    assert [p["id"] for p in d["plans"]] == ["start", "biznes", "korporativ"]
    assert d["usage"]["roles"] >= 1 and d["seller"]["enabled"] is False and d["trial_days"] == 14
    assert client.post("/api/roles/savdo-menejeri/enabled", json={"enabled": True}).status_code == 200
    r = client.post("/api/billing/license", json={"key": "HRA1.x.y"})
    assert r.status_code == 400 and r.json()["detail"].startswith("bl_")


def test_api_role_channel_phone_limits(api):
    client, app, ws, enforce = api
    d = enforce(roles=1, channels=0, phone=False)
    assert d["status"]["state"] == "active" and d["status"]["limits"]["roles"] == 1 and d["status"]["plan"] == "start"
    r = client.post("/api/roles/savdo-menejeri/enabled", json={"enabled": True})
    assert r.status_code == 400 and r.json()["detail"] == "bl_limit_roles: 1"
    enabled = app.state.runtime.agents[ws].rec.roles.enabled_slugs()
    assert "savdo-menejeri" not in enabled
    assert client.post(f"/api/roles/{enabled[0]}/enabled", json={"enabled": True}).status_code == 200  # yoqilgan — to'sqsiz

    assert client.put("/api/inbox/webchat", json={"fields": {"origins": ["https://nurprint.uz"],
                                                             "title": "HR"}}).status_code == 200
    r = client.post("/api/inbox/webchat/enable", json={"enabled": True})
    assert r.status_code == 400 and r.json()["detail"] == "bl_limit_channels: 0"
    assert client.post("/api/inbox/webchat/enable", json={"enabled": False}).status_code == 200  # o'chirish — doim mumkin

    for path, body in (("/api/phone/number", {"fields": {}}), ("/api/phone/call", {"to": "+998901234567"})):
        r = client.post(path, json=body)
        assert r.status_code == 400 and r.json()["detail"] == "bl_no_phone", path

    d = enforce(roles=5, channels=3, phone=True)               # tarif oshirildi — darhol ruxsat
    assert client.post("/api/roles/savdo-menejeri/enabled", json={"enabled": True}).status_code == 200
    assert client.post("/api/inbox/webchat/enable", json={"enabled": True}).status_code == 200
    assert client.post("/api/phone/number", json={"fields": {}}).json().get("detail", "") != "bl_no_phone"
    d = client.get("/api/billing").json()
    assert d["usage"]["roles"] >= 2 and d["usage"]["channels"] == 1
    d = client.delete("/api/billing/license").json()
    assert d["status"]["state"] == "trial"                     # kalit olib tashlandi → sinov muddati


def test_api_seller_flow(api):
    client, app, ws, enforce = api
    assert client.post("/api/billing/issue", json={"company": "A", "plan": "start"}).json()["detail"] == "bl_no_signing_key"
    d = client.post("/api/billing/seller/keypair", json={}).json()
    pub = d["seller"]["public_key"]
    assert d["seller"]["enabled"] and lic.parse_public_key(pub) and d["seller"]["in_build"] is False
    from recruiter.settings import get_store
    from recruiter.store import GLOBAL
    secret = get_store().get(GLOBAL, lic.SIGNING_KEY)
    assert secret and lic.public_of(secret) == pub and secret not in json.dumps(d)      # yopiq kalit javobda yo'q
    assert secret not in (Path(os.environ["HR_AGENT_DATA"]) / "app.db").read_bytes().decode("latin-1")  # diskda shifrlangan
    assert client.post("/api/billing/seller/keypair", json={}).json()["detail"] == "bl_key_exists"
    assert client.post("/api/billing/seller/keypair", json={"replace": True}).json()["seller"]["public_key"] != pub

    ps = client.get("/api/billing").json()["plans"]
    ps[0]["price_month"], ps[0]["price_year"] = 250000, 2500000
    assert client.put("/api/billing/plans", json={"plans": ps}).json()["plans"][0]["price_month"] == 250000
    r = client.put("/api/billing/plans", json={"plans": [{"id": "a", "name": ""}]})
    assert r.status_code == 400 and r.json()["detail"] == "bl_bad_plan: name"

    r = client.post("/api/billing/orders", json={"company": "Olma LLC", "plan": "start"})
    assert r.json()["detail"] == "bl_no_pay_settings"
    assert client.put("/api/billing/payment", json={"payme_merchant": "a b"}).json()["detail"] == "bl_bad_payme_merchant"
    d = client.put("/api/billing/payment", json={"payme_merchant": "m1", "click_service_id": "11",
                                                 "click_merchant_id": "22", "return_url": "https://nurprint.uz/ok"}).json()
    assert d["seller"]["payment"]["click_service_id"] == "11"
    assert client.post("/api/billing/orders", json={"company": "Olma", "plan": "yoq"}).json()["detail"] == "bl_no_plan"
    r = client.post("/api/billing/orders", json={"company": "Olma LLC", "plan": "start", "period": "year", "lang": "ru"})
    order = r.json()["order"]
    assert order["amount"] == 2500000 and set(order["links"]) == {"payme", "click"}
    assert r.json()["seller"]["orders"][0]["id"] == order["id"]
    assert client.post(f"/api/billing/orders/{order['id']}/status", json={"status": "x"}).json()["detail"] == "bl_bad_status"

    r = client.post("/api/billing/issue", json={"order_id": order["id"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["license"]["company"] == "Olma LLC" and out["license"]["plan"] == "start"
    exp = D.fromisoformat(out["license"]["expires"])
    assert 360 <= (exp - dt.datetime.now(dt.timezone.utc).date()).days <= 367           # yillik buyurtma → 12 oy
    assert out["seller"]["orders"][0]["status"] == "paid" and out["seller"]["orders"][0]["license_id"] == out["license"]["id"]
    pk = lic.parse_public_key(out["seller"]["public_key"])
    assert lic.verify(out["key"], [pk])["limits"] == {"roles": 1, "channels": 2, "ai_requests": 1000, "phone": False}
    assert client.post("/api/billing/issue", json={"order_id": "yoq"}).json()["detail"] == "bl_no_order"
    r = client.post("/api/billing/issue", json={"company": "Beta", "plan": "korporativ", "months": 1})
    assert lic.verify(r.json()["key"], [pk])["limits"]["roles"] == -1
    assert client.post("/api/billing/issue", json={"company": "Beta", "plan": "start", "months": 61}).status_code == 422
    assert client.post("/api/billing/plans/reset").json()["plans"][0]["price_month"] == 0
    assert client.delete("/api/billing/seller/keypair").json()["seller"]["enabled"] is False
    kinds = [e["detail"] for e in app.state.runtime.agents[ws].rec.db.events() if e["kind"] == "license"]
    assert any(k.startswith("issued ") for k in kinds) and "seller key created" in kinds


def test_api_rights(api):
    client, app, ws, enforce = api
    assert client.post("/api/users", json={"name": "Xodim", "username": "xodim", "password": "parol123",
                                           "workspace": ws, "role": "hr"}).status_code == 200
    staff = TestClient(app, base_url="https://panel.test")
    staff.post("/api/auth/login", json={"username": "xodim", "password": "parol123"})
    anon = TestClient(app, base_url="https://panel.test")
    calls = (("get", "/api/billing", None), ("post", "/api/billing/license", {"key": "x"}),
             ("delete", "/api/billing/license", None), ("post", "/api/billing/seller/keypair", {}),
             ("delete", "/api/billing/seller/keypair", None), ("put", "/api/billing/plans", {"plans": []}),
             ("post", "/api/billing/plans/reset", None), ("put", "/api/billing/payment", {}),
             ("post", "/api/billing/orders", {"company": "a", "plan": "start"}),
             ("post", "/api/billing/orders/x/status", {"status": "paid"}),
             ("post", "/api/billing/issue", {"company": "a", "plan": "start"}))
    for cl, code in ((staff, 403), (anon, 401)):
        for method, path, body in calls:
            kw = {"json": body} if body is not None else {}
            assert getattr(cl, method)(path, **kw).status_code == code, (method, path, code)


def test_add_months():
    from recruiter.web.billing_api import add_months
    assert add_months(D(2026, 1, 31), 1) == D(2026, 2, 28)
    assert add_months(D(2026, 12, 15), 1) == D(2027, 1, 15)
    assert add_months(D(2028, 1, 31), 1) == D(2028, 2, 29)
    assert add_months(D(2026, 3, 31), 12) == D(2027, 3, 31)
    assert add_months(D(2026, 11, 30), 3) == D(2027, 2, 28)


# ------------------------------------------------------------------ CLI
def test_cli(tmp_path, capsys):
    secret = tmp_path / "seller.key"
    assert cli.main(["keygen", "--out", str(secret)]) == 0
    pub = capsys.readouterr().out.split()[-1]
    assert lic.parse_public_key(pub)
    if os.name != "nt":                     # Windows'da POSIX ruxsat bitlari yo'q
        assert oct(secret.stat().st_mode & 0o777) == "0o600"
    assert cli.main(["keygen", "--out", str(secret)]) == 2                  # ustiga yozmaydi
    assert "--force" in capsys.readouterr().err
    assert cli.main(["issue", "--key", str(secret), "--company", "Nur Print", "--plan", "biznes",
                     "--start", "2026-01-31", "--months", "12", "--roles", "7", "--phone", "no"]) == 0
    key = capsys.readouterr().out.strip()
    info = lic.verify(key, [lic.parse_public_key(pub)])
    assert info["expires"] == "2027-01-31" and info["limits"] == {"roles": 7, "channels": 5, "ai_requests": 10000,
                                                                  "phone": False}
    assert cli.main(["verify", key, "--pub", pub]) == 0
    assert json.loads(capsys.readouterr().out)["company"] == "Nur Print"
    assert cli.main(["verify", key]) == 1                    # repodagi vendor_keys.txt bo'sh
    assert "no_vendor_key" in capsys.readouterr().err
    assert cli.main(["issue", "--key", str(secret), "--company", "A", "--plan", "yoq"]) == 1   # xato nom → cheksiz emas
    assert "--roles" in capsys.readouterr().err
    assert cli.main(["issue", "--key", str(secret), "--company", "A", "--plan", "maxsus", "--roles", "3",
                     "--channels", "-1", "--ai", "500", "--phone", "yes"]) == 0
    assert lic.verify(capsys.readouterr().out.strip(), [lic.parse_public_key(pub)])["limits"] == \
        {"roles": 3, "channels": -1, "ai_requests": 500, "phone": True}
    assert cli.main(["issue", "--key", str(tmp_path / "yoq.key"), "--company", "A", "--plan", "start"]) == 1
    with pytest.raises(SystemExit):
        cli.main(["issue", "--key", str(secret), "--company", "A", "--plan", "start", "--months", "0"])


# ------------------------------------------------------------------ panel tarjimalari va qo'llanma
def _blocks() -> dict[str, set[str]]:
    js = (STATIC / "i18n.js").read_text(encoding="utf-8")
    out = {}
    for name in ("UZ", "RU", "EN"):
        m = re.search(r"const " + name + r" = \{(.*?)\r?\n\};", js, re.S)
        assert m, name
        out[name] = set(re.findall(r'^\s*"([A-Za-z0-9_.]+)":', m.group(1), re.M))
    return out


def test_panel_translations_complete():
    blocks = _blocks()
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    used = {k for k in re.findall(r't\("(bl\.[A-Za-z0-9_.]+)"', app_js) if not k.endswith("_")} | {"set.billing"}
    for prefix, values in (("bl.st_", ("open", "trial", "active", "grace", "expired", "invalid", "none")),
                           ("bl.why_", ("open", "trial", "active", "grace", "expired", "invalid", "none")),
                           ("bl.per_", ("month", "year")), ("bl.os_", ("pending", "paid", "cancelled"))):
        used |= {prefix + v for v in values}
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "recruiter/billing").glob("*.py"))
    codes = set(re.findall(r'(?:PayError|LicenseError|PlanError|LimitError)\("([a-z_]+)"', src))
    codes |= set(re.findall(r'"bl_([a-z_]+)', (ROOT / "recruiter/web/billing_api.py").read_text(encoding="utf-8")))
    assert {"limit_roles", "limit_channels", "no_phone", "bad_license", "no_signing_key"} <= codes
    used |= {"err.bl_" + c for c in codes}
    assert len(used) > 60
    for name, keys in blocks.items():
        missing = sorted(used - keys)
        assert not missing, (name, missing)


def test_uz_cyrillic_keeps_brands():
    from recruiter.textutil import to_cyrillic
    assert to_cyrillic("Payme va Click orqali litsenziya") == "Payme ва Click орқали лицензия"
    js = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert "Payme|Click" in js and '"литсенз": "лиценз"' in js


def test_tariffs_guide():
    assert content.GROUPS[-1] == "billing" and "tariffs" in center.slugs()
    for lang in center.LANGS:
        g = center.get("tariffs", lang)
        assert g and len(g["steps"]) == 12 and g["route"] == "#/settings/billing", lang
        text = json.dumps(g, ensure_ascii=False)
        assert "Payme" in text and "Click" in text
        assert all(link["url"].startswith("https://") for link in g["links"])
    assert center.get("tariffs", "uz_cyrl")["title"] == "Тарифлар, лицензия ва тўлов"


def test_panel_path_and_plan_names_survive_cyrillic():
    """Fayl yo'li va tarif nomlari kirill rejimida buzilmasin (skrinshotda topilgan xato)."""
    src = (ROOT / "recruiter/web/static/i18n.js").read_text(encoding="utf-8")
    assert src.count('"bl.pub_key_hint"') == 3 and "recruiter/billing/vendor_keys.txt" not in src
    assert src.count("{path}") >= 3
    app = (ROOT / "recruiter/web/static/app.js").read_text(encoding="utf-8")
    assert 'path: "recruiter/billing/vendor_keys.txt"' in app and "toCyrillic(p.name.uz)" in app
