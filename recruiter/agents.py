"""3.2.0: alohida agentlar.

Har bir agent — o'z ish joyi (workspace): o'z Telegram akkaunti, kanallari, bazasi va sozlamalari.
Foydalanuvchining «uy» ish joyi (ro'yxatdan o'tgandagi, odatda HR) o'zgarmaydi; qo'shimcha agentlar
shu uy ish joyiga bog'lanadi (store: <uy>/agents), tanlangani esa «faol agent» (store: <uy>/active_agent:<uid>).
Panel so'rovlari faol agent ustida ishlaydi, shuning uchun HR agentning Telegrami boshqa agentlarga aralashmaydi.
"""
from __future__ import annotations

import shutil

from .settings import SLUG_RE, list_workspaces, unique_slug, workspace_name, workspaces_dir

AGENTS_KEY = "agents"
MAX_AGENTS = 10            # uy agenti bilan birga
# Yangi agentga uy agentidan ko'chirilmaydigan sozlamalar: Telegram akkaunti va unga bog'liq narsalar,
# pauza holati, agentlar ro'yxati va faol agent belgisi.
_NO_COPY = {"tg_session", "tg_me", "tg_report_chat", "ai_paused", AGENTS_KEY}


class AgentsError(ValueError):
    pass


def _active_key(uid: int) -> str:
    return f"active_agent:{uid}"


def family(store, home: str) -> list[str]:
    """Uy agenti va unga qo'shilgan agentlar (mavjudlari), tartib bilan."""
    have = set(list_workspaces())
    extra = store.get(home, AGENTS_KEY, [], inherit=False) or []
    out = [home] if home in have else []
    for ws in extra:
        if isinstance(ws, str) and ws in have and ws not in out:
            out.append(ws)
    return out


def active(store, user: dict) -> str:
    home = user.get("workspace") or ""
    if not home:
        return ""
    ws = store.get(home, _active_key(user["id"]), "", inherit=False)
    return ws if ws and ws in family(store, home) else home


def set_active(store, user: dict, ws: str) -> str:
    home = user.get("workspace") or ""
    if ws not in family(store, home):
        raise AgentsError("agent_not_found")
    store.set(home, _active_key(user["id"]), None if ws == home else ws)
    return ws


def new_workspace(store, home: str, name: str) -> str:
    """Uy agentining sozlamalaridan nusxa olib, yangi ish joyi yaratadi (Telegramsiz) va ro'yxatga qo'shadi."""
    fam = family(store, home)
    if not fam:
        raise AgentsError("no_workspace")
    if len(fam) >= MAX_AGENTS:
        raise AgentsError("agents_limit")
    slug = unique_slug(f"{home}-{name or 'agent'}")[:40].strip("-")
    if not SLUG_RE.match(slug):
        slug = unique_slug(f"{home}-agent")
    src = workspaces_dir() / home
    dst = workspaces_dir() / slug
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src / "config", dst / "config", dirs_exist_ok=True)
    if (src / "skills").is_dir():
        shutil.copytree(src / "skills", dst / "skills", dirs_exist_ok=True)
    for key, value in store.scope_items(home).items():
        if key in _NO_COPY or key.startswith("active_agent:"):
            continue
        store.set(slug, key, value)
    store.set(home, AGENTS_KEY, [w for w in fam if w != home] + [slug])
    return slug


def remove(store, user: dict, ws: str) -> None:
    home = user.get("workspace") or ""
    if ws == home:
        raise AgentsError("agent_home")
    fam = family(store, home)
    if ws not in fam:
        raise AgentsError("agent_not_found")
    store.set(home, AGENTS_KEY, [w for w in fam if w not in (home, ws)] or None)
    if active(store, user) == ws:
        store.set(home, _active_key(user["id"]), None)
    # Fayllar o'chirilmaydi: nomzod/mijoz yozishmalari yo'qolmasin. Papka nomi «_» bilan boshlanib, yashiriladi.
    src = workspaces_dir() / ws
    if src.is_dir():
        dst = workspaces_dir() / f"_ochirilgan-{ws}"
        n = 2
        while dst.exists():
            dst = workspaces_dir() / f"_ochirilgan-{ws}-{n}"
            n += 1
        src.rename(dst)
    for key in store.scope_items(ws):
        store.set(ws, key, None)


def tg_connected(store, ws: str) -> bool:
    return bool(store.get(ws, "tg_session", None, inherit=False))


def card(store, ws: str, home: str, rec=None) -> dict:
    """Panel uchun qisqa ma'lumot. rec — ishlab turgan agent (bo'lsa, persona va rol shundan olinadi)."""
    out = {"workspace": ws, "home": ws == home, "company": workspace_name(ws),
           "telegram": tg_connected(store, ws), "tg_me": store.get(ws, "tg_me", None, inherit=False) or {}}
    if rec is not None:
        p = rec.cfg.company.persona
        role = rec.main_role()
        out.update(name=p.name, gender=p.gender, moods=dict(p.moods), look=dict(p.look), role=role.slug if role else "",
                   role_title=role.title() if role else "", roles=rec.roles.enabled_slugs())
    return out
