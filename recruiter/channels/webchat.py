"""Sayt chati: kompaniya saytiga bitta <script> qo'yiladi — tashrif buyuruvchi agent bilan yozishadi.

Brauzer → POST /w/<ish joyi>/<kalit>/send (xabar), GET .../poll (javoblar). Faqat panelda ko'rsatilgan
saytlardan (origins) so'rov qabul qilinadi. Tashrif buyuruvchi anonim: tasodifiy sessiya ID (brauzerda saqlanadi).
"""
from __future__ import annotations

import json
import re
import secrets
import time
from collections import defaultdict, deque
from typing import TYPE_CHECKING

from .base import ChannelError, Inbound, clip

if TYPE_CHECKING:
    from .hub import ChannelHub

SID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_TEXT = 2000
RATE = {"sid": (20, 600), "ip": (60, 600)}       # 10 daqiqada eng ko'pi bilan
WIDGET_PATH = "widget.js"


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and q[0] < now - window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if len(self._hits) > 5000:            # xotira o'smasin
            for k in [k for k, v in self._hits.items() if not v][:2500]:
                self._hits.pop(k, None)
        return True


class WebChat:
    kind = "webchat"

    def __init__(self, hub: "ChannelHub"):
        self.hub = hub
        self.limits = RateLimiter()

    async def start(self) -> None:
        if not self.hub.book.config("webchat").get("origins"):
            raise ChannelError("missing_fields", "origins")

    async def stop(self) -> None:
        return None

    async def check(self) -> dict:
        await self.start()
        return {"origins": self.hub.book.config("webchat").get("origins")}

    def origin_ok(self, origin: str | None) -> bool:
        origins = self.hub.book.config("webchat").get("origins") or []
        return bool(origin) and origin.rstrip("/") in origins

    def receive(self, sid: str, text: str, ip: str) -> Inbound:
        if not SID_RE.match(sid or ""):
            raise ChannelError("bad_field", "sid")
        text = clip(" ".join((text or "").split("\x00")).strip(), MAX_TEXT)
        if not text:
            raise ChannelError("bad_field", "text")
        if not self.limits.allow("sid:" + sid, *RATE["sid"]) or not self.limits.allow("ip:" + ip, *RATE["ip"]):
            raise ChannelError("rate_limited")
        return Inbound("webchat", "w:" + sid, f"w:{sid}:{secrets.token_hex(6)}", text, "", None, [], "", {})

    def poll(self, sid: str, after: int) -> list[dict]:
        if not SID_RE.match(sid or ""):
            raise ChannelError("bad_field", "sid")
        return self.hub.book.outbox_after("webchat", "w:" + sid, max(0, int(after)))

    async def send(self, external_id: str, text: str, contact: dict) -> str:
        return str(self.hub.book.outbox_put("webchat", external_id, clip(text, 4000)))


def widget_js(base: str, cfg: dict, lang: str = "uz") -> str:
    """Saytga qo'yiladigan skript. Matnlar kompaniya sozlamasidan; maxfiylik eslatmasi doim ko'rinadi."""
    texts = {
        "uz": {"placeholder": "Xabar yozing…", "send": "Yuborish", "privacy": "Yozganlaringiz kompaniyaga va uning "
               "AI yordamchisiga yuboriladi. Shaxsiy hujjat raqamlarini yozmang.", "open": "Savol bering"},
        "ru": {"placeholder": "Напишите сообщение…", "send": "Отправить", "privacy": "Ваши сообщения получают "
               "компания и её AI-помощник. Не пишите номера личных документов.", "open": "Задать вопрос"},
        "en": {"placeholder": "Type a message…", "send": "Send", "privacy": "Your messages go to the company and its "
               "AI assistant. Don't share ID document numbers.", "open": "Ask a question"},
    }.get(lang, {})
    conf = {"base": base, "title": cfg.get("title") or "", "greeting": cfg.get("greeting") or "",
            "color": cfg.get("color") or "#2563eb", **texts}
    return WIDGET_TEMPLATE.replace("__CONF__", json.dumps(conf, ensure_ascii=False).replace("</", "<\\/"))


WIDGET_TEMPLATE = r"""(function(){
if(window.__hrAgentChat)return;window.__hrAgentChat=1;
var C=__CONF__,K="hrchat:"+C.base,st={};
try{st=JSON.parse(localStorage.getItem(K)||"{}")}catch(e){}
if(!st.sid){var a=new Uint8Array(18);crypto.getRandomValues(a);st.sid=Array.from(a,function(b){return("0"+b.toString(16)).slice(-2)}).join("");st.after=0;st.log=[]}
function save(){try{st.log=st.log.slice(-60);localStorage.setItem(K,JSON.stringify(st))}catch(e){}}
var root=document.createElement("div");root.style.cssText="position:fixed;right:18px;bottom:18px;z-index:2147483000;font:14px/1.4 system-ui,sans-serif";
var btn=document.createElement("button");btn.type="button";btn.textContent=C.open;btn.style.cssText="background:"+C.color+";color:#fff;border:0;border-radius:22px;padding:11px 18px;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.2)";
var box=document.createElement("div");box.style.cssText="display:none;width:330px;max-width:calc(100vw - 36px);height:440px;max-height:70vh;background:#fff;color:#111;border-radius:14px;box-shadow:0 8px 30px rgba(0,0,0,.25);flex-direction:column;overflow:hidden";
var head=document.createElement("div");head.style.cssText="background:"+C.color+";color:#fff;padding:10px 14px;font-weight:600;display:flex;justify-content:space-between";
var ht=document.createElement("span");ht.textContent=C.title||C.open;var x=document.createElement("button");x.type="button";x.textContent="×";x.setAttribute("aria-label","close");x.style.cssText="background:none;border:0;color:#fff;font-size:20px;cursor:pointer;line-height:1";head.appendChild(ht);head.appendChild(x);
var list=document.createElement("div");list.style.cssText="flex:1;overflow:auto;padding:10px;background:#f6f7f9";
var note=document.createElement("div");note.textContent=C.privacy;note.style.cssText="font-size:11px;color:#666;padding:6px 10px;border-top:1px solid #eee";
var form=document.createElement("form");form.style.cssText="display:flex;border-top:1px solid #eee";
var inp=document.createElement("textarea");inp.rows=1;inp.maxLength=2000;inp.placeholder=C.placeholder;inp.style.cssText="flex:1;border:0;padding:10px;resize:none;font:inherit;outline:none";
var sb=document.createElement("button");sb.type="submit";sb.textContent=C.send;sb.style.cssText="border:0;background:none;color:"+C.color+";font-weight:600;padding:0 14px;cursor:pointer";
form.appendChild(inp);form.appendChild(sb);box.appendChild(head);box.appendChild(list);box.appendChild(note);box.appendChild(form);root.appendChild(box);root.appendChild(btn);
function bubble(t,me){var d=document.createElement("div");d.textContent=t;d.style.cssText="max-width:85%;margin:4px 0;padding:8px 10px;border-radius:12px;white-space:pre-wrap;word-wrap:break-word;"+(me?"margin-left:auto;background:"+C.color+";color:#fff":"background:#fff;border:1px solid #e5e7eb");list.appendChild(d);list.scrollTop=list.scrollHeight}
function render(){list.innerHTML="";if(C.greeting)bubble(C.greeting,false);st.log.forEach(function(m){bubble(m[1],m[0])})}
var timer=null,open=false;
function poll(){fetch(C.base+"/poll?sid="+st.sid+"&after="+(st.after||0),{credentials:"omit"}).then(function(r){return r.ok?r.json():{items:[]}}).then(function(d){(d.items||[]).forEach(function(m){st.after=Math.max(st.after||0,m.id);st.log.push([false,m.text]);bubble(m.text,false)});save()}).catch(function(){})}
function setOpen(v){open=v;box.style.display=v?"flex":"none";btn.style.display=v?"none":"inline-block";clearInterval(timer);timer=setInterval(poll,v?4000:30000);if(v){render();poll();inp.focus()}}
btn.onclick=function(){setOpen(true)};x.onclick=function(){setOpen(false)};
form.onsubmit=function(e){e.preventDefault();var t=inp.value.trim();if(!t)return;inp.value="";st.log.push([true,t]);bubble(t,true);save();
fetch(C.base+"/send",{method:"POST",credentials:"omit",headers:{"Content-Type":"text/plain"},body:JSON.stringify({sid:st.sid,text:t})}).catch(function(){})};
inp.addEventListener("keydown",function(e){if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();form.requestSubmit?form.requestSubmit():form.onsubmit(e)}});
function mount(){document.body.appendChild(root);setOpen(false)}
if(document.body)mount();else document.addEventListener("DOMContentLoaded",mount);
})();
"""
