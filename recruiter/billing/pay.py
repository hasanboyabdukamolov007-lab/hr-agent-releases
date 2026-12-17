"""Payme va Click to'lov havolalari hamda buyurtmalar ro'yxati (sotuvchi rejimi).

Havola formatlari rasmiy hujjatlardan (17.12.2026 da tekshirildi):
  Payme: https://developer.help.paycom.uz/initsializatsiya-platezhey/otpravka-cheka-po-metodu-get
         https://checkout.paycom.uz/<base64("m=...;ac.<maydon>=...;a=<tiyin>;l=..;c=..")>
  Click: https://docs.click.uz/en/?p=101
         https://my.click.uz/services/pay?service_id=&merchant_id=&amount=N.NN&transaction_param=&return_url=

To'lov avtomatik tasdiqlanmaydi: Payme/Click server-to-server so'rovlari uchun internetdan ko'rinadigan server kerak.
Sotuvchi pul tushganini o'z kabinetida ko'radi va buyurtmani panelda «To'landi» deb belgilaydi, so'ng litsenziya chiqaradi.
"""
from __future__ import annotations

import base64
import datetime as _dt
import re
import secrets
from urllib.parse import urlencode, urlparse

PAY_KEY = "billing_payment"
ORDERS_KEY = "billing_orders"
MAX_ORDERS = 200
MAX_AMOUNT = 10_000_000_000                 # so'm
PAYME_BASE = "https://checkout.paycom.uz/"
CLICK_BASE = "https://my.click.uz/services/pay"
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
_MERCHANT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DIGITS = re.compile(r"^[0-9]{1,12}$")
_ORDER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PAY_FIELDS = ("payme_merchant", "payme_account_field", "click_service_id", "click_merchant_id", "return_url")


class PayError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _amount(som) -> int:
    try:
        n = int(som)
    except (TypeError, ValueError):
        raise PayError("bad_amount") from None
    if n <= 0 or n > MAX_AMOUNT:
        raise PayError("bad_amount")
    return n


def _return_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    p = urlparse(url)
    if p.scheme != "https" or not p.netloc or any(c in url for c in ";\n\r "):
        raise PayError("bad_return_url")
    return url


def payme_link(merchant: str, order_id: str, amount_som, *, field: str = "order_id", lang: str = "uz",
               return_url: str = "") -> str:
    merchant = (merchant or "").strip()
    if not _MERCHANT.match(merchant):
        raise PayError("bad_payme_merchant")
    if not _FIELD.match(field or ""):
        raise PayError("bad_payme_field")
    if not _ORDER_ID.match(order_id or ""):
        raise PayError("bad_order_id")
    tiyin = _amount(amount_som) * 100
    lang = lang if lang in ("uz", "ru", "en") else "uz"
    parts = [f"m={merchant}", f"ac.{field}={order_id}", f"a={tiyin}", f"l={lang}"]
    ret = _return_url(return_url)
    if ret:
        parts.append(f"c={ret}")
    return PAYME_BASE + base64.b64encode(";".join(parts).encode("utf-8")).decode("ascii")


def click_link(service_id: str, merchant_id: str, order_id: str, amount_som, *, return_url: str = "") -> str:
    service_id, merchant_id = (service_id or "").strip(), (merchant_id or "").strip()
    if not _DIGITS.match(service_id):
        raise PayError("bad_click_service")
    if not _DIGITS.match(merchant_id):
        raise PayError("bad_click_merchant")
    if not _ORDER_ID.match(order_id or ""):
        raise PayError("bad_order_id")
    q = {"service_id": service_id, "merchant_id": merchant_id, "amount": f"{_amount(amount_som)}.00",
         "transaction_param": order_id}
    ret = _return_url(return_url)
    if ret:
        q["return_url"] = ret
    return CLICK_BASE + "?" + urlencode(q)


# ---------------------------------------------------------------- sozlamalar
def load_settings(store) -> dict:
    from ..store import GLOBAL
    raw = store.get(GLOBAL, PAY_KEY) or {}
    out = {k: str(raw.get(k) or "") for k in PAY_FIELDS}
    out["payme_account_field"] = out["payme_account_field"] or "order_id"
    return out


def save_settings(store, body: dict) -> dict:
    from ..store import GLOBAL
    cur = load_settings(store)
    for k in PAY_FIELDS:
        if k in body:
            cur[k] = str(body.get(k) or "").strip()
    if cur["payme_merchant"] and not _MERCHANT.match(cur["payme_merchant"]):
        raise PayError("bad_payme_merchant")
    if not _FIELD.match(cur["payme_account_field"] or "order_id"):
        raise PayError("bad_payme_field")
    if cur["click_service_id"] and not _DIGITS.match(cur["click_service_id"]):
        raise PayError("bad_click_service")
    if cur["click_merchant_id"] and not _DIGITS.match(cur["click_merchant_id"]):
        raise PayError("bad_click_merchant")
    cur["return_url"] = _return_url(cur["return_url"])
    store.set(GLOBAL, PAY_KEY, cur)
    return cur


# ---------------------------------------------------------------- buyurtmalar
def _slug(company: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "", company or "").upper()[:8]
    return s or "CO"


def new_order_id(company: str, today: _dt.date | None = None) -> str:
    d = today or _dt.datetime.now(_dt.timezone.utc).date()
    return f"HRA-{_slug(company)}-{d.strftime('%y%m%d')}-{secrets.token_hex(2).upper()}"


def list_orders(store) -> list[dict]:
    from ..store import GLOBAL
    raw = store.get(GLOBAL, ORDERS_KEY) or []
    return [o for o in raw if isinstance(o, dict)]


def _save_orders(store, orders: list[dict]) -> None:
    from ..store import GLOBAL
    store.set(GLOBAL, ORDERS_KEY, orders[-MAX_ORDERS:])


def create_order(store, *, company: str, plan: dict, period: str, lang: str = "uz") -> dict:
    company = " ".join(str(company or "").split())[:120]
    if not company:
        raise PayError("bad_company")
    if period not in ("month", "year"):
        raise PayError("bad_period")
    amount = plan["price_month"] if period == "month" else plan["price_year"]
    if not amount:
        raise PayError("no_price")
    st = load_settings(store)
    oid = new_order_id(company)
    links = {}
    if st["payme_merchant"]:
        links["payme"] = payme_link(st["payme_merchant"], oid, amount, field=st["payme_account_field"],
                                    lang=lang if lang in ("uz", "ru", "en") else "uz", return_url=st["return_url"])
    if st["click_service_id"] and st["click_merchant_id"]:
        links["click"] = click_link(st["click_service_id"], st["click_merchant_id"], oid, amount,
                                    return_url=st["return_url"])
    if not links:
        raise PayError("no_pay_settings")
    order = {"id": oid, "company": company, "plan": plan["id"], "period": period, "amount": amount,
             "currency": "UZS", "links": links, "status": "pending", "license_id": "",
             "created": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    orders = list_orders(store)
    orders.append(order)
    _save_orders(store, orders)
    return order


def set_order_status(store, oid: str, status: str, *, license_id: str = "") -> dict:
    if status not in ("pending", "paid", "cancelled"):
        raise PayError("bad_status")
    orders = list_orders(store)
    for o in orders:
        if o.get("id") == oid:
            o["status"] = status
            if license_id:
                o["license_id"] = license_id
            _save_orders(store, orders)
            return o
    raise PayError("no_order")


def get_order(store, oid: str) -> dict:
    for o in list_orders(store):
        if o.get("id") == oid:
            return o
    raise PayError("no_order")
