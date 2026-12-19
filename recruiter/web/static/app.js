/* HR-Agent paneli — tashqi kutubxonasiz, oflayn ishlaydi. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const S = {user: null, me: null, lang: localStorage.getItem("hr.lang") || "uz", page: "home", param: null,
  cands: [], candFilter: {group: "active", vacancy: "", q: ""}, sel: null, detail: null, dtab: "summary",
  approvals: null, leadSel: 0, settingsTab: "ai", hotkeys: {}, overview: null, timers: []};

// ------------------------------------------------------------------ i18n
function t(key, vars) {
  const dict = I18N[S.lang] || I18N.uz;
  let s = dict[key] ?? I18N.uz[key] ?? I18N.en[key] ?? key;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  // oʻ/gʻ belgisi (U+02BB) shriftda keng chiqadi — oʻqishga qulay tipografik apostrofga almashtiriladi
  return S.lang === "uz" ? s.replace(/ʻ/g, "‘").replace(/ʼ/g, "’") : s;
}
function setLang(l) {
  S.lang = I18N[l] ? l : "uz";
  localStorage.setItem("hr.lang", S.lang);
  document.documentElement.lang = {uz: "uz", uz_cyrl: "uz-Cyrl", ru: "ru", en: "en"}[S.lang];
}
const PROF_ALIAS = {experience: "work_history", city: "location", salary: "salary_expectation", name: "full_name", language: "languages"};
const STAGE_ALIAS = {shortlist: "shortlisted", reject: "rejected", hire: "hired"};
const stageName = (s) => { s = STAGE_ALIAS[s] || s; const v = t("st." + s); return v === "st." + s ? (s || "—") : v; };

// ------------------------------------------------------------------ api
async function api(path, opts = {}) {
  const init = {method: opts.method || (opts.body !== undefined ? "POST" : "GET"), headers: {}, credentials: "same-origin"};
  if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
  if (opts.raw !== undefined) { init.method = "POST"; init.headers["Content-Type"] = opts.type; init.body = opts.raw; }
  let r;
  try { r = await fetch(path, init); } catch (e) { throw new ApiError(0, "network"); }
  if (r.status === 401 && !path.startsWith("/api/auth")) { S.user = null; renderAuth(); throw new ApiError(401, "auth"); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new ApiError(r.status, (data && data.detail) || String(data).slice(0, 200));
  return data;
}
class ApiError extends Error {
  constructor(status, detail) { super(typeof detail === "string" ? detail : JSON.stringify(detail)); this.status = status; this.detail = this.message; }
}
function errText(e) {
  const d = (e && e.detail) || String(e);
  const code = d.split(":")[0];
  const known = t("err." + code, {n: esc((d.split(":")[1] || "").trim())});
  if (known !== "err." + code) return known;
  if (code.startsWith("hl_eleven_")) { const k = "err.ph_" + code.slice(10); if (t(k) !== k) return t(k); }   // qoʻllanma ovozi: ElevenLabs xatolari qoʻngʻiroq xatolari bilan bir xil
  if (Array.isArray(e?.detail) || d.startsWith("[{")) return t("err.form");
  return d.length > 220 ? d.slice(0, 220) + "…" : d;
}
function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "bad" ? 6000 : 3200);
}
async function act(btn, fn, okMsg) {
  const old = btn ? btn.innerHTML : null;
  if (btn) { btn.disabled = true; btn.innerHTML = `<i class="spin"></i>${old}`; }
  try { const r = await fn(); if (okMsg) toast(okMsg, "ok"); return r; }
  catch (e) { if (e.status !== 401) toast(errText(e), "bad"); return undefined; }
  finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
}

// ------------------------------------------------------------------ formatlash
function parseDate(s) { if (!s) return null; const d = new Date(s); return isNaN(d) ? null : d; }
const pad = (n) => String(n).padStart(2, "0");
function usd(v) {
  v = +v || 0;
  return v > 0 && v < 0.01 ? "<$0.01" : "$" + (v >= 100 ? v.toFixed(0) : v.toFixed(2));
}
function costCard(c) {
  const k = c.by_kind || {};
  const row = (label, v, extra = "") => `<div class="cost-row"><span class="grow">${label}${extra ? ` <span class="faint">${extra}</span>` : ""}</span><b>${usd(v)}</b></div>`;
  const est = (c.estimated || []).length ? `<div class="small faint" style="margin-top:4px">${esc(t("cost.estimated", {models: c.estimated.join(", ")}))}</div>` : "";
  const lim = c.budget > 0 ? ` / ${usd(c.budget)}` : "";
  const over = c.over_budget ? `<div class="small" style="color:var(--bad,#c0392b);margin-top:6px">${esc(t("cost.over_budget"))}</div>` : "";
  const top = (c.by_purpose || []).filter((p) => p.usd >= 0.01).slice(0, 4);
  const plab = (p) => { const k = "cost.p_" + p; return t(k) === k ? p : t(k); };
  const purposes = top.length ? `<details class="more" style="margin-top:8px"><summary class="small">${t("cost.by_purpose")}</summary><div class="cost-rows">${top.map((p) => row(esc(plab(p.purpose)), p.usd, t("cost.requests", {n: p.requests}))).join("")}</div></details>` : "";
  return `<div class="card cost-card"><div class="card-h"><h2 class="grow">${t("cost.title")}</h2><span class="faint small">${t("home.today")}: ${usd(c.today)}${lim}</span></div>
    <div class="cost-main"><div><div class="faint small">${t("cost.month")}</div><b>${usd(c.month)}</b></div>
      <div class="cost-fc"><div class="faint small">${t("cost.forecast")}</div><span>≈ ${usd(c.forecast)}</span></div></div>
    <div class="cost-rows">${row(t("cost.text"), k.text)}${row(t("cost.voice"), k.voice)}${row(t("cost.calls"), k.calls, c.call_minutes ? t("cost.minutes", {n: c.call_minutes}) : "")}</div>${purposes}${over}
    <div class="cost-note small faint">${esc(t("cost.note", {date: c.checked || ""}))}${est}</div></div>`;
}
function fmtDur(sec) {
  if (sec == null) return "—";
  if (sec < 90) return t("met.sec", {n: Math.round(sec)});
  if (sec < 5400) return t("met.min", {n: Math.round(sec / 60)});
  return t("met.hour", {n: (sec / 3600).toFixed(1)});
}
function metricsCard(m) {
  if (!m || !m.funnel || !m.funnel.came) return "";
  const f = m.funnel;
  const steps = [["came", f.came], ["talked", f.talked], ["evaluated", f.evaluated], ["short", f.shortlisted], ["hired", f.hired]];
  const bar = (n) => `<div class="bar"><i style="width:${Math.max(2, Math.round(100 * n / f.came))}%"></i></div>`;
  const src = (m.sources || []).filter((x) => x.count).slice(0, 3);
  return `<div class="card"><div class="card-h"><h2 class="grow">${t("met.title")}</h2><span class="faint small">${t("met.days", {n: m.days})}</span></div>
    <div class="cost-rows">${steps.map(([k, n]) => `<div class="cost-row"><span class="grow">${t("met." + k)}${bar(n)}</span><b>${n}</b></div>`).join("")}</div>
    <div class="cost-rows" style="margin-top:8px"><div class="cost-row"><span class="grow">${t("met.reply")}</span><b>${fmtDur(m.reply_median_sec)}</b></div>
      ${m.eval_median_hours != null ? `<div class="cost-row"><span class="grow">${t("met.to_eval")}</span><b>${fmtDur(m.eval_median_hours * 3600)}</b></div>` : ""}
      ${m.shortlist_rate != null ? `<div class="cost-row"><span class="grow">${t("met.rate")}</span><b>${m.shortlist_rate}%</b></div>` : ""}</div>
    ${src.length ? `<div class="small faint" style="margin-top:8px">${t("met.sources")}: ${src.map((x) => `${esc(x.source)} ${x.good}/${x.count}`).join(" · ")}</div>` : ""}</div>`;
}
function fmtTime(s) {
  const d = parseDate(s); if (!d) return "";
  const now = new Date(), diff = (now - d) / 1000;
  if (diff < 60) return t("time.now");
  if (diff < 3600) return t("time.min", {n: Math.floor(diff / 60)});
  if (d.toDateString() === now.toDateString()) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return t("time.yesterday");
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
}
function fmtFull(s) { const d = parseDate(s); return d ? `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}` : ""; }
function fmtDay(iso) { if (!iso) return ""; const [y, m, d] = iso.split("-"); return `${d}.${m}.${y}`; }
function isoIn(days) { const d = new Date(); d.setDate(d.getDate() + days); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
function initials(name) { return (name || "?").replace(/[@+\d]/g, "").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "?"; }
const PALETTE = ["#6366f1", "#0ea5e9", "#14b8a6", "#22c55e", "#f59e0b", "#ef4444", "#ec4899", "#8b5cf6", "#64748b", "#0891b2"];
function avatar(c, cls = "") { return `<div class="ava ${cls}" style="background:${PALETTE[(c.id || 0) % PALETTE.length]}">${esc(initials(c.name))}</div>`; }
function scoreCls(v) { return v == null ? "na" : v >= 70 ? "hi" : v >= 50 ? "mid" : "lo"; }
function scoreBadge(v) { return `<span class="score ${scoreCls(v)}">${v == null ? "—" : Math.round(v)}</span>`; }
function stageBadge(s) {
  const cls = {shortlisted: "ok", interview: "acc", hired: "ok", reserve: "warn", rejected: "bad", declined: "bad",
    unresponsive: "", lead: "info", new: "info", screening: "info", testing: "info"}[s] || "";
  return `<span class="badge ${cls}">${esc(stageName(s))}</span>`;
}
function riskBadge(p) {
  if (p.ready) return `<span class="badge ok">${t("task.ready")}</span>`;
  const m = {ok: ["ok", "task.on_track"], risk: ["warn", "task.at_risk"], overdue: ["bad", "task.overdue"], done: ["", "task.closed"]}[p.risk] || ["", p.risk];
  return `<span class="badge ${m[0]}">${t(m[1])}</span>`;
}
function daysLeft(n) { return n < 0 ? t("task.days_over", {n: -n}) : n === 0 ? t("task.today") : t("task.days_left", {n}); }
function nl2br(s) { return esc(s).replace(/\n/g, "<br>"); }
function opt(v, label, sel) { return `<option value="${esc(v)}" ${sel ? "selected" : ""}>${esc(label)}</option>`; }

// ------------------------------------------------------------------ ikonlar
const IC = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  tasks: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="m3.5 6 1.5 1.5L7.5 5M3.5 12 5 13.5 7.5 11M3.5 18 5 19.5 7.5 17"/>',
  people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.8 3.4-6 6.5-6s5.7 2.2 6.5 6"/><circle cx="17.5" cy="9" r="2.5"/><path d="M16 14.2c2.7.2 4.6 2.2 5.2 5.3"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  brief: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  pause: '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
  play: '<path d="M7 5v14l11-7z"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  send: '<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>',
  dl: '<path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
  bolt: '<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  plane: '<path d="m22 2-7 20-4-9-9-4z"/>',
  hash: '<path d="M5 9h14M5 15h14M10 3 8 21M16 3l-2 18"/>',
  card: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M7 15h3"/>',
  building: '<rect x="4" y="3" width="16" height="18" rx="1.5"/><path d="M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2"/>',
  sliders: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1-4.2 4.2-7 8-7s7 2.8 8 7"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z"/><path d="M8.5 10.5h7M8.5 13.5h4.5"/>',
  speaker: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
  stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
  phone: '<path d="M5 3.5h3.5l1.8 4.5-2.3 1.4a11 11 0 0 0 6.6 6.6l1.4-2.3 4.5 1.8V19a2 2 0 0 1-2 2A16.5 16.5 0 0 1 3 5.5a2 2 0 0 1 2-2z"/>',
  back: '<path d="M15 18 9 12l6-6"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
  ban: '<circle cx="12" cy="12" r="9"/><path d="m5.6 5.6 12.8 12.8"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  inbox: '<path d="M3 13h5l1.5 3h5l1.5-3h5"/><path d="M5.5 5h13L21 13v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6z"/>',
  book: '<path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H11v17H5.5A1.5 1.5 0 0 1 4 18.5zM20 4.5A1.5 1.5 0 0 0 18.5 3H13v17h5.5a1.5 1.5 0 0 0 1.5-1.5z"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.7-4.3L4 8.5M4 4v4.5h4.5M4 13a8 8 0 0 0 14.7 4.3l1.3-1.8M20 20v-4.5h-4.5"/>',
  gift: '<path d="M20 12v9H4v-9M2 7h20v5H2zM12 22V7M12 7H7.5a2.5 2.5 0 1 1 0-5C11 2 12 7 12 7zM12 7h4.5a2.5 2.5 0 1 0 0-5C13 2 12 7 12 7z"/>',
};
const icon = (n) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${IC[n]}</svg>`;

// ------------------------------------------------------------------ modal
function modal(title, body, foot = "", cls = "") {
  closeModal();
  const root = $("#modal-root");
  root.innerHTML = `<div class="overlay"><div class="modal ${cls}" role="dialog" aria-modal="true">
    <div class="modal-h"><h2>${title}</h2><button class="btn ghost sm" data-close>${icon("x").replace("<svg", '<svg width="16" height="16"')}</button></div>
    <div class="modal-b">${body}</div>${foot ? `<div class="modal-f">${foot}</div>` : ""}</div></div>`;
  const ov = $(".overlay", root);
  ov.addEventListener("mousedown", (e) => { if (e.target === ov) closeModal(); });
  $$("[data-close]", root).forEach((b) => b.onclick = closeModal);
  const f = $("input,textarea,select", $(".modal-b", root));
  if (f) setTimeout(() => f.focus(), 30);
  return $(".modal", root);
}
function closeModal() {
  for (const x of MODAL_3D) x.dispose();
  MODAL_3D.clear();
  $("#modal-root").innerHTML = "";
}
const modalOpen = () => !!$("#modal-root .overlay");
function confirmBox(text, okLabel, danger = false) {
  return new Promise((res) => {
    const m = modal(t("common.confirm"), `<p style="margin:0">${text}</p>`,
      `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn ${danger ? "bad" : "primary"}" id="cf-ok">${okLabel}</button>`);
    $("#cf-ok", m).onclick = () => { closeModal(); res(true); };
    $$("[data-close]", m).forEach((b) => b.addEventListener("click", () => res(false)));
  });
}

// ------------------------------------------------------------------ 3.8.1: panel nomi va logosi
const brandName = () => (S.brand && S.brand.name) || "HR-Agent";
const brandLogo = () => (S.brand && S.brand.logo) || "/static/icon.svg";
function applyBrand(b) {
  if (b) S.brand = b;
  document.title = brandName();
  const link = document.querySelector('link[rel="icon"]');
  if (link) { link.href = brandLogo(); link.type = S.brand?.logo ? S.brand.logo.slice(5, S.brand.logo.indexOf(";")) : "image/svg+xml"; }
}
function logoToDataUrl(file) {
  // Katta rasm 256 px gacha kichraytiriladi (PNG) — panel tez ochilsin, server cheklovidan oshmasin
  return new Promise((resolve, reject) => {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) return reject({detail: "brand_bad_logo"});
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, 256 / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      resolve(c.toDataURL("image/png"));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject({detail: "brand_bad_logo"}); };
    img.src = url;
  });
}
function brandCard(el) {
  const box = document.createElement("div");
  box.innerHTML = cardSec(t("br.title"), t("br.sub"), `
    <div class="br-row"><img class="br-logo" id="br-img" src="${esc(brandLogo())}" alt="">
      <div class="grow"><label class="f">${t("br.name")}<input class="input" id="br-name" maxlength="40" value="${esc(S.brand?.name || "")}" placeholder="HR-Agent"></label>
      <div class="row wrap"><label class="btn">${ic15("file")} ${t("br.upload")}<input type="file" id="br-file" accept="image/png,image/jpeg,image/webp" hidden></label>
        <button type="button" class="btn ghost" id="br-rm"${S.brand?.logo ? "" : " hidden"}>${t("br.remove")}</button></div>
      <p class="small faint" style="margin:6px 0 0">${t("br.hint")}</p></div></div>
    <div class="actions"><button class="btn primary" id="br-save">${t("common.save")}</button></div>`);
  el.prepend(box);
  let logo = null, keep = true;
  $("#br-file", box).onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try { logo = await logoToDataUrl(f); keep = false; $("#br-img", box).src = logo; $("#br-rm", box).hidden = false; }
    catch (err) { toast(errText(err), "bad"); }
  };
  $("#br-rm", box).onclick = () => { logo = ""; keep = false; $("#br-img", box).src = "/static/icon.svg"; $("#br-rm", box).hidden = true; };
  $("#br-save", box).onclick = async (e) => {
    const r = await act(e.currentTarget, () => api("/api/brand", {body: {name: $("#br-name", box).value.trim(), logo: keep ? null : logo, keep_logo: keep}}), t("br.saved"));
    if (!r) return;
    applyBrand(r);
    startShell().then(() => go("#/settings/interface"));
  };
}

// ------------------------------------------------------------------ kirish
async function boot() {
  applyTheme();
  setLang(S.lang);
  let st;
  try { st = await api("/api/auth/state"); } catch (e) { $("#app").innerHTML = `<div class="auth"><div class="card">${esc(errText(e))}</div></div>`; return; }
  S.templates = st.templates || [];
  S.locked = st.locked || null;
  applyBrand(st.brand);
  if (!st.user) { S.setup = st.setup; return renderAuth(); }
  S.user = st.user;
  if (st.user.lang && !localStorage.getItem("hr.lang")) setLang(st.user.lang);
  await startShell();
}
function langSwitch() {
  return `<div class="langs">${["uz", "uz_cyrl", "ru", "en"].map((l) => `<button type="button" data-lang="${l}" class="${S.lang === l ? "on" : ""}">${t("lang." + l)}</button>`).join("")}</div>`;
}
function bindLang(root, rerender) { $$("[data-lang]", root).forEach((b) => b.onclick = () => { setLang(b.dataset.lang); rerender(); }); }
function renderAuth() {
  stopTimers();
  const setup = S.setup;
  const tpl = S.templates || [];
  const lk = setup ? S.locked : null;     // 3.7.0: alohida dastur — agent paketdan keldi
  const head = lk ? t("auth.locked_title", {name: esc(lk.name || lk.role_title || "")}) : setup ? t("auth.setup_title") : t("auth.login_title");
  const sub = lk ? t("auth.locked_sub") : setup ? t("auth.setup_sub") : t("auth.login_sub");
  $("#app").innerHTML = `<div class="auth"><div class="card">
    <img src="${esc(brandLogo())}" width="44" height="44" alt="" class="auth-logo">
    <h1>${head}</h1>
    <div class="muted">${sub}</div>
    <form id="auth-f">
      ${setup && !lk ? `
        <label class="f">${t("auth.company")}<input class="input" name="company" required maxlength="120" placeholder="${t("auth.company_ph")}"></label>
        ${tpl.length ? `<label class="f">${t("auth.template")}<select class="input" name="template">${opt("", t("auth.template_none"))}${tpl.map((x) => opt(x, x)).join("")}</select></label>` : ""}` : ""}
      ${setup ? `<label class="f">${t("auth.name")}<input class="input" name="name" required maxlength="80"></label>` : ""}
      <label class="f">${t("auth.username")}<input class="input" name="username" required autocomplete="username" minlength="2" maxlength="40"></label>
      <label class="f">${t("auth.password")}${setup ? `<span class="hint">${t("auth.password_hint")}</span>` : ""}<input class="input" type="password" name="password" required autocomplete="${setup ? "new-password" : "current-password"}" minlength="${setup ? 6 : 1}"></label>
      <button class="btn primary" type="submit">${setup ? t("auth.create") : t("auth.enter")}</button>
      <div id="auth-err" class="notice bad hidden"></div>
    </form>
    ${setup && !lk ? `<div class="auth-imp"><span class="small faint">${t("auth.import_hint")}</span>
      <button type="button" class="btn sm" id="auth-imp">${ic15("dl")} ${t("auth.import")}</button><input type="file" id="auth-imp-f" accept=".hragent" hidden></div>` : ""}
    ${langSwitch()}</div></div>`;
  bindLang($("#app"), renderAuth);
  $("#auth-imp")?.addEventListener("click", () => $("#auth-imp-f").click());
  $("#auth-imp-f")?.addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const b = $("#auth-imp"); b.disabled = true; b.textContent = t("auth.importing");
    try {
      const r = await api("/api/auth/import", {raw: f, type: "application/octet-stream"});
      S.locked = r.locked; renderAuth();
    } catch (err) {
      const box = $("#auth-err"); box.textContent = errText(err); box.classList.remove("hidden");
      b.disabled = false; b.innerHTML = `${ic15("dl")} ${t("auth.import")}`;
    }
  });
  $("#auth-f").onsubmit = async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(e.target));
    const btn = $("button[type=submit]", e.target);
    btn.disabled = true;
    try {
      const r = setup ? await api("/api/auth/register", {body: {...fd, lang: S.lang}}) : await api("/api/auth/login", {body: fd});
      S.user = r.user;
      await startShell();
    } catch (err) {
      const box = $("#auth-err"); box.textContent = errText(err); box.classList.remove("hidden");
    } finally { btn.disabled = false; }
  };
}

// ------------------------------------------------------------------ qobiq
const PAGES = [
  ["home", "home", "nav.home"], ["chat", "chat", "nav.chat"], ["tasks", "tasks", "nav.tasks"], ["candidates", "people", "nav.candidates"], ["contacts", "user", "nav.contacts"], ["greet", "gift", "nav.greet"], ["inbox", "inbox", "nav.inbox"], ["calls", "phone", "nav.calls"],
  ["approvals", "check", "nav.approvals"], ["vacancies", "brief", "nav.vacancies"], ["roles", "grid", "nav.roles"], ["skills", "spark", "nav.skills"], ["settings", "gear", "nav.settings"], ["ustoz", "check", "nav.ustoz"], ["help", "book", "nav.help"],
];
// 3.3.0: bo'limlar guruhlangan — har guruhning o'z rangi (bosmaxona CMYK bo'yoqlari)
const NAV_GROUPS = [["ish", ["home", "chat", "tasks", "approvals"]], ["odam", ["candidates", "contacts", "greet", "inbox", "calls"]],
  ["sozla", ["vacancies", "roles", "skills", "settings"]], ["yordam", ["ustoz", "help"]]];
// 3.10.0: har agentga faqat o'z rollariga mos bo'limlar (HR'siz agentda nomzod/vakansiya/saralash yo'q)
const hrOn = () => S.me?.features?.hr !== false;
const greetOn = () => !S.me?.features || !!(S.me.features.greet || S.me.features.greet_orders);
const PAGE_ON = {candidates: hrOn, vacancies: hrOn, tasks: hrOn, greet: greetOn};
const pageOn = (id) => !PAGE_ON[id] || PAGE_ON[id]();
const secOf = (page) => (NAV_GROUPS.find((g) => g[1].includes(page)) || NAV_GROUPS[0])[0];
function navHtml() {
  const byId = Object.fromEntries(PAGES.map((p) => [p[0], p]));
  return NAV_GROUPS.map(([g, ids]) => {
    const items = ids.filter((id) => byId[id] && pageOn(id) && (id !== "ustoz" || isAdmin()) && (id !== "roles" || !S.locked)).map((id) => { const [, ic, k] = byId[id];
      return `<a href="#/${id}" data-page="${id}">${icon(ic)}<span>${t(k)}</span>${id === "approvals" ? '<b class="count hidden" id="appr-count"></b>' : ""}</a>`; }).join("");
    return `<div class="nav-g" data-sec="${g}"><div class="nav-gh">${t("navg." + g)}</div>${items}</div>`;
  }).join("");
}
async function startShell() {
  try { S.me = await api("/api/me"); } catch (e) {
    if (e.status === 409) { $("#app").innerHTML = `<div class="auth"><div class="card"><div class="notice bad">${t("err.no_workspace")}</div></div></div>`; return; }
    throw e;
  }
  S.hotkeys = mergeKeys(S.me.hotkeys);
  applyBrand(S.me.brand);
  $("#app").innerHTML = `<div class="shell">
    <aside class="side">
      <div class="brand"><img src="${esc(brandLogo())}" alt=""><div><b>${esc(brandName())}</b><span id="co-name">${esc(S.me.company)}</span></div></div>
      <div class="ag-switch" id="ag-switch"></div>
      <nav class="nav">${navHtml()}</nav>
      <div class="side-foot">
        <div class="status-line" id="st-ai"><i class="dot"></i><span></span></div>
        <div class="status-line" id="st-tg"><i class="dot"></i><span></span></div>
        <button class="btn sm" id="pause-btn"></button>
      </div>
    </aside>
    <section class="main">
      <i class="reg" aria-hidden="true"><b></b><b></b><b></b><b></b></i>
      <header class="top"><h1 id="page-title"></h1>
        <div class="cmd-hint" id="cmd-open">${icon("bolt").replace("<svg", '<svg width="16" height="16"')}<span class="grow">${t("cmd.hint")}</span><kbd>${keyLabel(S.hotkeys.cmd)}</kbd></div>
        <button class="btn ghost sm" id="help-btn" title="${t("keys.title")}">?</button>
      </header>
      <div class="content" id="content"></div>
    </section></div>`;
  $("#cmd-open").onclick = openCommand;
  $("#help-btn").onclick = showKeys;
  $("#pause-btn").onclick = togglePause;
  renderStatus();
  loadAgents();
  window.onhashchange = route;
  route();
  stopTimers();
  S.timers.push(setInterval(refreshStatus, 20000));
}
// 3.10.0: rol yoqilsa/o'chirilsa menyu darhol o'sha agentga moslashadi
async function refreshNav() {
  try { S.me = await api("/api/me"); } catch (e) { return; }
  const nav = $(".nav");
  if (!nav) return;
  nav.innerHTML = navHtml();
  $$(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.page === S.page));
  renderStatus();
}
function stopTimers() { S.timers.forEach(clearInterval); S.timers = []; if (S.chatTimer) clearInterval(S.chatTimer); }
async function refreshStatus() {
  try { S.me = await api("/api/me"); S.overview = await api("/api/overview"); renderStatus(); } catch (e) { /* jim */ }
}
function renderStatus() {
  const st = S.me?.status || {};
  const ai = $("#st-ai"), tg = $("#st-tg");
  if (!ai) return;
  const aiState = st.paused ? ["warn", t("status.ai_paused")] : st.ai ? ["ok", t("status.ai_on")] : ["bad", t("status.ai_off")];
  ai.querySelector(".dot").className = "dot " + aiState[0]; ai.querySelector("span").textContent = aiState[1];
  ai.title = st.paused ? t("status.paused_hint") : (st.ai_blocked || "");
  const pn = $("#pc-paused");   // 2.6.5: suhbatda pauza ochiq ko'rinadi
  if (pn) pn.classList.toggle("hidden", !st.paused);
  const tgMap = {on: ["ok", t("status.tg_on")], connecting: ["warn", t("status.tg_connecting")], error: ["bad", t("status.tg_error")], off: ["", t("status.tg_off")]};
  const tgs = tgMap[st.telegram] || tgMap.off;
  tg.querySelector(".dot").className = "dot " + tgs[0];
  tg.querySelector("span").textContent = tgs[1] + (st.telegram === "on" && st.telegram_me?.username ? ` · @${st.telegram_me.username}` : "");
  tg.title = st.telegram_error || "";
  const pb = $("#pause-btn");
  pb.innerHTML = `${icon(st.paused ? "play" : "pause").replace("<svg", '<svg width="14" height="14"')} ${st.paused ? t("status.resume") : t("status.pause")} <kbd>${keyLabel(S.hotkeys.pause)}</kbd>`;
  const n = S.overview?.kpi?.approvals || 0;
  const c = $("#appr-count");
  if (c) { c.textContent = n; c.classList.toggle("hidden", !n); }
}
async function togglePause() {
  const now = !!S.me?.status?.paused;
  const r = await act(null, () => api("/api/pause", {body: {value: !now}}));
  if (!r) return;
  S.me.status.paused = r.paused;
  renderStatus();
  toast(r.paused ? t("status.paused_toast") : t("status.resumed_toast"), r.paused ? "" : "ok");
}
function route() {
  const parts = (location.hash || "#/home").slice(2).split("/");
  const page = PAGES.some((p) => p[0] === parts[0]) && pageOn(parts[0]) ? parts[0] : "home";
  S.page = page; S.param = parts[1] || null;
  if (S.chatTimer) { clearInterval(S.chatTimer); S.chatTimer = null; }
  $$(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.page === page));
  document.documentElement.dataset.sec = secOf(page);
  $("#page-title").textContent = t("nav." + page);
  const content = $("#content");
  content.className = "content" + (page === "candidates" || page === "chat" || page === "contacts" ? " flush" : "");
  if (page !== "chat") recStop(false);
  ({home: pageHome, chat: pageChat, tasks: pageTasks, candidates: pageCandidates, inbox: pageInbox, calls: pageCalls, approvals: pageApprovals, vacancies: pageVacancies, roles: pageRoles, skills: pageSkills, settings: pageSettings, help: pageHelp, ustoz: pageUstoz, contacts: pageContacts, greet: pageGreet})[page]();
}
const go = (hash) => { if (location.hash === hash) route(); else location.hash = hash; };

// ------------------------------------------------------------------ 3.2.0: alohida agentlar
// Har bir agent — o'z Telegrami, kanallari, bazasi va chati. Tanlangan agent butun panelga tegishli.
const MOOD_COLOR = {quvnoq: "#f59e0b", samimiy: "#10b981", mehribon: "#ec4899", hazilkash: "#8b5cf6", xotirjam: "#06b6d4",
  juratli: "#ef4444", hayajonli: "#f97316", jiddiy: "#64748b", rasmiy: "#475569", jahldor: "#dc2626", xafa: "#6366f1", gamgin: "#94a3b8"};
const AGENT_HUES = [262, 199, 152, 24, 330, 45, 280, 170, 0, 215];
function agentHue(ws) { let h = 7; for (const ch of String(ws || "")) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return AGENT_HUES[h % AGENT_HUES.length]; }
function agentInitials(a) {
  const n = String(a.name || a.role_title || a.company || "A").trim();
  return n.split(/\s+/).map((w) => w[0] || "").slice(0, 2).join("").toUpperCase() || "A";
}
function agentAvatar(a, size = 34) {
  return `<span class="ag-av${a.gender === "m" ? " m" : ""}" data-av="${esc(a.workspace || "")}" style="--h:${agentHue(a.workspace)};--s:${size}px" aria-hidden="true">${esc(agentInitials(a))}</span>`;
}
const agentTitle = (a) => a.name || a.role_title || a.company || a.workspace;
const curAgent = () => S.agents?.agents?.find((a) => a.workspace === S.agents.active) || null;
async function loadAgents() {
  try { S.agents = await api(`/api/agents?lang=${S.lang}`); } catch (e) { S.agents = null; }
  renderAgentSwitch();
}
function renderAgentSwitch() {
  const box = $("#ag-switch");
  if (!box) return;
  const a = curAgent();
  if (!a) { box.innerHTML = ""; return; }
  document.documentElement.style.setProperty("--agent-h", agentHue(a.workspace));
  box.innerHTML = `<button class="ag-cur" id="ag-cur" aria-haspopup="menu" title="${esc(t("ag.switch"))}">${agentAvatar(a)}
    <span class="grow ag-txt"><b>${esc(agentTitle(a))}</b><small>${esc(a.role_title || t("ag.no_role"))}</small></span>
    <span class="ag-chev">▾</span></button>`;
  $("#ag-cur").onclick = openAgentMenu;
  hydrateAvatars(box);
}
function openAgentMenu() {
  const d = S.agents;
  if (!d) return;
  const rows = d.agents.map((a) => `<button class="ag-row${a.workspace === d.active ? " on" : ""}" data-ws="${esc(a.workspace)}">${agentAvatar(a, 40)}
      <span class="grow"><b>${esc(agentTitle(a))}</b><small>${esc(a.role_title || "")}${a.home ? ` · ${esc(t("ag.home"))}` : ""}</small>
      <small class="ag-tg ${a.telegram ? "ok" : ""}">${a.telegram ? `Telegram${a.tg_me?.username ? " · @" + esc(a.tg_me.username) : ""}` : esc(t("ag.tg_none"))}</small></span>
      ${isAdmin() && !d.locked ? `<span class="btn ghost sm" data-handover="${esc(a.workspace)}" title="${esc(t("ho.btn"))}">${icon("dl").replace("<svg", '<svg width="15" height="15"')}</span>` : ""}
      ${isAdmin() ? `<span class="btn ghost sm" data-edit="${esc(a.workspace)}" title="${esc(t("ag.edit"))}">${icon("sliders").replace("<svg", '<svg width="15" height="15"')}</span>` : ""}</button>`).join("");
  const add = (isAdmin() && !d.locked ? `<button class="btn" id="ag-usage">${ic15("people")} ${t("us.btn")}</button>` : "")
    + (isAdmin() && d.agents.length < d.max
      ? `<button class="btn primary" id="ag-new">${icon("plus").replace("<svg", '<svg width="15" height="15"')} ${t("ag.new")}</button>` : "");
  const m = modal(t("ag.title"), `<p class="small faint" style="margin-top:0">${t("ag.lead")}</p><div class="ag-list">${rows}</div>`, add, "ag-modal");
  hydrateAvatars(m);
  $$(".ag-row", m).forEach((b) => b.onclick = async (e) => {
    const ed = e.target.closest("[data-edit]");
    if (ed) { e.stopPropagation(); return agentForm(d.agents.find((a) => a.workspace === ed.dataset.edit)); }
    const ho = e.target.closest("[data-handover]");
    if (ho) { e.stopPropagation(); return handoverForm(ho.dataset.handover); }
    if (b.dataset.ws === d.active) return closeModal();
    const r = await act(null, () => api(`/api/agents/${encodeURIComponent(b.dataset.ws)}/activate?lang=${S.lang}`, {body: {}}));
    if (!r) return;
    S.agents = r; closeModal();
    toast(t("ag.switched", {name: agentTitle(curAgent() || {})}), "ok");
    startShell();
  });
  $("#ag-new", m)?.addEventListener("click", () => agentForm(null));
  $("#ag-usage", m)?.addEventListener("click", () => usageForm());
}
// ------------------------------------------------------------------ 3.8.0: berilgan dasturlar va hisobot boti
async function usageForm() {
  let r;
  try { r = await api("/api/usage"); } catch (e) { return toast(errText(e), "bad"); }
  const date = (iso) => { try { return new Date(iso).toLocaleString(S.lang === "en" ? "en-GB" : "ru-RU", {dateStyle: "short", timeStyle: "short"}); } catch { return iso || ""; } };
  const yes = (v) => v ? t("us.yes") : t("us.no");
  const rows = (r.log || []).map((x) => `<tr><td><b>${esc(x.name || "")}</b><br><small class="faint">${esc(x.role_title || "")}</small></td>
      <td>${esc(x.company || "")}</td><td>${esc(date(x.at))}</td><td>${yes(x.keys)} / ${yes(x.data)}</td>
      <td>${x.reports ? `<b class="us-ok">${t("us.yes")}</b>` : `<span class="faint">${t("us.no")}</span>`}</td><td class="faint">${esc(x.id || "")}</td></tr>`).join("");
  const table = rows
    ? `<div class="us-tbl"><table class="t"><thead><tr><th>${t("us.c_agent")}</th><th>${t("us.c_company")}</th><th>${t("us.c_when")}</th>
        <th>${t("us.c_keys_data")}</th><th>${t("us.c_reports")}</th><th>${t("us.c_id")}</th></tr></thead><tbody>${rows}</tbody></table></div>`
    : `<p class="faint">${t("us.empty")}</p>`;
  let bot;
  if (r.connected) {
    bot = `<div class="notice ok">${t("us.on", {bot: esc(r.username), owner: esc(r.owner)})}</div>
      <p class="small faint">${t("us.on_hint")}</p>
      <button type="button" class="btn sm ghost" id="us-off">${t("us.off")}</button>`;
  } else if (r.token_set) {
    bot = `<div class="notice warn">${t("us.need_start", {bot: esc(r.username)})}</div>
      <div class="row wrap"><a class="btn" href="https://t.me/${encodeURIComponent(r.username)}" target="_blank" rel="noopener">${ic15("send")} @${esc(r.username)}</a>
      <button type="button" class="btn primary" id="us-find">${t("us.check")}</button>
      <button type="button" class="btn ghost" id="us-off">${t("us.off")}</button></div>`;
  } else {
    bot = `<ol class="small us-steps"><li>${t("us.s1")}</li><li>${t("us.s2")}</li><li>${t("us.s3")}</li></ol>
      <div class="row"><input class="grow" id="us-token" placeholder="123456789:AA..." autocomplete="off" spellcheck="false">
      <button type="button" class="btn primary" id="us-set">${t("us.connect")}</button></div>`;
  }
  const body = `<p style="margin-top:0">${t("us.lead")}</p>
    <h4>${t("us.bot_title")}</h4>${bot}
    <h4 style="margin-top:18px">${t("us.list_title")}</h4>${table}
    <p class="small faint">${t("us.list_hint")}</p>`;
  const m = modal(t("us.title"), body, `<button class="btn" data-close>${t("common.close")}</button>`, "wide");
  const run = async (btn, fn) => {
    btn.disabled = true;
    try { await fn(); closeModal(); usageForm(); } catch (e) { toast(errText(e), "bad"); btn.disabled = false; }
  };
  $("#us-set", m)?.addEventListener("click", (e) => run(e.currentTarget, () => api("/api/usage/bot", {body: {token: $("#us-token", m).value.trim()}})));
  $("#us-find", m)?.addEventListener("click", (e) => run(e.currentTarget, async () => { await api("/api/usage/bot/find", {method: "POST"}); toast(t("us.linked"), "ok"); }));
  $("#us-off", m)?.addEventListener("click", (e) => { if (confirm(t("us.off_confirm"))) run(e.currentTarget, () => api("/api/usage/bot/off", {method: "POST"})); });
}
// ------------------------------------------------------------------ 3.7.0: agentni alohida dastur qilish
async function handoverForm(ws) {
  let r;
  try { r = await api(`/api/agents/${encodeURIComponent(ws)}/handover`); } catch (e) { return toast(errText(e), "bad"); }
  const miss = (r.missing || []).map((s) => `<li>${t("ust.s_" + s)}</li>`).join("");
  const warn = (r.warn || []).map((w) => `<li>${t("ho.w_" + w)}</li>`).join("");
  const body = `<p style="margin-top:0">${t("ho.lead", {name: esc(r.name)})}</p>
    ${miss ? `<div class="notice warn"><b>${t("ho.missing")}</b><ul>${miss}</ul><span class="small">${t("ho.missing_hint")}</span></div>` : `<div class="notice ok">${t("ho.ready")}</div>`}
    ${warn ? `<div class="notice"><b>${t("ho.again")}</b><ul>${warn}</ul></div>` : ""}
    <label class="row"><span class="switch"><input type="checkbox" id="ho-data"><span></span></span>${t("ho.data")}</label>
    <p class="small faint" style="margin:2px 0 12px">${t("ho.data_hint")}</p>
    <label class="row"><span class="switch"><input type="checkbox" id="ho-keys"><span></span></span>${t("ho.keys")}</label>
    <p class="small faint" style="margin:2px 0 12px">${t("ho.keys_hint")}</p>
    <p class="small faint">${t("ho.how")}</p>
    <div id="ho-out"></div>`;
  const m = modal(t("ho.title", {name: esc(r.name)}), body, `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="ho-go">${ic15("dl")} ${t("ho.go")}</button>`);
  $("#ho-go", m).onclick = async (e) => {
    const b = e.currentTarget;
    b.disabled = true; b.textContent = t("ho.building");
    try {
      const x = await api(`/api/agents/${encodeURIComponent(ws)}/handover`, {body: {data: $("#ho-data", m).checked, keys: $("#ho-keys", m).checked}});
      const mb = (x.size / 1048576).toFixed(1);
      $("#ho-out", m).innerHTML = `<div class="notice ok">${t("ho.done", {mb})}${x.setup ? "" : `<br>${t("ho.no_setup")}`}</div>
        ${x.reports ? `<p class="small faint">${t("ho.reports_on")}</p>` : `<div class="notice warn small">${t("ho.reports_off")}</div>`}
        <div class="row wrap"><a class="btn primary" href="/api/handover/file/${encodeURIComponent(x.file)}" download="${esc(x.file)}">${ic15("dl")} ${esc(x.file)}</a>
        <button type="button" class="btn" id="ho-open">${ic15("inbox")} ${t("ho.open")}</button></div>
        <p class="small faint" id="ho-path" style="margin:8px 0 0"></p>`;
      $("#ho-open", m).onclick = async () => {
        try { const o = await api(`/api/handover/open/${encodeURIComponent(x.file)}`, {method: "POST"}); $("#ho-path", m).textContent = t("ho.opened", {path: o.path}); }
        catch (err) { toast(errText(err), "bad"); }
      };
      b.remove();
    } catch (err) { toast(errText(err), "bad"); b.disabled = false; b.innerHTML = `${ic15("dl")} ${t("ho.go")}`; }
  };
}
function moodSliders(moods) {
  return `<div class="mood-grid">${(S.agents?.moods || []).map((k) => {
    const v = +(moods?.[k] || 0);
    const neg = (S.agents?.negative || []).includes(k);
    return `<label class="mood${neg ? " neg" : ""}" style="--c:${MOOD_COLOR[k] || "var(--accent)"}"><span class="mood-h"><b>${t("mood." + k)}</b><output>${v}%</output></span>
      <input type="range" min="0" max="100" step="5" value="${v}" data-mood="${k}" style="--v:${v}%"></label>`;
  }).join("")}</div><p class="small faint">${t("ag.mood_hint")}</p>`;
}
function agentForm(a, tab = "main") {
  const d = S.agents;
  const isNew = !a;
  const cur = a || {name: "", role: "", gender: "f", moods: {samimiy: 60, xotirjam: 40}, look: {}};
  const ws = cur.workspace || "yangi";
  const hue = agentHue(ws);
  const roles = d.roles.map((r) => `<option value="${esc(r.slug)}"${r.slug === cur.role ? " selected" : ""}>${esc(r.title)}</option>`).join("");
  const body = `<div class="ag-form2">
    <div class="ag-side">
      <div class="ag-stage" id="ag-stage">${agentOrb({...cur, workspace: ws})}</div>
      <p class="small faint ag-drag">${t("a3d.drag")}</p>
      <div class="ag-side-btns"><button type="button" class="btn sm" id="lk-talk">${ic15("play")} ${t("a3d.try")}</button>
        <button type="button" class="btn sm" id="lk-rand">${ic15("spark")} ${t("a3d.random")}</button>
        <button type="button" class="btn sm ghost" id="lk-reset">${ic15("refresh")} ${t("a3d.reset")}</button></div>
    </div>
    <div class="ag-main">
      <div class="ag-tabs" role="tablist"><button type="button" role="tab" data-agt="main">${t("a3d.tab_main")}</button><button type="button" role="tab" data-agt="look">${t("a3d.tab_look")}</button></div>
      <div class="ag-form" data-agp="main">
        <label class="f">${t("ag.f_name")}<input class="input" id="ag-name" maxlength="40" value="${esc(cur.name || "")}" placeholder="${esc(t("ag.f_name_ph"))}"></label>
        ${d.locked && !isNew ? `<div class="f">${t("ag.f_role")}<div class="input ag-role-fixed" id="ag-role-fixed">${esc((d.roles.find((r) => r.slug === cur.role) || {}).title || cur.role || "")}</div><span class="hint">${t("ag.role_locked")}</span></div>`
          : `<label class="f">${t("ag.f_role")}<select class="input" id="ag-role">${isNew ? `<option value="">${t("ag.f_role_pick")}</option>` : ""}${roles}</select></label>`}
        <div class="f">${t("ag.f_gender")}<div class="seg" id="ag-gender">
          <button type="button" data-g="f" class="${cur.gender !== "m" ? "on" : ""}">${t("ag.g_f")}</button>
          <button type="button" data-g="m" class="${cur.gender === "m" ? "on" : ""}">${t("ag.g_m")}</button></div></div>
        <div class="f">${t("ag.f_moods")}${moodSliders(cur.moods)}</div>
        ${isNew ? `<label class="f">${t("ag.f_company")}<input class="input" id="ag-company" maxlength="80" placeholder="${esc(t("ag.f_company_ph"))}"><span class="hint">${t("ag.f_company_hint")}</span></label>
        <label class="row gap small"><input type="checkbox" id="ag-copy"> ${t("ag.f_copy")}</label>
        <p class="small faint">${t("ag.new_hint")}</p>` : ""}</div>
      <div class="lk" data-agp="look" id="lk-box"><p class="small faint">${t("a3d.loading")}</p></div>
    </div></div>`;
  const del = !isNew && !a.home ? `<button class="btn bad" id="ag-del">${t("ag.delete")}</button><span class="grow"></span>` : "";
  const m = modal(isNew ? t("ag.new") : t("ag.edit_title", {name: esc(agentTitle(a))}), body,
    `${del}<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="ag-save">${isNew ? t("ag.create") : t("ag.save")}</button>`, "ag-modal ag-wide");
  let gender = cur.gender === "m" ? "m" : "f";
  const moodsNow = () => { const o = {}; $$("[data-mood]", m).forEach((r) => { if (+r.value) o[r.dataset.mood] = +r.value; }); return o; };
  // 3D ko'rinish: ochilgandagi holat «Asliga qaytarish» uchun saqlanadi
  let look = {...(cur.look || {})}, orig = null, prev = null, M = null, ed = null;
  const setLook = (L) => { look = L; prev?.setLook(L, moodsNow()); };
  const showTab = (x) => {
    $$("[data-agt]", m).forEach((b) => b.setAttribute("aria-selected", b.dataset.agt === x));
    $$("[data-agp]", m).forEach((p) => { p.hidden = p.dataset.agp !== x; });
  };
  $$("[data-agt]", m).forEach((b) => b.onclick = () => showTab(b.dataset.agt));
  showTab(tab);
  loadA3D().then((mod) => {
    if (!m.isConnected) return;
    M = mod;
    look = M.normLook(look, hue); orig = {...look, extras: [...look.extras]};
    const stage = $("#ag-stage", m);
    if (M.webglOk()) {
      prev = new M.Agent3D(stage, look, {hue, moods: cur.moods, modelUrl: isNew ? undefined : agentModelUrl(ws, look),
        still: matchMedia("(prefers-reduced-motion: reduce)").matches, onError: () => {}});
      if (prev.failed) prev = null; else { MODAL_3D.add(prev); stage.classList.add("on3d"); }
    }
    if (!prev) $("#lk-box", m).insertAdjacentHTML("afterbegin", `<p class="small faint">${t("a3d.nogl")}</p>`);
    ed = lookEditor(M, {ws, isNew, hue, box: $("#lk-box", m), getLook: () => look,
      setLook: (L) => { if (prev && L.model === "custom") prev.o.modelUrl = agentModelUrl(ws, L); setLook(L); }});
  }).catch(() => { const b = $("#lk-box", m); if (b) b.innerHTML = `<p class="small faint">${t("a3d.load_fail")}</p>`; });
  $("#lk-talk", m).onclick = () => {
    if (!prev) return;
    const t0 = performance.now();
    prev.setState("speak");
    const tick = () => {
      if (!prev?.alive) return;
      const k = (performance.now() - t0) / 1000;
      if (k > 3.2) { prev.setLevel(0); prev.setState("idle"); return; }
      prev.setLevel(Math.max(0, Math.sin(k * 13) * 0.45 + Math.sin(k * 5.3) * 0.3 + 0.2));
      requestAnimationFrame(tick);
    };
    tick();
  };
  $("#lk-rand", m).onclick = () => { if (!M) return; setLook({...M.randomLook(look), custom_v: look.custom_v}); ed?.redraw(); };
  $("#lk-reset", m).onclick = () => { if (!orig) return; setLook({...orig, extras: [...orig.extras]}); ed?.redraw(); };
  $$("#ag-gender button", m).forEach((b) => b.onclick = () => { gender = b.dataset.g; $$("#ag-gender button", m).forEach((x) => x.classList.toggle("on", x === b)); });
  $$("[data-mood]", m).forEach((r) => r.oninput = () => {
    r.style.setProperty("--v", r.value + "%"); r.closest(".mood").querySelector("output").textContent = r.value + "%";
    prev?.setMoods(moodsNow());
  });
  $("#ag-save", m).onclick = async (e) => {
    const payload = {name: $("#ag-name", m).value.trim(), role: $("#ag-role", m)?.value || "", gender, moods: moodsNow()};
    if (M) payload.look = look;
    if (isNew && !payload.role) { showTab("main"); return toast(t("ag.f_role_pick"), "bad"); }
    if (isNew) { payload.company = $("#ag-company", m).value.trim(); payload.copy_profile = $("#ag-copy", m).checked; }
    if (!isNew && (!payload.role || payload.role === a.role)) delete payload.role;
    const r = await act(e.currentTarget, () => isNew
      ? api(`/api/agents?lang=${S.lang}`, {body: payload})
      : api(`/api/agents/${encodeURIComponent(a.workspace)}?lang=${S.lang}`, {method: "PUT", body: payload}));
    if (!r) return;
    S.agents = r; closeModal();
    toast(isNew ? t("ag.created") : t("ag.saved"), "ok");
    startShell();   // 3.10.0: rol o'zgarsa menyu ham yangilanadi
  };
  $("#ag-del", m)?.addEventListener("click", async () => {
    if (!await confirmBox(t("ag.delete_q", {name: esc(agentTitle(a))}), t("ag.delete"), true)) return;
    const r = await act(null, () => api(`/api/agents/${encodeURIComponent(a.workspace)}?lang=${S.lang}`, {method: "DELETE"}));
    if (!r) return;
    S.agents = r; toast(t("ag.deleted"), "ok"); startShell();
  });
}

// ------------------------------------------------------------------ 3.5.0: 3D agent ko'rinishi
// Odamga o'xshagan avatar yo'q: har bir agent — tanlanadigan va sozlanadigan 3D personaj (avatar3d.js, three.js oflayn).
// Modul faqat kerak bo'lganda yuklanadi; WebGL bo'lmasa — bosh harflar yozilgan rangli shar.
let A3D_P = null;
function loadA3D() {
  if (!A3D_P) {
    const v = (/[?&]v=([^&#]+)/.exec($('script[src*="/static/app.js"]')?.src || "") || [])[1];
    A3D_P = import(`/static/avatar3d.js${v ? "?v=" + v : ""}`).catch((e) => { A3D_P = null; throw e; });
  }
  return A3D_P;
}
const MODAL_3D = new Set();       // modal yopilganda WebGL konteksti bo'shatiladi
function agentModelUrl(ws, look) {
  return look?.model === "custom" && look.custom_v ? `/api/agents/${encodeURIComponent(ws)}/model?v=${look.custom_v}` : undefined;
}
function hydrateAvatars(root = document) {
  const spans = $$(".ag-av[data-av]:not([data-done])", root);
  if (!spans.length) return;
  spans.forEach((el) => { el.dataset.done = "1"; });
  loadA3D().then((m) => {
    if (!m.webglOk()) return;
    for (const el of spans) {
      const a = S.agents?.agents?.find((x) => x.workspace === el.dataset.av);
      if (!a) continue;
      const size = parseInt(el.style.getPropertyValue("--s"), 10) || 34;
      m.thumbnail(a.look || {}, {hue: agentHue(a.workspace), moods: a.moods, size: size <= 40 ? 64 : 128, modelUrl: agentModelUrl(a.workspace, a.look)})
        .then((url) => { if (el.isConnected) { el.innerHTML = `<img src="${url}" alt="">`; el.classList.add("is3d"); } })
        .catch(() => { /* bosh harflar qoladi */ });
    }
  }).catch(() => { /* bosh harflar qoladi */ });
}
function agentOrb(a) {
  return `<div class="a3d-orb" style="--h:${agentHue(a.workspace)}"><span>${esc(agentInitials(a))}</span></div>`;
}
// Jonli suhbatdagi agent: holat (tinglash/o'ylash/gapirish) va ovoz balandligi 3D modelga uzatiladi.
class LiveRig {
  constructor(el, a) {
    this.el = el; this.state = "idle"; this.av = null; this.dead = false;
    el.innerHTML = agentOrb(a);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    loadA3D().then((m) => {
      if (this.dead || !m.webglOk()) return;
      const look = a.look || {};
      const av = new m.Agent3D(el, look, {hue: agentHue(a.workspace), moods: a.moods, still, modelUrl: agentModelUrl(a.workspace, look), onError: () => {}});
      if (av.failed) return;
      this.av = av; el.classList.add("on3d"); av.setState(this.state);
    }).catch(() => { /* shar qoladi */ });
  }
  setState(s) { this.state = s; this.el.dataset.state = s; this.av?.setState(s); }
  setLevel(v) { v = Math.max(0, Math.min(1, +v || 0)); this.av?.setLevel(v); this.el.style.setProperty("--lv", v.toFixed(3)); }
  stop() { this.dead = true; this.av?.dispose(); this.av = null; }
}

// ---- ko'rinish muharriri (agent oynasidagi «3D ko'rinish» bo'limi)
const LK_TABS = ["model", "style", "colors", "face", "extras", "motion"];
const lkCap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
function lookEditor(m, ctx) {
  // ctx: {ws, isNew, box, stage, getLook, setLook(look, rebuild), preview()}
  const C = m.CATALOG, maxMb = S.agents?.looks?.max_model_mb || 25;
  let tab = "model";
  const thumbs = (root) => $$("img[data-th]", root).forEach((img) => {
    const look = JSON.parse(img.dataset.th);
    m.thumbnail(look, {hue: ctx.hue, size: 64}).then((u) => { if (img.isConnected) img.src = u; }).catch(() => {});
  });
  const card = (key, v, look, label, on) => `<button type="button" class="lk-card${on ? " on" : ""}" data-set="${key}" data-v="${v}" aria-pressed="${on}">
      <img data-th="${esc(JSON.stringify(look))}" alt="" width="64" height="64"><span>${esc(label)}</span></button>`;
  const chip = (key, v, label, on) => `<button type="button" class="lk-chip${on ? " on" : ""}" data-set="${key}" data-v="${v}" aria-pressed="${on}">${esc(label)}</button>`;
  const slider = (k, v) => `<label class="lk-sl"><span>${t("a3d.sl_" + k)}<output>${v}</output></span>
      <input type="range" min="0" max="100" step="1" value="${v}" data-sl="${k}" style="--v:${v}%"></label>`;
  const pane = () => {
    const L = ctx.getLook();
    if (tab === "model") {
      const cards = C.models.map((x) => card("model", x, {...L, model: x}, t("a3d.m_" + x), L.model === x)).join("");
      const has = +L.custom_v > 0;
      const custom = ctx.isNew
        ? `<div class="lk-card lk-custom off"><span class="lk-up">${ic15("file")}</span><span>${t("a3d.m_custom")}</span><small>${t("a3d.custom_new")}</small></div>`
        : `<div class="lk-card lk-custom${L.model === "custom" ? " on" : ""}">
            ${has ? `<button type="button" class="lk-use" data-set="model" data-v="custom">${ic15("file")}<span>${t("a3d.m_custom")}</span></button>` : `<span class="lk-up">${ic15("file")}</span><span>${t("a3d.m_custom")}</span>`}
            <label class="btn sm">${has ? t("a3d.replace") : t("a3d.upload")}<input type="file" accept=".glb,model/gltf-binary" id="lk-file" hidden></label>
            ${has ? `<button type="button" class="btn ghost sm" id="lk-rm">${t("a3d.remove")}</button>` : ""}</div>`;
      return `<div class="lk-grid">${cards}${custom}</div>${ctx.isNew ? "" : `<p class="small faint">${t("a3d.custom_hint", {mb: maxMb})}</p>`}`;
    }
    if (tab === "style") return `<div class="lk-grid">${C.styles.map((x) => card("style", x, {...L, style: x, model: L.model === "custom" ? "yadro" : L.model}, t("a3d.s_" + x), L.style === x)).join("")}</div>`;
    if (tab === "colors") {
      const pal = m.PALETTES.map((p, i) => {
        const on = p[0] === L.body && p[1] === L.accent && p[2] === L.glow;
        return `<button type="button" class="lk-pal${on ? " on" : ""}" data-pal="${i}" aria-pressed="${on}" title="${t("a3d.palette")} ${i + 1}">${p.map((c) => `<i style="background:${c}"></i>`).join("")}</button>`;
      }).join("");
      const ci = (k) => `<label class="lk-color"><input type="color" value="${L[k]}" data-color="${k}"><span>${t("a3d.c_" + k)}</span></label>`;
      return `<div class="lk-h">${t("a3d.palettes")}</div><div class="lk-pals">${pal}</div>
        <div class="lk-h">${t("a3d.own_colors")}</div><div class="lk-colors">${ci("body")}${ci("accent")}${ci("glow")}</div>`;
    }
    if (tab === "face") return `<div class="lk-h">${t("a3d.eyes")}</div><div class="lk-chips">${C.eyes.map((x) => chip("eyes", x, t("a3d.e_" + x), L.eyes === x)).join("")}</div>
        <div class="lk-h">${t("a3d.mouth")}</div><div class="lk-chips">${C.mouths.map((x) => chip("mouth", x, t("a3d.mo_" + x), L.mouth === x)).join("")}</div>
        ${slider("eye", L.eye)}`;
    if (tab === "extras") return `<p class="small faint" style="margin-top:0">${t("a3d.extras_hint", {n: C.maxExtras})}</p>
        <div class="lk-chips">${C.extras.map((x) => chip("extra", x, t("a3d.x_" + x), L.extras.includes(x))).join("")}</div>`;
    return `${["size", "round", "shine", "motion", "speed"].map((k) => slider(k, L[k])).join("")}
        <div class="lk-h">${t("a3d.bg")}</div><div class="lk-chips">${C.backgrounds.map((x) => chip("bg", x, t("a3d.bg_" + x), L.bg === x)).join("")}</div>`;
  };
  const presets = m.PRESETS.map((p) => {
    const look = m.presetLook(p, m.defaultLook(ctx.hue));
    return `<button type="button" class="lk-pre" data-pre="${p.id}" title="${esc(lkCap(p.id))}"><img data-th="${esc(JSON.stringify(look))}" alt="" width="64" height="64"><span>${esc(lkCap(p.id))}</span></button>`;
  }).join("");
  ctx.box.innerHTML = `<div class="lk-h">${t("a3d.presets")}</div><div class="lk-pres">${presets}</div>
    <div class="lk-tabs" role="tablist">${LK_TABS.map((x) => `<button type="button" role="tab" data-lt="${x}" aria-selected="${x === tab}">${t("a3d.t_" + x)}</button>`).join("")}</div>
    <div class="lk-pane" id="lk-pane"></div>`;
  thumbs(ctx.box);
  const paneEl = $("#lk-pane", ctx.box);
  const draw = () => { paneEl.innerHTML = pane(); thumbs(paneEl); bind(); };
  const set = (patch) => { ctx.setLook({...ctx.getLook(), ...patch}); draw(); };
  const bind = () => {
    $$("[data-set]", paneEl).forEach((b) => b.onclick = () => {
      const k = b.dataset.set, v = b.dataset.v;
      if (k !== "extra") return set({[k]: v});
      const ex = ctx.getLook().extras.slice(), i = ex.indexOf(v);
      if (i >= 0) ex.splice(i, 1);
      else { if (ex.length >= C.maxExtras) return toast(t("a3d.max_extra", {n: C.maxExtras}), "bad"); ex.push(v); }
      set({extras: ex});
    });
    $$("[data-pal]", paneEl).forEach((b) => b.onclick = () => { const [body, accent, glow] = m.PALETTES[+b.dataset.pal]; set({body, accent, glow}); });
    $$("[data-color]", paneEl).forEach((inp) => {
      inp.oninput = () => ctx.setLook({...ctx.getLook(), [inp.dataset.color]: inp.value});
      inp.onchange = () => draw();
    });
    $$("[data-sl]", paneEl).forEach((r) => r.oninput = () => {
      r.style.setProperty("--v", r.value + "%"); r.closest(".lk-sl").querySelector("output").textContent = r.value;
      ctx.setLook({...ctx.getLook(), [r.dataset.sl]: +r.value});
    });
    const file = $("#lk-file", paneEl);
    if (file) file.onchange = async () => {
      const f = file.files?.[0]; file.value = "";
      if (!f) return;
      if (f.size > maxMb * 1024 * 1024) return toast(t("err.too_big"), "bad");
      const r = await act(null, () => api(`/api/agents/${encodeURIComponent(ctx.ws)}/model?lang=${S.lang}`, {raw: f, type: "model/gltf-binary"}));
      if (!r) return;
      S.agents = r;
      const saved = r.agents.find((x) => x.workspace === ctx.ws)?.look || {};
      set({model: "custom", custom_v: +saved.custom_v || Math.floor(Date.now() / 1000)});
      toast(t("a3d.uploaded"), "ok");
    };
    const rm = $("#lk-rm", paneEl);
    if (rm) rm.onclick = async () => {
      const r = await act(rm, () => api(`/api/agents/${encodeURIComponent(ctx.ws)}/model?lang=${S.lang}`, {method: "DELETE"}));
      if (!r) return;
      S.agents = r;
      const L = ctx.getLook();
      set({model: L.model === "custom" ? "yadro" : L.model, custom_v: 0});
      toast(t("a3d.removed"), "ok");
    };
  };
  $$("[data-lt]", ctx.box).forEach((b) => b.onclick = () => {
    tab = b.dataset.lt;
    $$("[data-lt]", ctx.box).forEach((x) => x.setAttribute("aria-selected", x === b));
    draw();
  });
  $$("[data-pre]", ctx.box).forEach((b) => b.onclick = () => {
    const p = m.PRESETS.find((x) => x.id === b.dataset.pre);
    const L = ctx.getLook();
    ctx.setLook({...m.presetLook(p, L), custom_v: L.custom_v}); draw();
  });
  draw();
  return {redraw: draw};
}

// ------------------------------------------------------------------ 3.3.0: jonli ovozli suhbat
// Qo'l tegizmasdan: gapirasiz → jimlikdan so'ng yozuv yuboriladi → agent ovoz bilan javob beradi → yana tinglaydi.
// Agent gapirayotganda gap boshlasangiz, u to'xtaydi (navbatni olasiz). Xarajat — oddiy ovozli xabar bilan bir xil.
const LIVE = {on: false};
// 3.8.2: «Tugma bilan» rejimi — tugma bosib turilganda tinglaydi, qo'yib yuborilganda o'ylaydi va javob beradi.
const liveMode = () => localStorage.getItem("hr.live_mode") === "ptt";
const liveKey = () => localStorage.getItem("hr.live_key") || "0";
const liveKeyIs = (e) => (e.key.length === 1 ? e.key.toLowerCase() : e.key) === liveKey().toLowerCase();
const liveIdle = () => LIVE.ptt ? "hold" : (LIVE.muted ? "muted" : "listen");
function liveHold(down) {
  if (!LIVE.on || !LIVE.ptt) return;
  if (down) {
    if (LIVE.holding || LIVE.state === "think") return;
    LIVE.holding = true;
    if (LIVE.state === "speak") liveStopAudio();          // agent gapirayotgan bo'lsa — to'xtaydi, navbat sizda
    LIVE.rec = true; LIVE.chunks = LIVE.pre.slice(-3); LIVE.recMs = 0; LIVE.silMs = 0;
    $("#lv-mute", LIVE.root)?.classList.add("hold");
    liveSet("listen");
  } else {
    if (!LIVE.holding) return;
    LIVE.holding = false;
    $("#lv-mute", LIVE.root)?.classList.remove("hold");
    if (LIVE.rec) liveSend(); else liveSet(liveIdle());
  }
}
function liveModeSet(ptt) {
  localStorage.setItem("hr.live_mode", ptt ? "ptt" : "auto");
  if (!LIVE.on) return;
  LIVE.ptt = ptt; LIVE.holding = false;
  if (LIVE.rec) { LIVE.rec = false; LIVE.chunks = []; }
  const r = LIVE.root;
  $$("[data-lvm]", r).forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.lvm === "ptt") === ptt)));
  const mb = $("#lv-mute", r);
  mb.classList.remove("off", "hold"); mb.setAttribute("aria-pressed", "false");
  mb.title = t(ptt ? "lv.hold_btn" : "lv.mute");
  if (ptt) LIVE.muted = false;
  $("#lv-key", r).classList.toggle("hidden", !ptt);
  liveHint();
  if (LIVE.state !== "think" && LIVE.state !== "speak") liveSet(liveIdle());
}
function liveHint() {
  const h = $(".live-hint", LIVE.root); if (!h) return;
  h.textContent = LIVE.ptt ? t("lv.hint_ptt", {key: keyLabel(liveKey())})
    : t("lv.hint") + (S.hotkeys?.voice ? " " + t("lv.hint_key", {key: keyLabel(S.hotkeys.voice)}) : "");
  const kb = $("#lv-key", LIVE.root); if (kb) kb.textContent = t("lv.key", {key: keyLabel(liveKey())});
}
async function liveOpen() {
  if (LIVE.on) return;
  if (S.me?.status?.paused) return toast(t("err.chat_paused"), "bad");
  if (!navigator.mediaDevices?.getUserMedia || !window.isSecureContext) return toast(t("chat.mic_unavailable"), "bad");
  if (!S.agents) await loadAgents();
  const a = curAgent() || {workspace: S.me?.workspace || "a", name: S.me?.company || ""};
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true}}); }
  catch (e) { return toast(t(e && e.name === "NotFoundError" ? "chat.mic_none" : "chat.mic_denied"), "bad"); }
  recStop(false);
  clearTimeout(PTT.timer); Object.assign(PTT, {key: null, timer: null, started: false, released: true});
  const root = document.createElement("div");
  root.className = "live";
  root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.setAttribute("aria-label", t("lv.title"));
  root.innerHTML = `<div class="live-card">
      <div class="live-top"><div><b>${esc(agentTitle(a))}</b><small>${esc(a.role_title || "")}</small></div>
        <span class="live-top-b">${isAdmin() && S.agents?.agents?.some((x) => x.workspace === a.workspace) ? `<button class="btn ghost sm" id="lv-look" title="${t("a3d.edit")}">${icon("sliders")}</button>` : ""}
        <button class="btn ghost sm" id="lv-x" title="${t("lv.end")}">${icon("x")}</button></span></div>
      <div class="live-stage"><div class="a3d-live" id="lv-av"></div></div>
      <div class="live-state" id="lv-state" aria-live="polite"></div>
      <div class="live-lines"><p class="me" id="lv-me"></p><p class="ag" id="lv-ag"></p></div>
      <div class="live-mode" role="group" aria-label="${t("lv.mode")}">
        <button class="btn sm" data-lvm="auto" aria-pressed="false">${t("lv.mode_auto")}</button>
        <button class="btn sm" data-lvm="ptt" aria-pressed="false">${t("lv.mode_ptt")}</button>
        <button class="btn ghost sm hidden" id="lv-key"></button>
      </div>
      <div class="live-ctl">
        <button class="live-btn" id="lv-mute" aria-pressed="false" title="${t("lv.mute")}">${icon("mic")}</button>
        <button class="live-btn end" id="lv-end">${icon("stop")}<span>${t("lv.end")}</span></button>
      </div>
      <p class="small faint live-hint"></p></div>`;
  document.body.append(root);
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  const outAn = ctx.createAnalyser(); outAn.fftSize = 512;
  Object.assign(LIVE, {on: true, root, stream, ctx, src, proc, outAn, rig: new LiveRig($("#lv-av", root), a), state: "", rec: false,
    chunks: [], pre: [], noise: 0.01, voiceMs: 0, silMs: 0, recMs: 0, audio: null, muted: false, busy: false, outBuf: new Uint8Array(256),
    ptt: false, holding: false, keyWait: false});
  proc.onaudioprocess = (e) => liveFrame(e.inputBuffer.getChannelData(0), e.inputBuffer.duration * 1000);
  src.connect(proc); proc.connect(ctx.destination);
  $("#lv-x", root).onclick = liveClose; $("#lv-end", root).onclick = liveClose;
  $("#lv-look", root)?.addEventListener("click", () => { liveClose(); agentForm(a, "look"); });
  const mb = $("#lv-mute", root);
  mb.addEventListener("pointerdown", (e) => { if (LIVE.ptt) { e.preventDefault(); mb.setPointerCapture?.(e.pointerId); liveHold(true); } });
  ["pointerup", "pointercancel"].forEach((ev) => mb.addEventListener(ev, () => { if (LIVE.ptt) liveHold(false); }));
  $$("[data-lvm]", root).forEach((b) => b.onclick = () => liveModeSet(b.dataset.lvm === "ptt"));
  $("#lv-key", root).onclick = (e) => { LIVE.keyWait = true; e.currentTarget.textContent = t("lv.key_wait"); };
  mb.onclick = (e) => {
    if (LIVE.ptt) return;
    LIVE.muted = !LIVE.muted; e.currentTarget.setAttribute("aria-pressed", LIVE.muted); e.currentTarget.classList.toggle("off", LIVE.muted);
    if (LIVE.muted && LIVE.rec) { LIVE.rec = false; LIVE.chunks = []; }
    liveSet(LIVE.state === "listen" || LIVE.state === "muted" ? (LIVE.muted ? "muted" : "listen") : LIVE.state);
  };
  root.addEventListener("keydown", (e) => { if (e.key === "Escape") liveClose(); });
  // probel fokusdagi «Tugatish» tugmasini bosib yubormasin: ovoz tugmasi faqat mikrofonni boshqaradi
  root.addEventListener("keyup", (e) => { if ((S.hotkeys?.voice || "").toLowerCase() === (e.key.length === 1 ? e.key.toLowerCase() : e.key) && !typing(e)) e.preventDefault(); });
  $("#lv-end", root).focus();
  liveModeSet(liveMode());
  liveSet(liveIdle());
  liveMeter();
}
function liveSet(s) {
  LIVE.state = s;
  LIVE.rig?.setState(s === "muted" || s === "hold" ? "idle" : s);
  const el = $("#lv-state", LIVE.root);
  if (el) el.textContent = t("lv.s_" + s, {key: keyLabel(liveKey())});
  LIVE.root?.setAttribute("data-state", s);
}
function liveFrame(buf, ms) {
  if (!LIVE.on) return;
  let sum = 0; for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  const rms = Math.sqrt(sum / buf.length);
  const speakingOut = LIVE.state === "speak";
  const thr = Math.max(speakingOut ? 0.05 : 0.018, LIVE.noise * (speakingOut ? 4.5 : 3));
  const loud = !LIVE.muted && rms > thr;
  if (!loud && !LIVE.rec) LIVE.noise = LIVE.noise * 0.97 + rms * 0.03;
  if (LIVE.ptt) {                                   // tugma rejimi: faqat bosib turilganda yoziladi
    if (LIVE.holding && LIVE.rec) {
      LIVE.chunks.push(new Float32Array(buf)); LIVE.recMs += ms;
      if (LIVE.recMs > REC_MAX_SEC * 1000) { LIVE.holding = false; $("#lv-mute", LIVE.root)?.classList.remove("hold"); liveSend(); }
    } else { LIVE.pre.push(new Float32Array(buf)); if (LIVE.pre.length > 8) LIVE.pre.shift(); }
    if (LIVE.state === "listen") LIVE.rig?.setLevel(rms * 4);
    return;
  }
  if (LIVE.state === "listen" || LIVE.state === "speak") {
    if (!LIVE.rec) {
      LIVE.pre.push(new Float32Array(buf)); if (LIVE.pre.length > 8) LIVE.pre.shift();   // ~0.35 s oldingi ovoz
      LIVE.voiceMs = loud ? LIVE.voiceMs + ms : 0;
      if (LIVE.voiceMs > (speakingOut ? 280 : 120)) {          // gap boshlandi (agent gapirayotgan bo'lsa — uni to'xtatamiz)
        if (speakingOut) liveStopAudio();
        LIVE.rec = true; LIVE.chunks = LIVE.pre.slice(); LIVE.recMs = 0; LIVE.silMs = 0;
        liveSet("listen");
      }
    } else {
      LIVE.chunks.push(new Float32Array(buf)); LIVE.recMs += ms;
      LIVE.silMs = loud ? 0 : LIVE.silMs + ms;
      if (LIVE.silMs > 950 || LIVE.recMs > REC_MAX_SEC * 1000) liveSend();
    }
  }
  if (LIVE.state === "listen") LIVE.rig?.setLevel(LIVE.rec ? rms * 4 : 0);
}
async function liveSend() {
  const chunks = LIVE.chunks; LIVE.rec = false; LIVE.chunks = [];
  const secs = LIVE.recMs / 1000;
  if (secs < (LIVE.ptt ? 0.4 : 0.7)) { if (LIVE.ptt) liveSet(liveIdle()); return; }
  liveSet("think");
  let r;
  try { r = await api("/api/chat/voice?live=1", {raw: wavBlob(chunks, LIVE.ctx.sampleRate, 16000), type: "audio/wav"}); }
  catch (e) {
    if (!LIVE.on) return;
    if (e.status !== 401) toast(errText(e), "bad");
    return liveSet(liveIdle());
  }
  if (!LIVE.on) return;
  $("#lv-me", LIVE.root).textContent = r.user?.text || "";
  $("#lv-ag", LIVE.root).textContent = r.agent?.text || "";
  CHAT.dirty = true;
  if (r.agent?.audio) livePlay(r.agent.audio, r.agent.text || "");
  else liveFake(r.agent?.text || "");
}
function livePlay(url, text) {
  const au = new Audio(url);
  au.crossOrigin = "same-origin";
  LIVE.audio = au;
  try { const s = LIVE.ctx.createMediaElementSource(au); s.connect(LIVE.outAn); LIVE.outAn.connect(LIVE.ctx.destination); } catch (e) { /* jim */ }
  au.onended = () => { if (LIVE.audio === au) { LIVE.audio = null; liveSet(liveIdle()); } };
  au.onerror = () => { if (LIVE.audio === au) { LIVE.audio = null; liveFake(text); } };
  liveSet("speak");
  au.play().catch(() => liveFake(text));
}
function liveFake(text) {         // ovoz bo'lmasa: matn ko'rsatiladi, avatar o'qish vaqtida «gapiradi»
  liveSet("speak");
  const ms = Math.min(12000, 1200 + String(text).length * 55);
  LIVE.fake = setTimeout(() => { LIVE.fake = null; if (LIVE.on && LIVE.state === "speak") liveSet(liveIdle()); }, ms);
}
function liveStopAudio() {
  if (LIVE.audio) { const a = LIVE.audio; LIVE.audio = null; a.pause(); }
  if (LIVE.fake) { clearTimeout(LIVE.fake); LIVE.fake = null; }
}
function liveMeter() {
  if (!LIVE.on) return;
  if (LIVE.state === "speak") {
    if (LIVE.audio) {
      LIVE.outAn.getByteTimeDomainData(LIVE.outBuf);
      let s = 0; for (const v of LIVE.outBuf) { const x = (v - 128) / 128; s += x * x; }
      LIVE.rig.setLevel(Math.sqrt(s / LIVE.outBuf.length) * 2.2);
    } else LIVE.rig.setLevel(0.15 + Math.abs(Math.sin(performance.now() / 95)) * 0.25);
  }
  requestAnimationFrame(liveMeter);
}
function liveClose() {
  if (!LIVE.on) return;
  LIVE.on = false;
  liveStopAudio();
  LIVE.rig?.stop();
  try { LIVE.proc.disconnect(); LIVE.src.disconnect(); } catch (e) { /* jim */ }
  LIVE.stream?.getTracks().forEach((x) => x.stop());
  LIVE.ctx?.close();
  LIVE.root?.remove();
  if (S.page === "chat" && CHAT.dirty) { CHAT.dirty = false; route(); }
}

// ------------------------------------------------------------------ 3.3.0: bosh sahifadagi jamoa
function teamStrip() {
  const d = S.agents;
  if (!d || !d.agents?.length) return "";
  const top = (moods) => Object.entries(moods || {}).sort((x, y) => y[1] - x[1]).slice(0, 2)
    .map(([k, v]) => `<span class="tm-mood" style="--c:${MOOD_COLOR[k] || "var(--accent)"}">${t("mood." + k)} ${v}%</span>`).join("");
  const cards = d.agents.map((a) => `<article class="tm${a.workspace === d.active ? " on" : ""}" data-ws="${esc(a.workspace)}" style="--h:${agentHue(a.workspace)}">
      ${agentAvatar(a, 52)}
      <div class="tm-b"><b>${esc(agentTitle(a))}</b><span class="faint small">${esc(a.role_title || "")}</span>
        <div class="tm-tags"><span class="tm-tg ${a.telegram ? "ok" : ""}">${a.telegram ? "Telegram" + (a.tg_me?.username ? " @" + esc(a.tg_me.username) : "") : esc(t("ag.tg_none"))}</span>${top(a.moods)}</div></div>
      <div class="tm-act"><button class="btn sm" data-tm="chat">${ic15("chat")} ${t("tm.chat")}</button><button class="btn sm primary" data-tm="live">${ic15("mic")} ${t("tm.live")}</button></div>
    </article>`).join("");
  const add = isAdmin() && d.agents.length < d.max ? `<button class="tm tm-add" id="tm-add">${icon("plus")}<span>${t("ag.new")}</span></button>` : "";
  return `<section class="team"><div class="team-h"><h2>${t("tm.title")}</h2><span class="faint small">${t("tm.sub")}</span></div><div class="team-grid">${cards}${add}</div></section>`;
}
function bindTeam(root) {
  hydrateAvatars(root);
  $$(".tm[data-ws]", root).forEach((card) => $$("[data-tm]", card).forEach((b) => b.onclick = async () => {
    const ws = card.dataset.ws;
    if (ws !== S.agents.active) {
      const r = await act(b, () => api(`/api/agents/${encodeURIComponent(ws)}/activate?lang=${S.lang}`, {body: {}}));
      if (!r) return;
      S.agents = r; await startShell();
    }
    if (b.dataset.tm === "chat") go("#/chat"); else liveOpen();
  }));
  $("#tm-add", root)?.addEventListener("click", () => agentForm(null));
}

// ------------------------------------------------------------------ tugmalar
// voice va cmd bitta tugmada bo'lishi mumkin (standart — Probel): bosib turish = ovozli xabar, qisqa bosish = buyruq qatori
const DEFAULT_KEYS = {voice: " ", cmd: " ", chat: "c", acts: "b", vo: "v", pause: "0", shortlist: "1", invite: "2", reject: "3",
  next: "j", prev: "k", search: "/", help: "?"};
const KEY_ACTIONS = ["voice", "cmd", "chat", "acts", "vo", "pause", "shortlist", "invite", "reject", "next", "prev", "search", "help"];
const SHARED_KEYS = [["voice", "cmd"]];   // bir tugmada birga ishlay oladigan juftlar
const HOLD_MS = 250;                       // shundan uzoq bosib turilsa — ovoz yozish boshlanadi
const PTT = {key: null, timer: null, started: false, released: false, fromInput: false};
function pttDown(e, fromInput) {
  if (e.repeat || PTT.key) return;
  PTT.key = e.key; PTT.started = false; PTT.released = false; PTT.fromInput = fromInput;
  PTT.timer = setTimeout(pttBegin, HOLD_MS);
}
async function pttBegin() {
  PTT.timer = null;
  if (!PTT.key || PTT.released) return;
  PTT.started = true;
  if (CHAT.busy) { toast(t("act.wait")); return; }
  if (S.page !== "chat") { go("#/chat"); await new Promise((r) => setTimeout(r, 200)); }
  actClose();
  await recStart();
  if (PTT.released && CHAT.rec) recStop(true);   // tugma ruxsatdan oldin qo'yib yuborilgan bo'lsa ham yuboriladi
  if (!PTT.key) return;
  const h = $("#pc-rec .muted"); if (h && CHAT.rec) h.textContent = t("chat.recording_hold");
}
function pttUp() {
  if (!PTT.key) return false;
  const tap = !PTT.started;
  clearTimeout(PTT.timer); PTT.timer = null;
  PTT.released = true; PTT.key = null;
  if (!tap) { if (CHAT.rec) recStop(true); return true; }
  if (PTT.fromInput) return true;
  if ((S.hotkeys.cmd || "") === (S.hotkeys.voice || "")) openCommand();
  else if (CHAT.rec) recStop(true);                 // alohida ovoz tugmasi: qisqa bosish — yozishni boshlash / yuborish
  else { if (S.page !== "chat") go("#/chat"); setTimeout(recStart, S.page === "chat" ? 0 : 200); }
  return true;
}
window.addEventListener("blur", () => { if (PTT.key) pttUp(); if (LIVE.holding) liveHold(false); });
document.addEventListener("keyup", (e) => {
  if (LIVE.on && LIVE.ptt && LIVE.holding && liveKeyIs(e)) { e.preventDefault(); liveHold(false); return; }
  if (PTT.key && e.key.toLowerCase() === PTT.key.toLowerCase()) { e.preventDefault(); pttUp(); }
});
// Saqlangan tugmalar + yangi standartlar; foydalanuvchi o'zi band qilgan tugma yangi amalga berilmaydi
function mergeKeys(saved) {
  const own = {...(saved || {})}, out = {...DEFAULT_KEYS, ...own};
  const used = new Set(Object.entries(own).map(([, v]) => (v || "").toLowerCase()));
  for (const a of Object.keys(DEFAULT_KEYS)) {
    if (a in own) continue;
    const k = DEFAULT_KEYS[a];
    const pair = SHARED_KEYS.find((p) => p.includes(a));
    const partner = pair && pair.find((x) => x !== a);
    if (used.has(k) && !(partner && (own[partner] ?? DEFAULT_KEYS[partner]) === k)) out[a] = "";
  }
  return out;
}
function keyLabel(k) { return k === " " ? t("keys.space") : (k || "").toUpperCase(); }
function typing(e) {
  const el = e.target;
  return el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (CHAT.rec) { PTT.key = null; clearTimeout(PTT.timer); recStop(false); e.preventDefault(); return; }
    if (modalOpen()) { closeModal(); e.preventDefault(); } return;
  }
  if (!S.user || !S.me || e.ctrlKey || e.metaKey || e.altKey) return;
  if (PTT.key && e.key.toLowerCase() === PTT.key.toLowerCase()) { e.preventDefault(); return; }   // bosib turilgan tugma takrori
  const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const H = S.hotkeys;
  const is = (a) => (H[a] || "").toLowerCase() === k;
  // 3.5.1: jonli suhbat ochiq bo'lsa panel tugmalari ishlamaydi — aks holda probel panelda ham ovoz yozib,
  // agent ikki joyda javob berardi. Ovoz tugmasi bu yerda faqat mikrofonni o'chiradi/yoqadi.
  if (LIVE.on) {
    if (LIVE.keyWait) {                               // gapirish tugmasini tanlash
      e.preventDefault(); LIVE.keyWait = false;
      if (e.key.length === 1 || /^F\d+$/.test(e.key)) localStorage.setItem("hr.live_key", e.key.length === 1 ? e.key.toLowerCase() : e.key);
      liveHint(); if (LIVE.state === "hold") liveSet("hold");
      return;
    }
    if (LIVE.ptt) { if (liveKeyIs(e) && !typing(e)) { e.preventDefault(); if (!e.repeat) liveHold(true); } return; }
    if (is("voice") && !typing(e)) { e.preventDefault(); if (!e.repeat) $("#lv-mute", LIVE.root)?.click(); }
    return;
  }
  // Suhbat maydoni bo'sh bo'lsa — ovoz tugmasini bosib turib gapirish mumkin (qisqa bosish hech narsa qilmaydi)
  if (typing(e)) {
    if (is("voice") && e.target.id === "pc-in" && !e.target.value && !e.isComposing) { e.preventDefault(); pttDown(e, true); }
    return;
  }
  if (modalOpen()) return;
  let done = true;
  if (is("voice")) pttDown(e, false);
  else if (is("cmd")) openCommand();
  else if (is("chat")) go("#/chat");
  else if (is("acts")) { if (S.page === "chat") { $("#pc-act")?.classList.contains("hidden") ? actOpen() : actClose(); } else { go("#/chat"); setTimeout(() => actOpen(), 150); } }
  else if (is("vo") && S.page === "chat") voSet(!CHAT.voiceNext);
  else if (is("help")) showKeys();
  else if (is("pause")) togglePause();
  else if (is("next") || k === "ArrowDown") moveSel(1);
  else if (is("prev") || k === "ArrowUp") moveSel(-1);
  else if (is("search")) { const s = $("#cand-q") || $("input[type=search]"); if (s) s.focus(); else done = false; }
  else if (k === "Enter" && S.page === "candidates" && S.sel) { S.dtab = "chat"; renderDetail(); }
  else if (is("shortlist")) hotAction("shortlist");
  else if (is("invite")) hotAction("invite");
  else if (is("reject")) hotAction("reject");
  else done = false;
  if (done) e.preventDefault();
});
function moveSel(d) {
  if (S.page === "candidates") {
    const list = filteredCands(); if (!list.length) return;
    let i = list.findIndex((c) => c.id === S.sel);
    i = Math.max(0, Math.min(list.length - 1, i + d));
    selectCand(list[i].id, true);
  } else if (S.page === "approvals" && S.approvals) {
    const n = S.approvals.leads.length; if (!n) return;
    S.leadSel = Math.max(0, Math.min(n - 1, S.leadSel + d));
    $$(".lead").forEach((el, i) => { el.classList.toggle("sel", i === S.leadSel); if (i === S.leadSel) el.scrollIntoView({block: "nearest"}); });
  }
}
function hotAction(a) {
  if (S.page === "candidates" && S.sel) {
    if (a === "shortlist") return setStage(S.sel, "shortlisted");
    if (a === "invite") return inviteModal(S.sel);
    if (a === "reject") return rejectModal(S.sel);
  }
  if (S.page === "approvals" && S.approvals?.leads.length) {
    const lead = S.approvals.leads[S.leadSel];
    if (lead && a === "shortlist") return leadAction(lead.id, "approve");
    if (lead && a === "reject") return leadAction(lead.id, "skip");
  }
}
function showKeys() {
  const same = (S.hotkeys.cmd || "") === (S.hotkeys.voice || "");
  const rows = [["voice", same ? "keys.voice_hold" : "keys.voice"], ["cmd", same ? "keys.cmd_tap" : "keys.cmd"], ["chat", "keys.chat"],
    ["acts", "keys.acts"], ["vo", "keys.vo"], ["pause", "keys.pause"], ["shortlist", "keys.shortlist"], ["invite", "keys.invite"],
    ["reject", "keys.reject"], ["next", "keys.next"], ["prev", "keys.prev"], ["search", "keys.search"], ["help", "keys.help"]];
  modal(t("keys.title"), `<div class="keys">${rows.filter(([a]) => S.hotkeys[a]).map(([a, k]) => `<kbd>${keyLabel(S.hotkeys[a])}</kbd><span>${t(k)}</span>`).join("")}
    <kbd>Enter</kbd><span>${t("keys.enter")}</span><kbd>Esc</kbd><span>${t("keys.esc")} · ${t("keys.esc_rec")}</span></div>
    <div class="faint small">${t("keys.custom")}</div>`);
}

// ------------------------------------------------------------------ buyruq qatori
function commandOptions() {
  return [
    ...PAGES.map(([id, , k]) => ({label: t("cmd.go", {page: t(k)}), run: () => go("#/" + id)})),
    {label: t("cmd.new_task"), run: () => { go("#/tasks"); setTimeout(taskModal, 50); }},
    {label: t("cmd.new_vacancy"), run: () => { go("#/vacancies"); setTimeout(vacancyModal, 50); }},
    {label: S.me?.status?.paused ? t("status.resume") : t("status.pause"), run: togglePause},
    {label: t("cmd.export"), run: () => { location.href = "/api/export/xlsx"; }},
    {label: t("cmd.theme"), run: () => { setTheme(document.documentElement.classList.contains("dark") ? "light" : "dark"); }},
    {label: t("cmd.keys"), run: showKeys},
    {label: t("cmd.logout"), run: logout},
    ...ACTIONS.map((a) => ({label: t("act." + a.id), run: () => { go("#/chat"); setTimeout(() => actOpen(a.id), 120); }})),
  ];
}
function openCommand() {
  const m = modal("", `<input id="cmd-in" autocomplete="off" placeholder="${t("cmd.placeholder")}"><div class="opts" id="cmd-opts"></div><div class="answer hidden" id="cmd-ans"></div>`, "", "cmd");
  $(".modal-h", m).remove();
  $(".modal-b", m).style.padding = "0"; $(".modal-b", m).style.gap = "0";
  const inp = $("#cmd-in", m);
  let sel = 0, shown = [];
  const draw = () => {
    const q = inp.value.trim().toLowerCase();
    shown = commandOptions().filter((o) => !q || o.label.toLowerCase().includes(q)).slice(0, 8);
    if (q) shown.push({label: t("cmd.ask", {q: inp.value.trim()}), agent: true});
    sel = Math.min(sel, Math.max(0, shown.length - 1));
    $("#cmd-opts", m).innerHTML = shown.map((o, i) => `<div class="opt ${i === sel ? "on" : ""}" data-i="${i}">${o.agent ? icon("bolt").replace("<svg", '<svg width="16" height="16"') : ""}<span class="grow ellipsis">${esc(o.label)}</span>${i === sel ? '<span class="faint small">Enter</span>' : ""}</div>`).join("") ||
      `<div class="faint small" style="padding:10px 12px">${t("cmd.examples")}</div>`;
    $$(".opt", m).forEach((el) => el.onclick = () => { sel = +el.dataset.i; run(); });
  };
  const run = async () => {
    const o = shown[sel]; if (!o) return;
    if (!o.agent) { closeModal(); return o.run(); }
    const ans = $("#cmd-ans", m);
    ans.classList.remove("hidden");
    ans.innerHTML = `<span class="muted"><i class="spin" style="display:inline-block;vertical-align:-2px"></i> ${t("cmd.thinking")}</span>`;
    try {
      const r = await api("/api/command", {body: {text: inp.value.trim()}});
      ans.innerHTML = (r.audio ? voicePlayer(r.audio, 3) : "") + mdLite(r.text) + (r.files.length ? `<div class="row wrap" style="margin-top:10px">${r.files.map((f) => `<a class="btn sm" href="${esc(f.url)}">${icon("dl").replace("<svg", '<svg width="14" height="14"')} ${esc(f.name)}</a>`).join("")}</div>` : "") +
        `<div style="margin-top:10px"><a href="#/chat" class="small" id="cmd-chat">${t("chat.open")}</a></div>`;
      $("#cmd-chat", m).onclick = () => closeModal();
      bindPlayers(ans); playIn(ans);
      inp.value = ""; draw();
      refreshStatus();
    } catch (e) { ans.innerHTML = `<span style="color:var(--bad)">${esc(errText(e))}</span>`; }
  };
  inp.oninput = () => { sel = 0; draw(); };
  inp.onkeydown = (e) => {
    if (e.key === "ArrowDown") { sel = Math.min(shown.length - 1, sel + 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
    else if (e.key === "Enter") { e.preventDefault(); if (e.ctrlKey && inp.value.trim()) sel = shown.length - 1; run(); }
  };
  draw();
}
async function logout() { await api("/api/auth/logout", {body: {}}).catch(() => {}); S.user = null; S.setup = false; renderAuth(); }
function applyTheme() { setTheme(localStorage.getItem("hr.theme") || "light", false); }
function setTheme(v, save = true) {
  const dark = v === "dark" || (v === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  if (save) localStorage.setItem("hr.theme", v);
}

// ------------------------------------------------------------------ agent bilan suhbat (matn + ovoz)
const CHAT = {msgs: [], mode: "mirror", busy: false, rec: null, voiceNext: false, cands: null};
const REC_MAX_SEC = 180;
function mdLite(s) { return nl2br(String(s ?? "").replace(/^[-*] /gm, "• ")).replace(/\*\*([^*\n]+?)\*\*/g, "<b>$1</b>"); }
// Ovozli xabar pleyeri (Telegramdagidek: tugma, to'lqin, vaqt) — brauzer pleyeri har oynada har xil ko'rinadi
function voicePlayer(src, seed = 1) {
  let x = (seed * 9301 + 49297) % 233280;
  const bars = Array.from({length: 36}, (_, i) => { x = (x * 9301 + 49297) % 233280; return 22 + Math.round((x / 233280) * 70 * (0.55 + 0.45 * Math.sin(i / 3.2 + seed))); });
  return `<div class="vplay"><button type="button" class="vp-btn" aria-label="${t("chat.listen")}">${icon("play")}</button>
    <div class="vp-wave">${bars.map((h) => `<i style="height:${Math.max(14, Math.min(100, h))}%"></i>`).join("")}</div>
    <span class="vp-t">0:00</span><audio preload="metadata" src="${esc(src)}"></audio></div>`;
}
const fmtSec = (s) => `${Math.floor(s / 60)}:${pad(Math.floor(s % 60))}`;
function bindPlayers(root) {
  $$(".vplay", root).forEach((p) => {
    if (p.dataset.ready) return; p.dataset.ready = "1";
    const a = $("audio", p), btn = $(".vp-btn", p), bars = $$(".vp-wave i", p), tl = $(".vp-t", p);
    const paint = () => {
      const d = a.duration && isFinite(a.duration) ? a.duration : 0;
      const k = d ? a.currentTime / d : 0;
      bars.forEach((b, i) => b.classList.toggle("on", i < Math.round(k * bars.length)));
      tl.textContent = fmtSec(a.paused && !a.currentTime ? d : a.currentTime);
    };
    a.onloadedmetadata = paint; a.ontimeupdate = paint;
    a.onplay = () => { $$(".vplay audio").forEach((o) => { if (o !== a) o.pause(); }); p.classList.add("on"); btn.innerHTML = icon("pause"); };
    a.onpause = () => { p.classList.toggle("on", false); btn.innerHTML = icon("play"); };
    a.onended = () => { a.currentTime = 0; paint(); };
    btn.onclick = () => a.paused ? a.play().catch(() => toast(t("chat.play_failed"), "bad")) : a.pause();
    $(".vp-wave", p).onclick = (e) => {
      if (!a.duration || !isFinite(a.duration)) return;
      const r = e.currentTarget.getBoundingClientRect();
      a.currentTime = a.duration * Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
      if (a.paused) a.play().catch(() => {});
    };
  });
}
function playIn(el) { const a = el && $(".vplay audio", el); if (a) a.play().catch(() => {}); }

// ------------------------------------------------------------------ buyruq tugmalari (suhbat sahifasi)
// Har bir agent amali — alohida tugma. Amal AI'siz, to'g'ridan-to'g'ri bajariladi; natija suhbatga yoziladi.
const ACT_GROUPS = ["rep", "cand", "call", "vac"];
const ACTIONS = [
  {id: "status", g: "rep", tool: "pipeline_overview", ic: "home"},
  {id: "voice_status", g: "rep", tool: "pipeline_overview", ic: "speaker", voice: true},
  {id: "shortlist", g: "rep", tool: "shortlist_report", ic: "check", f: ["vacancy", "top_n"]},
  {id: "tasks", g: "rep", tool: "list_hiring_tasks", ic: "tasks"},
  {id: "plans", g: "rep", tool: "list_plans", ic: "sliders"},
  {id: "excel", g: "rep", tool: "excel", ic: "dl"},
  {id: "msg", g: "cand", tool: "message_candidate", ic: "send", f: ["candidate", "text"], fixed: {voice: false}},
  {id: "voice_msg", g: "cand", tool: "message_candidate", ic: "mic", f: ["candidate", "text"], fixed: {voice: true}},
  {id: "form", g: "cand", tool: "send_form", ic: "file", f: ["candidate"]},
  {id: "invite", g: "cand", tool: "invite_to_interview", ic: "calendar", f: ["candidate", "when", "extra"]},
  {id: "stage", g: "cand", tool: "set_stage", ic: "tasks", f: ["candidate", "stage", "note"]},
  {id: "reeval", g: "cand", tool: "reevaluate", ic: "refresh", f: ["candidate"]},
  {id: "pause", g: "cand", tool: "set_ai_paused", ic: "pause", f: ["candidate"], fixed: {paused: true}},
  {id: "resume", g: "cand", tool: "set_ai_paused", ic: "play", f: ["candidate"], fixed: {paused: false}},
  {id: "reject", g: "cand", tool: "reject_candidate", ic: "ban", f: ["candidate"], danger: true},
  {id: "call", g: "call", tool: "schedule_call", ic: "phone", f: ["candidate", "when", "purpose"], fixed: {target: "candidate"}},
  {id: "call_me", g: "call", tool: "schedule_call", ic: "phone", f: ["when", "purpose"], fixed: {target: "owner"}},
  {id: "calls", g: "call", tool: "list_scheduled_calls", ic: "tasks"},
  {id: "call_cancel", g: "call", tool: "cancel_scheduled_call", ic: "x", f: ["call_id"]},
  {id: "post", g: "vac", tool: "vacancy_post", ic: "file", f: ["vacancy"]},
  {id: "task", g: "vac", tool: "create_hiring_task", ic: "plus", f: ["vacancy", "headcount", "deadline", "note"]},
  {id: "outreach", g: "vac", tool: "approve_outreach", ic: "check", f: ["vacancy_any", "limit"]},
];
const ACT_QUICK = ["status", "voice_status", "voice_msg", "shortlist", "call_me"];
const actDef = (id) => ACTIONS.find((a) => a.id === id);
if (!IC.calendar) IC.calendar = '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>';
// maydonlar: arg — serverga ketadigan nom; req — majburiy
const ACT_F = {
  candidate: {arg: "candidate_id", req: true}, text: {req: true}, when: {req: true}, purpose: {}, extra: {}, note: {},
  vacancy: {req: true}, vacancy_any: {arg: "vacancy"}, top_n: {num: true, def: 5}, limit: {num: true, def: 10},
  headcount: {num: true, def: 1, req: true}, deadline: {req: true}, stage: {req: true}, call_id: {num: true, req: true},
};
function voSet(on) {
  CHAT.voiceNext = !!on;
  const b = $("#pc-vo"); if (!b) return;
  b.classList.toggle("on", CHAT.voiceNext); b.setAttribute("aria-pressed", String(CHAT.voiceNext));
}
function voTake() { const v = CHAT.voiceNext; if (v) voSet(false); return v; }
function actClose() { const s = $("#pc-act"); if (!s) return; s.classList.add("hidden"); s.innerHTML = ""; $("#pc-cmds")?.setAttribute("aria-expanded", "false"); $("#pc-cmds")?.classList.remove("on"); }
function actOpen(id) {
  const s = $("#pc-act"); if (!s) return;
  if (CHAT.rec) recStop(false);
  s.classList.remove("hidden"); $("#pc-cmds")?.setAttribute("aria-expanded", "true"); $("#pc-cmds")?.classList.add("on");
  const a = id && actDef(id);
  if (!a) return actList(s);
  if (!a.f) { actClose(); return actRun(a, {}, t("act." + a.id)); }
  actForm(s, a);
}
function actList(s) {
  s.innerHTML = `<div class="pact-h"><b>${t("act.title")}</b><span class="faint small">${t("act.sub")}</span><span class="grow"></span>
      <button type="button" class="btn ghost sm" data-x aria-label="${t("common.close")}">${icon("x").replace("<svg", '<svg width="15" height="15"')}</button></div>
    ${ACT_GROUPS.map((g) => `<div class="pact-g">${t("act.g_" + g)}</div><div class="pact-grid">${ACTIONS.filter((a) => a.g === g).map((a) => `
      <button type="button" class="pact-t ${a.danger ? "danger" : ""}" data-act="${a.id}"><span class="pact-ic">${icon(a.ic)}</span>
        <span class="pact-tx"><b>${t("act." + a.id)}</b><span>${t("act." + a.id + "_d")}</span></span></button>`).join("")}</div>`).join("")}`;
  $("[data-x]", s).onclick = actClose;
  $$("[data-act]", s).forEach((b) => b.onclick = () => actOpen(b.dataset.act));
  $("[data-act]", s)?.focus();
}
function actControl(k, a) {
  const id = `pf-${k}`;
  if (k === "candidate") return `<input class="input" id="${id}" list="pf-cands" placeholder="${t("act.f_candidate_ph")}" autocomplete="off"><datalist id="pf-cands"></datalist>`;
  if (k === "text") return `<textarea class="input" id="${id}" rows="3" placeholder="${t(a.fixed?.voice ? "act.f_text_voice_ph" : "act.f_text_ph")}"></textarea>`;
  if (k === "vacancy" || k === "vacancy_any") {
    const vs = S.me?.vacancies || [];
    return `<select class="input" id="${id}">${k === "vacancy_any" ? opt("", t("act.f_all"), true) : ""}${vs.map((v, i) => opt(v.slug, v.title, k === "vacancy" && i === 0)).join("")}</select>`;
  }
  if (k === "stage") return `<select class="input" id="${id}">${(S.me?.stages || []).map((x) => opt(x, stageName(x), x === "interview")).join("")}</select>`;
  if (k === "deadline") return `<input class="input" id="${id}" type="date">`;
  if (ACT_F[k].num) return `<input class="input" id="${id}" type="number" min="1" max="100" ${ACT_F[k].def ? `value="${ACT_F[k].def}"` : ""}>`;
  return `<input class="input" id="${id}" placeholder="${esc(t("act.f_" + k + "_ph") === "act.f_" + k + "_ph" ? "" : t("act.f_" + k + "_ph"))}">`;
}
function actForm(s, a) {
  const wide = (k) => ["text", "purpose", "extra", "note"].includes(k);
  const sayVoice = !a.voice;
  s.innerHTML = `<div class="pact-h"><button type="button" class="btn ghost sm" data-back aria-label="${t("act.back")}">${icon("back").replace("<svg", '<svg width="15" height="15"')}</button>
      <span class="pact-ic sm ${a.danger ? "danger" : ""}">${icon(a.ic)}</span><b>${t("act." + a.id)}</b><span class="grow"></span>
      <button type="button" class="btn ghost sm" data-x aria-label="${t("common.close")}">${icon("x").replace("<svg", '<svg width="15" height="15"')}</button></div>
    <p class="pact-d">${t("act." + a.id + "_d")}</p>
    <div class="pact-form">${a.f.map((k) => `<label class="f ${wide(k) ? "wide" : ""}" for="pf-${k}">${t("act.f_" + k)}${actControl(k, a)}</label>`).join("")}</div>
    <div class="pact-foot">${sayVoice ? `<label class="pact-chk"><input type="checkbox" id="pf-say"> ${t("act.say")}</label>` : ""}<span class="grow"></span>
      <button type="button" class="btn" data-back>${t("common.cancel")}</button>
      <button type="button" class="btn ${a.danger ? "bad" : "primary"}" data-go>${t("act." + a.id + "_go")}</button></div>`;
  $$("[data-back]", s).forEach((b) => b.onclick = () => actList(s));
  $("[data-x]", s).onclick = actClose;
  if (a.f.includes("deadline")) { const d = new Date(Date.now() + 7 * 864e5); $("#pf-deadline", s).value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
  if (a.f.includes("candidate")) actCands(s);
  $$("input,select,textarea", s)[0]?.focus();
  s.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.target.tagName === "INPUT") && e.target.type !== "checkbox") { e.preventDefault(); $("[data-go]", s).click(); } };
  $("[data-go]", s).onclick = () => {
    const args = {...(a.fixed || {})}, parts = [];
    for (const k of a.f) {
      const el = $("#pf-" + k, s), raw = (el.value || "").trim(), spec = ACT_F[k];
      if (spec.req && !raw) { toast(t("act.need", {f: t("act.f_" + k)}), "bad"); el.focus(); return; }
      if (!raw) continue;
      if (k === "candidate") {
        const c = actFindCand(raw);
        if (!c) { toast(t("act.no_cand"), "bad"); el.focus(); return; }
        args.candidate_id = c.id; parts.push(`#${c.id} ${c.name}`);
      } else if (spec.num) {
        const n = parseInt(raw, 10);
        if (!(n > 0)) { toast(t("act.need", {f: t("act.f_" + k)}), "bad"); el.focus(); return; }
        args[spec.arg || k] = n; if (k === "call_id") parts.push(`#${n}`);
      } else {
        args[spec.arg || k] = raw;
        if (k === "vacancy" || k === "vacancy_any") parts.push(vacTitle(raw));
        else if (k === "stage") parts.push(stageName(raw));
        else if (k === "text") parts.push(`«${raw.length > 140 ? raw.slice(0, 140) + "…" : raw}»`);
        else if (k === "when" || k === "deadline") parts.push(raw);
      }
    }
    const say = !!$("#pf-say", s)?.checked;
    actClose();
    actRun(a, args, [t("act." + a.id), ...parts].join(" · "), say);
  };
}
async function actCands(s) {
  if (!CHAT.cands) { try { CHAT.cands = await api("/api/candidates"); } catch (e) { CHAT.cands = []; } }
  const dl = $("#pf-cands", s); if (!dl) return;
  dl.innerHTML = CHAT.cands.slice(0, 400).map((c) => `<option value="#${c.id} ${esc(c.name)}">${esc([vacTitle(c.vacancy), stageName(c.stage)].filter(Boolean).join(" · "))}</option>`).join("");
}
function actFindCand(raw) {
  const list = CHAT.cands || [];
  const m = /^#?(\d+)\b/.exec(raw);
  if (m) return list.find((c) => c.id === +m[1]) || {id: +m[1], name: ""};
  const q = raw.toLowerCase().replace(/^@/, "");
  const hits = list.filter((c) => [c.name, c.username, c.phone].some((x) => String(x || "").toLowerCase().replace(/^@/, "") === q));
  if (hits.length === 1) return hits[0];
  const part = list.filter((c) => String(c.name || "").toLowerCase().includes(q));
  return part.length === 1 ? part[0] : null;
}
async function actRun(a, args, label, say = false) {
  if (CHAT.busy) return toast(t("act.wait"));
  const voice = !!a.voice || say || voTake();
  try {
    await chatRun(`<div class="pmsg me sending"><div class="pmsg-b"><div class="pmsg-k">${icon("grid")}${t("act.btn")}</div><div class="pmsg-text">${mdLite(label)}</div></div></div>`,
      () => api("/api/chat/action", {body: {tool: a.tool, args, label, voice}}), "act.working");
    if (a.f && a.f.includes("candidate")) CHAT.cands = null;   // bosqich/holat o'zgargan bo'lishi mumkin
  } catch (e) { /* xato toast bilan ko'rsatildi */ }
}
async function pageChat() {
  const c = $("#content");
  c.innerHTML = `<div class="pchat">
    <div class="pchat-top">
      <span class="pchat-lbl">${icon("speaker")}${t("chat.voice_label")}</span>
      <div class="seg" id="pc-mode">${["mirror", "always", "never"].map((m) => `<button data-m="${m}">${t("voice.o_" + m)}</button>`).join("")}</div>
      <span class="grow"></span>
      <button class="btn sm primary pc-live" id="pc-live" title="${t("lv.title")}">${ic15("mic")} ${t("tm.live")}</button>
      <button class="btn ghost sm" id="pc-clear">${t("chat.clear")}</button>
    </div>
    <div class="pchat-log" id="pc-log"><div class="pchat-inner" id="pc-inner"><div class="muted" style="padding:24px"><i class="spin"></i></div></div></div>
    <form class="pchat-bar" id="pc-form" autocomplete="off">
      <div class="pact hidden" id="pc-act" role="dialog" aria-label="${t("act.title")}"></div>
      <div class="pact-chips" id="pc-chips">
        <button type="button" class="pact-chip all" data-open="1">${icon("grid")}<span>${t("act.all")}</span></button>
        ${ACT_QUICK.map((id) => { const a = actDef(id); return `<button type="button" class="pact-chip" data-act="${id}">${icon(a.ic)}<span>${t("act." + id)}</span></button>`; }).join("")}
      </div>
      <div class="pchat-paused${S.me?.status?.paused ? "" : " hidden"}" id="pc-paused" role="status">${icon("pause").replace("<svg", '<svg width="14" height="14"')}<span>${t("chat.paused_note")}</span><button type="button" class="btn sm" id="pc-resume">${t("status.resume")}</button></div>
      <div class="pchat-box">
        <button type="button" class="pc-mic" id="pc-cmds" title="${t("act.title")}" aria-label="${t("act.title")}" aria-expanded="false">${icon("grid")}</button>
        <button type="button" class="pc-mic" id="pc-mic" title="${t("chat.mic")}" aria-label="${t("chat.mic")}">${icon("mic")}</button>
        <textarea id="pc-in" rows="1" placeholder="${t("chat.placeholder")}"></textarea>
        <div class="pchat-rec hidden" id="pc-rec"><i class="rec-dot"></i><b id="pc-rec-t">0:00</b><span class="muted">${t("chat.recording")}</span><span class="grow"></span><button type="button" class="btn ghost sm" id="pc-rec-x">${t("common.cancel")}</button></div>
        <button type="button" class="pc-vo" id="pc-vo" aria-pressed="false" title="${t("act.vo_title")}">${icon("speaker")}<span>${t("act.vo")}</span></button>
        <button type="submit" class="pc-send" id="pc-send" title="${t("chat.send")}" aria-label="${t("chat.send")}">${icon("send")}</button>
      </div>
      <div class="pchat-hint faint">${esc(t("chat.keys", {v: keyLabel(S.hotkeys.voice), b: keyLabel(S.hotkeys.acts)}))}</div>
    </form>
  </div>`;
  const inp = $("#pc-in");
  const grow = () => { inp.style.height = "auto"; inp.style.height = Math.min(inp.scrollHeight, 180) + "px"; };
  inp.oninput = grow;
  inp.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#pc-form").requestSubmit(); } };
  $("#pc-form").onsubmit = (e) => {
    e.preventDefault();
    if (CHAT.rec) return recStop(true);
    const text = inp.value.trim(); if (!text || CHAT.busy) return;
    inp.value = ""; grow(); chatSend(text);
  };
  $("#pc-mic").onclick = () => CHAT.rec ? recStop(true) : recStart();
  $("#pc-cmds").onclick = () => $("#pc-act").classList.contains("hidden") ? actOpen() : actClose();
  $("#pc-chips").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.open) return actOpen();
    actOpen(b.dataset.act);
  };
  $("#pc-vo").onclick = () => voSet(!CHAT.voiceNext);
  voSet(CHAT.voiceNext);
  c.querySelector(".pchat").onkeydown = (e) => { if (e.key === "Escape" && !$("#pc-act").classList.contains("hidden")) { e.stopPropagation(); actClose(); $("#pc-in").focus(); } };
  $("#pc-rec-x").onclick = () => recStop(false);
  $("#pc-resume").onclick = () => togglePause();
  $("#pc-live").onclick = liveOpen;
  $("#pc-clear").onclick = async () => {
    if (!(await confirmBox(t("chat.clear_q"), t("chat.clear"), true))) return;
    if (await act(null, () => api("/api/chat", {method: "DELETE"}))) { CHAT.msgs = []; drawChat(); }
  };
  $$("#pc-mode button").forEach((b) => b.onclick = async () => {
    const r = await act(null, () => api("/api/chat/voice_mode", {body: {mode: b.dataset.m}}), t("common.saved"));
    if (r) { CHAT.mode = r.voice_mode; drawMode(); }
  });
  try {
    const r = await api("/api/chat");
    CHAT.msgs = r.messages; CHAT.mode = r.voice_mode;
  } catch (e) { if (e.status !== 401) toast(errText(e), "bad"); }
  if (S.page !== "chat") return;
  drawMode(); drawChat();
  inp.focus();
  // 3.1.0: Claude javoblari (va boshqa fon xabarlari) suhbatga sahifa ochiq turganda ham keladi
  if (S.chatTimer) clearInterval(S.chatTimer);
  S.chatTimer = setInterval(async () => {
    if (S.page !== "chat" || CHAT.busy || CHAT.rec) return;
    try {
      const r = await api("/api/chat");
      const last = (a) => (a.length ? a[a.length - 1].id : 0);
      if (S.page === "chat" && !CHAT.busy && last(r.messages) !== last(CHAT.msgs)) { CHAT.msgs = r.messages; drawChat(); }
    } catch (e) { /* tarmoq uzilishi — keyingi safar */ }
  }, 15000);
}
const HANDOFF_TARGETS = [["chatgpt", "ChatGPT"], ["claude", "Claude"], ["gemini", "Gemini"]];
function drawMode() { $$("#pc-mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === CHAT.mode)); }
function chatMsg(m) {
  const me = m.role === "user";
  const files = (m.files || []).length ? `<div class="pmsg-files">${m.files.map((f) => `<a class="btn sm" href="${esc(f.url)}">${icon("dl").replace("<svg", '<svg width="14" height="14"')} ${esc(f.name)}</a>`).join("")}</div>` : "";
  const audio = m.audio ? voicePlayer(m.audio, m.id) : "";
  const ho = (m.handoff || []).map((p) => `<div class="pmsg-ho"><div class="pmsg-ho-t">${ic15("send")}<b>${esc(p.title || "#" + p.id)}</b><span class="faint">${t("chat.ho_hint")}</span></div>
    <div class="row wrap">${HANDOFF_TARGETS.map(([id, name]) => `<button class="btn sm${id === "chatgpt" ? " primary" : ""}" data-cho="${id}" data-pid="${p.id}">${esc(t("chat.open_in", {name}))}</button>`).join("")}</div></div>`).join("");
  const tools = me ? "" : (m.audio ? "" : `<button class="pmsg-act" data-speak="${m.id}">${icon("speaker")}<span>${t("chat.listen")}</span></button>`) +
    (m.voice_error ? `<span class="pmsg-warn">${t("chat.voice_failed")}</span>` : "");
  return `<div class="pmsg ${me ? "me" : "ai"}" data-id="${m.id}">
    ${!me ? `<div class="pmsg-ava">${icon("bolt")}</div>` : ""}
    <div class="pmsg-b">
      ${me && m.spoke ? `<div class="pmsg-k">${icon("mic")}${t("chat.voice_msg")}</div>` : ""}
      ${me && m.action ? `<div class="pmsg-k">${icon("grid")}${t("act.btn")}</div>` : ""}
      ${audio}<div class="pmsg-text">${mdLite(m.text)}</div>${files}${ho}
      <div class="pmsg-foot"><span title="${esc(fmtFull(m.at))}">${fmtTime(m.at)}</span>${tools}</div>
    </div></div>`;
}
function chatEmpty() {
  const sugs = [t("chat.s1"), t("chat.s2"), t("chat.s3")];
  return `<div class="pchat-empty"><div class="pchat-mark">${icon("chat")}</div><h2>${t("chat.empty_title")}</h2>
    <p class="muted">${t("chat.empty_text")}</p>
    <div class="pchat-sugs">${sugs.map((s) => `<button class="pchat-sug" data-q="${esc(s)}">${esc(s)}</button>`).join("")}</div></div>`;
}
function drawChat() {
  const box = $("#pc-inner"); if (!box) return;
  box.innerHTML = CHAT.msgs.length ? CHAT.msgs.map(chatMsg).join("") : chatEmpty();
  bindChat(box); chatScroll();
}
function bindChat(root) {
  bindPlayers(root);
  $$("[data-q]", root).forEach((b) => b.onclick = () => chatSend(b.dataset.q));
  $$("[data-cho]", root).forEach((b) => b.onclick = (e) => handoffOpen(e.currentTarget, `/api/claude-prompts/${b.dataset.pid}/handoff`, b.dataset.cho));
  $$("[data-speak]", root).forEach((b) => b.onclick = async () => {
    const r = await act(b, () => api(`/api/chat/${b.dataset.speak}/speak`, {body: {}}));
    if (!r) return;
    const i = CHAT.msgs.findIndex((x) => x.id === r.id); if (i >= 0) CHAT.msgs[i] = r;
    const old = b.closest(".pmsg"); if (!old) return;
    old.outerHTML = chatMsg(r);
    const el = $(`.pmsg[data-id="${r.id}"]`); bindChat(el);
    playIn(el);
  });
}
function chatScroll() { const l = $("#pc-log"); if (l) l.scrollTop = l.scrollHeight; }
function chatPending(html) {
  const box = $("#pc-inner"); if (!box) return null;
  if (!CHAT.msgs.length) box.innerHTML = "";
  box.insertAdjacentHTML("beforeend", html); chatScroll();
  return box.lastElementChild;
}
async function chatRun(pendingHtml, call, waitKey) {
  CHAT.busy = true;
  $("#pc-send")?.setAttribute("disabled", "");
  const p1 = chatPending(pendingHtml);
  if (p1) bindPlayers(p1);
  const p2 = chatPending(`<div class="pmsg ai typing"><div class="pmsg-ava">${icon("bolt")}</div><div class="pmsg-b"><span class="dots"><i></i><i></i><i></i></span><span class="muted">${t(waitKey)}</span></div></div>`);
  try {
    const r = await call();
    if (S.page !== "chat") return;
    p1?.remove(); p2?.remove();
    CHAT.msgs.push(r.user, r.agent);
    const box = $("#pc-inner");
    box.insertAdjacentHTML("beforeend", chatMsg(r.user) + chatMsg(r.agent));
    const el = $(`.pmsg[data-id="${r.agent.id}"]`); bindChat(el); chatScroll();
    if (r.agent.audio) playIn(el);
    refreshStatus();
  } catch (e) {
    p1?.remove(); p2?.remove();
    if (!CHAT.msgs.length) drawChat();
    if (e.status !== 401) toast(errText(e), "bad");
    throw e;
  } finally { CHAT.busy = false; $("#pc-send")?.removeAttribute("disabled"); }
}
async function chatSend(text) {
  if (CHAT.busy || !text.trim()) return;
  try {
    await chatRun(`<div class="pmsg me sending"><div class="pmsg-b"><div class="pmsg-text">${mdLite(text)}</div></div></div>`,
      () => api("/api/chat", {body: {text, voice: voTake()}}), "chat.thinking");
  } catch (e) { const inp = $("#pc-in"); if (inp && !inp.value) inp.value = text; }
}
async function chatSendVoice(blob, secs) {
  if (CHAT.busy) return;
  const url = URL.createObjectURL(blob);
  try {
    await chatRun(`<div class="pmsg me sending"><div class="pmsg-b"><div class="pmsg-k">${icon("mic")}${t("chat.voice_msg")}</div>${voicePlayer(url, 7)}</div></div>`,
      () => api("/api/chat/voice", {raw: blob, type: "audio/wav"}), "chat.transcribing");
  } catch (e) { /* xato toast bilan ko'rsatildi */ }
}
async function recStart() {
  if (CHAT.busy || CHAT.rec || LIVE.on) return;   // 3.5.1: jonli suhbat paytida panel ovozi yozilmaydi
  if (S.me?.status?.paused) return toast(t("err.chat_paused"), "bad");   // 2.6.5: pauzada ovoz matnga o'girilmaydi
  if (!navigator.mediaDevices?.getUserMedia || !window.isSecureContext) return toast(t("chat.mic_unavailable"), "bad");
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true}}); }
  catch (e) { return toast(t(e && e.name === "NotFoundError" ? "chat.mic_none" : "chat.mic_denied"), "bad"); }
  if (S.page !== "chat") { stream.getTracks().forEach((x) => x.stop()); return; }
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
  src.connect(proc); proc.connect(ctx.destination);
  const t0 = Date.now();
  const tick = () => {
    const s = (Date.now() - t0) / 1000;
    const el = $("#pc-rec-t"); if (el) el.textContent = `${Math.floor(s / 60)}:${pad(Math.floor(s % 60))}`;
    if (s >= REC_MAX_SEC) recStop(true);
  };
  CHAT.rec = {stream, ctx, src, proc, chunks, t0, timer: setInterval(tick, 250)};
  recUi(true);
}
function recUi(on) {
  $("#pc-rec")?.classList.toggle("hidden", !on);
  $("#pc-in")?.classList.toggle("hidden", on);
  const mic = $("#pc-mic");
  if (mic) { mic.classList.toggle("on", on); mic.innerHTML = icon(on ? "stop" : "mic"); mic.title = t(on ? "chat.stop" : "chat.mic"); }
  if (!on) $("#pc-in")?.focus();
}
function recStop(send) {
  const r = CHAT.rec; if (!r) return;
  CHAT.rec = null;
  clearInterval(r.timer);
  try { r.proc.disconnect(); r.src.disconnect(); } catch (e) { /* jim */ }
  r.stream.getTracks().forEach((x) => x.stop());
  const rate = r.ctx.sampleRate; r.ctx.close();
  recUi(false);
  if (!send) return;
  const secs = (Date.now() - r.t0) / 1000;
  if (secs < 0.8) return toast(t("chat.too_short"));
  chatSendVoice(wavBlob(r.chunks, rate, 16000), secs);
}
function wavBlob(chunks, inRate, outRate) {
  const len = chunks.reduce((n, c) => n + c.length, 0);
  const all = new Float32Array(len); let off = 0;
  for (const c of chunks) { all.set(c, off); off += c.length; }
  const ratio = inRate / outRate, n = Math.floor(len / ratio);
  const buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, outRate, true);
  v.setUint32(28, outRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, "data"); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {          // oddiy o'rtacha bilan pasaytirish (16 kHz nutq uchun yetarli)
    const a = Math.floor(i * ratio), b = Math.min(len, Math.floor((i + 1) * ratio));
    let s = 0; for (let j = a; j < b; j++) s += all[j];
    const x = Math.max(-1, Math.min(1, s / Math.max(1, b - a)));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return new Blob([buf], {type: "audio/wav"});
}

// ------------------------------------------------------------------ bosh sahifa
const EVENT_KINDS = ["created", "stage", "evaluated", "eval_error", "ai_error", "ai_paused", "human_takeover", "max_turns", "vacancy",
  "lead", "lead_skipped", "lead_no_contact", "outreach", "outreach_error", "outreach_approved", "rejection_sent", "post_draft", "post_drafted", "post_sent", "post_failed", "task", "handoff", "config_applied", "ai_setup"];
function evLabel(kind) { const k = "ev." + kind; const s = t(k); return s === k ? kind : s; }
function evDetail(e) {   // "plan" yozuvi: "#3 waiting_owner" → "#3 Sizning qadamingiz kutilmoqda"
  const m = e.kind === "plan" && /^(#\d+) (\w+)$/.exec(e.detail || "");
  return m ? `${m[1]} ${t("plan.st_" + m[2])}` : e.detail;
}
async function pageHome() {
  const c = $("#content");
  c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let ov, feed, us = null;
  try { [ov, feed, us] = await Promise.all([api("/api/overview"), api("/api/activity?limit=25"), isAdmin() ? api("/api/ustoz").catch(() => null) : null]); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  S.overview = ov; renderStatus();
  if (S.page === "home" && usAutoOpen(us)) return;
  const k = ov.kpi;
  const steps = [
    [!!ov.status.ai, "s_ai", "#/settings/ai", t("home.s_ai_sub"), t("home.open_settings")],
    [ov.status.telegram === "on", "s_tg", "#/settings/telegram", ov.status.telegram === "error" ? t("home.tg_error") + " " + (ov.status.telegram_error || "") : t("home.s_tg_sub"), t("home.connect")],
    [!!ov.has_vacancies, "s_vac", "#/vacancies", t("home.s_vac_sub"), t("home.create_vacancy")],
  ].filter((x) => hrOn() || x[1] !== "s_vac");
  const pending = steps.filter((x) => !x[0]).length;
  const usBtn = us && !us.complete ? `<a class="btn sm" href="#/ustoz">${ic15("check")} ${t("ust.open_btn")} · ${us.done_count}/${us.total}</a>` : "";
  const setup = pending ? `<div class="card setup"><div class="card-h"><h2 class="grow">${t("home.setup")}</h2>${usBtn}<span class="small muted">${steps.length - pending}/${steps.length}</span></div>
    ${steps.map(([done, k, href, sub, btn], i) => `<div class="stp ${done ? "done" : (k === "s_tg" && ov.status.telegram === "error") ? "bad" : ""}"><span class="num">${done ? "✓" : i + 1}</span>
      <div><b>${t("home." + k)}</b>${done ? "" : `<div class="small muted">${esc(sub)}</div>`}</div>${done ? "" : `<a class="btn sm ${i === steps.findIndex((x) => !x[0]) ? "primary" : ""}" href="${href}">${btn}</a>`}</div>`).join("")}</div>` : "";
  const stage = (v, l, cls = "") => `<a href="#/candidates" class="${cls}"><div class="v">${v}</div><div class="l">${l}</div></a>`;
  const stale = ov.status.scheduler_ok === false ? `<div class="notice warn">${esc(t("home.sched_stale", {at: fmtFull(ov.status.scheduler_last)}))}</div>` : "";
  const usCard = !pending && usBtn && !us.dismissed ? `<div class="card setup"><div class="card-h"><div class="grow"><h2>${t("ust.home_title")}</h2><div class="sub">${t("ust.home_sub")}</div></div>${usBtn}</div></div>` : "";
  if (!S.agents) await loadAgents();
  c.innerHTML = `${teamStrip()}${stale}${setup}${usCard}
    <div class="top-row">
      ${hrOn() ? `<div class="card pipe">${stage(k.today, t("home.k_today"))}${stage(k.talking, t("home.k_talking"))}${stage(k.shortlisted, t("home.k_short"), "key")}${stage(k.interview, t("home.k_interview"))}${stage(k.hired, t("home.k_hired"))}</div>` : ""}
      <a class="need ${k.approvals ? "on" : ""}" href="#/approvals"><div class="v">${k.approvals}</div><div class="l">${k.approvals ? t("home.need") : t("home.need_none")}</div></a>
    </div>
    <div class="dash">
      ${hrOn() ? `<div class="col gap-lg">
        <div class="card"><div class="card-h"><h2 class="grow">${t("home.tasks")}</h2><button class="btn sm primary" id="h-new">${icon("plus").replace("<svg", '<svg width="14" height="14"')} ${t("task.new")}</button></div>
          ${ov.tasks.length ? ov.tasks.map(taskRow).join("") : `<div class="empty"><b>${t("task.empty")}</b>${t("task.empty_sub")}</div>`}</div>
        <div class="card"><div class="card-h"><h2 class="grow">${t("home.attention")}</h2><span class="faint small">${t("home.attention_sub")}</span></div>
          ${ov.attention.length ? ov.attention.map((r) => `<div class="att" data-cid="${r.id}">${avatar(r)}<div class="grow"><div style="font-weight:600">${esc(r.name)}</div><div class="small muted ellipsis">${esc(r.needs_human || "")}</div></div>${stageBadge(r.stage)}</div>`).join("")
            : `<div class="empty">${t("home.attention_empty")}</div>`}</div>
      </div>` : ""}
      <div class="col gap-lg">
        <div class="card"><div class="card-h"><h2 class="grow">${t("home.activity")}</h2></div>
          <div class="feed">${feed.length ? feed.map((e) => `<div class="it"><span class="when">${fmtTime(e.at)}</span><span class="grow">${e.name ? `<a href="#/candidates/${e.candidate_id}">${esc(e.name)}</a> · ` : ""}<span class="muted">${esc(evLabel(e.kind))}</span>${e.detail ? ` <span class="faint">${esc(evDetail(e).slice(0, 120))}</span>` : ""}</span></div>`).join("") : `<div class="empty">${t("home.activity_empty")}</div>`}</div></div>
        ${metricsCard(ov.metrics)}
        ${costCard(ov.cost)}
      </div>
    </div>`;
  const hn = $("#h-new");
  if (hn) hn.onclick = taskModal;
  bindTeam(c);
  $$(".att").forEach((el) => el.onclick = () => go("#/candidates/" + el.dataset.cid));
  bindTaskRows(c, pageHome);
}

// ------------------------------------------------------------------ topshiriqlar
function taskRow(tk) {
  const p = tk.progress;
  const barCls = p.ready ? "ok" : p.risk === "overdue" ? "bad" : p.risk === "risk" ? "warn" : "";
  const pri = {1: t("task.p_high"), 2: "", 3: t("task.p_low")}[tk.priority] || "";
  const closed = ["delivered", "cancelled"].includes(tk.status);
  return `<div class="task" data-tid="${tk.id}">
    <div class="grow"><div class="row"><b>${esc(tk.vacancy_title)}</b><span class="badge">${t("task.seats", {n: tk.headcount})}</span>${pri ? `<span class="badge warn">${pri}</span>` : ""}${tk.status === "delivered" ? `<span class="badge ok">${t("task.delivered")}</span>` : tk.status === "cancelled" ? `<span class="badge">${t("task.cancelled")}</span>` : riskBadge(p)}</div>
      <div class="meta" style="margin-top:4px"><span>${t("task.deadline")}: <b>${fmtDay(tk.deadline)}</b> · ${closed ? "" : daysLeft(p.days_left)}</span>
        <span>${t("task.shortlisted_of", {n: p.shortlisted, goal: p.goal})}</span><span>${t("task.in_work", {n: p.in_work})}</span>${tk.note ? `<span class="ellipsis" style="max-width:280px">“${esc(tk.note)}”</span>` : ""}</div></div>
    <div class="row">${closed ? "" : `
      <button class="btn sm" data-act="short">${t("task.view_short")}</button>
      <button class="btn sm ${p.ready ? "primary" : ""}" data-act="handoff">${t("task.handoff")}</button>
      <button class="btn sm ghost" data-act="menu" title="${t("common.more")}">⋯</button>`}</div>
    <div class="bar ${barCls}"><i style="width:${Math.max(2, p.percent)}%"></i></div></div>`;
}
function bindTaskRows(root, refresh) {
  $$(".task", root).forEach((el) => {
    const tid = +el.dataset.tid;
    $$("[data-act]", el).forEach((b) => b.onclick = async () => {
      const a = b.dataset.act;
      if (a === "short") return shortlistModal(tid);
      if (a === "handoff") return handoffTask(tid, b, refresh);
      if (a === "menu") return taskMenu(tid, refresh);
    });
  });
}
async function pageTasks() {
  const c = $("#content");
  const all = S.param === "all";
  c.innerHTML = `<div class="row between" style="margin-bottom:14px"><div class="seg"><button data-v="" class="${all ? "" : "on"}">${t("task.active")}</button><button data-v="all" class="${all ? "on" : ""}">${t("task.all")}</button></div>
    <button class="btn primary" id="t-new">${icon("plus").replace("<svg", '<svg width="15" height="15"')} ${t("task.new")}</button></div>
    <div class="card" id="t-list"><div class="empty">${t("common.loading")}</div></div>
    <p class="faint small" style="margin-top:12px">${t("task.explain")}</p>
    <div id="plan-box" style="margin-top:18px"></div>`;
  $$(".seg button", c).forEach((b) => b.onclick = () => go("#/tasks" + (b.dataset.v ? "/all" : "")));
  $("#t-new").onclick = taskModal;
  const list = await api("/api/tasks" + (all ? "?all=true" : "")).catch((e) => { toast(errText(e), "bad"); return []; });
  $("#t-list").innerHTML = list.length ? list.map(taskRow).join("") : `<div class="empty"><b>${t("task.empty")}</b>${t("task.empty_sub")}</div>`;
  bindTaskRows($("#t-list"), pageTasks);
  plansBox($("#plan-box"));
}

// ------------------------------------------------------------------ rahbar topshiriqlari (reja bilan)
const PLAN_ICON = {pending: "○", running: "◐", waiting: "⏳", done: "✓", failed: "✗", manual: "👤", owner_wait: "👤⏳", skipped: "–"};
const PLAN_BADGE = {needs_info: "warn", awaiting_approval: "warn", waiting_owner: "warn", running: "", paused: "", blocked: "bad", done: "ok", cancelled: ""};
function planCard(p) {
  const st = p.status, active = ["needs_info", "awaiting_approval", "waiting_owner", "running", "paused", "blocked"].includes(st);
  const steps = (p.steps || []).map((s) => {
    const tag = s.needs_approval ? " 🔒" : s.kind === "manual" ? ` <span class="faint">(${t("plan.manual")})</span>` : s.kind === "wait" ? ` <span class="faint">(${t("plan.wait")})</span>` : "";
    return `<li><span title="${esc(s.status)}">${PLAN_ICON[s.status] || "○"}</span> <b>${esc(s.title)}</b>${tag}
      ${s.detail ? `<div class="small muted">${esc(s.detail)}</div>` : ""}${s.result ? `<div class="small" style="margin-top:2px">→ ${esc(s.result)}</div>` : ""}</li>`;
  }).join("");
  const qs = st === "needs_info" && (p.questions || []).length ? `<div class="notice small"><b>${t("plan.questions")}:</b><ol style="margin:6px 0 0 18px;padding:0">${p.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ol></div>` : "";
  const btns = [];
  if (st === "awaiting_approval") btns.push(`<button class="btn sm primary" data-pa="approve">${t("plan.approve")}</button>`);
  if (st === "waiting_owner") btns.push(`<button class="btn sm primary" data-pa="approve">${t("plan.owner_done")}</button>`);
  if (st === "running") btns.push(`<button class="btn sm" data-pa="pause">${t("plan.pause")}</button>`);
  if (st === "paused" || st === "blocked") btns.push(`<button class="btn sm primary" data-pa="resume">${t("plan.resume")}</button>`);
  if (active) btns.push(`<button class="btn sm bad" data-pa="cancel">${t("plan.cancel")}</button>`);
  const pr = p.progress || {done: 0, total: 0};
  return `<div class="task" data-pid="${p.id}" style="display:block">
    <div class="row wrap"><b>#${p.id}</b><span class="badge ${PLAN_BADGE[st] || ""}">${esc(t("plan.st_" + st))}</span>
      <span class="faint small">${pr.done}/${pr.total} · ${esc(fmtTime(p.updated_at || p.created_at))}${p.source ? " · " + esc(p.source) : ""}</span></div>
    <div style="margin:6px 0"><span class="faint small">${t("plan.understood")}:</span> ${esc(p.understood || p.instruction)}</div>
    ${qs}${steps ? `<ol style="list-style:none;margin:6px 0;padding:0;display:grid;gap:6px">${steps}</ol>` : ""}
    ${p.success ? `<div class="small muted">${t("plan.success")}: ${esc(p.success)}</div>` : ""}
    ${p.deadline ? `<div class="small muted">${t("plan.deadline")}: <b>${esc(p.deadline)}</b></div>` : ""}
    ${st === "awaiting_approval" && (p.steps || []).some((s) => s.needs_approval) ? `<div class="hint small">${t("plan.approve_hint")}</div>` : ""}
    ${p.result && (st === "done" || st === "blocked") ? `<div class="notice small" style="white-space:pre-wrap">${esc(p.result)}</div>` : ""}
    ${active ? `<div class="row" style="margin-top:8px"><input class="input" data-pr placeholder="${esc(t("plan.answer_ph"))}"><button class="btn sm" data-pa="revise">${t("plan.revise")}</button></div>` : ""}
    ${btns.length ? `<div class="row wrap" style="margin-top:8px">${btns.join("")}</div>` : ""}
    ${pr.total ? `<div class="bar ${st === "blocked" ? "bad" : st === "done" ? "ok" : ""}"><i style="width:${Math.max(2, Math.round(100 * pr.done / pr.total))}%"></i></div>` : ""}</div>`;
}
async function plansBox(box, all = false) {
  if (!box) return;
  box.innerHTML = cardSec(t("plan.title"), t("plan.sub"), `
    <textarea class="input" id="pl-text" rows="3" maxlength="4000" placeholder="${esc(t("plan.ph"))}"></textarea>
    <div class="row between"><div class="seg" id="pl-seg"><button data-v="" class="${all ? "" : "on"}">${t("plan.show_active")}</button><button data-v="all" class="${all ? "on" : ""}">${t("plan.show_all")}</button></div>
      <button class="btn primary" id="pl-new">${t("plan.create")}</button></div>
    <div id="pl-list"><div class="empty">${t("common.loading")}</div></div>`);
  $$("#pl-seg button", box).forEach((b) => b.onclick = () => plansBox(box, !!b.dataset.v));
  $("#pl-new", box).onclick = async (e) => {
    const text = $("#pl-text", box).value.trim();
    if (!text) return $("#pl-text", box).focus();
    toast(t("plan.creating"));
    if (await act(e.currentTarget, () => api("/api/plans", {body: {text}}))) plansBox(box, all);
  };
  const list = await api("/api/plans" + (all ? "?all=true" : "")).catch((e) => { toast(errText(e), "bad"); return []; });
  if (!box.isConnected) return;
  $("#pl-list", box).innerHTML = list.length ? list.map(planCard).join("") : `<div class="empty">${t("plan.empty")}</div>`;
  $$("[data-pid]", box).forEach((el) => {
    const pid = +el.dataset.pid;
    $$("[data-pa]", el).forEach((b) => b.onclick = async () => {
      const a = b.dataset.pa;
      if (a === "cancel" && !await confirmBox(esc(t("plan.cancel_confirm")), t("plan.cancel"))) return;
      if (a === "revise") {
        const text = $("[data-pr]", el).value.trim();
        if (!text) return $("[data-pr]", el).focus();
        toast(t("plan.creating"));
        if (await act(b, () => api(`/api/plans/${pid}/revise`, {body: {text}}))) plansBox(box, all);
        return;
      }
      if (await act(b, () => api(`/api/plans/${pid}/${a}`, {body: {}}), t("common.saved"))) plansBox(box, all);
    });
  });
}
function vacancyOptions(sel, onlyAll = false) {
  return (S.me?.vacancies || []).map((v) => opt(v.slug, v.title + (v.status !== "open" ? ` (${t("vac.s_" + v.status)})` : ""), v.slug === sel)).join("");
}
function taskModal() {
  if (!(S.me?.vacancies || []).length) { toast(t("task.need_vacancy")); return go("#/vacancies"); }
  const m = modal(t("task.new"), `
    <label class="f">${t("task.vacancy")}<select class="input" id="tk-vac">${vacancyOptions()}</select></label>
    <div class="grid2"><label class="f">${t("task.headcount")}<input class="input" id="tk-n" type="number" min="1" max="500" value="1"></label>
      <label class="f">${t("task.deadline")}<input class="input" id="tk-d" type="date" value="${isoIn(14)}" min="${isoIn(0)}"></label></div>
    <label class="f">${t("task.priority")}<div class="seg" id="tk-p"><button data-p="1">${t("task.p_high")}</button><button data-p="2" class="on">${t("task.p_normal")}</button><button data-p="3">${t("task.p_low")}</button></div></label>
    <label class="f">${t("task.note")}<span class="hint">${t("task.note_hint")}</span><textarea class="input" id="tk-note" rows="3" maxlength="1000"></textarea></label>
    <div class="notice small">${t("task.how")}</div>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="tk-save">${t("task.create")}</button>`);
  let pri = 2;
  $$("#tk-p button", m).forEach((b) => b.onclick = (e) => { e.preventDefault(); pri = +b.dataset.p; $$("#tk-p button", m).forEach((x) => x.classList.toggle("on", x === b)); });
  $("#tk-save", m).onclick = async (e) => {
    const r = await act(e.currentTarget, () => api("/api/tasks", {body: {vacancy: $("#tk-vac").value, headcount: +$("#tk-n").value || 1,
      deadline: $("#tk-d").value, priority: pri, note: $("#tk-note").value}}), t("task.created"));
    if (r) { closeModal(); route(); }
  };
}
async function shortlistModal(tid) {
  const m = modal(t("task.shortlist_title"), `<div class="empty">${t("common.loading")}</div>`, `<button class="btn" data-close>${t("common.close")}</button>`, "wide");
  const rows = await api(`/api/tasks/${tid}/shortlist`).catch((e) => { toast(errText(e), "bad"); return null; });
  if (!rows) return;
  $(".modal-b", m).innerHTML = rows.length ? `<table class="t"><thead><tr><th>#</th><th>${t("cand.name")}</th><th>${t("cand.score")}</th><th>${t("cand.summary")}</th><th>${t("cand.files")}</th></tr></thead><tbody>
    ${rows.map((r, i) => `<tr><td class="faint">${i + 1}</td><td><a href="#/candidates/${r.id}" data-close>${esc(r.name)}</a><div class="small muted">${esc(r.phone || (r.username ? "@" + r.username : ""))}</div>${stageBadge(r.stage)}</td>
      <td>${scoreBadge(r.total)}</td><td class="small">${esc(r.summary)}${r.strengths.length ? `<div style="color:var(--ok)">+ ${r.strengths.map(esc).join("; ")}</div>` : ""}${r.risks.length ? `<div style="color:var(--bad)">− ${r.risks.map(esc).join("; ")}</div>` : ""}</td><td>${r.files || ""}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty"><b>${t("task.short_empty")}</b>${t("task.short_empty_sub")}</div>`;
  $$("[data-close]", m).forEach((b) => b.addEventListener("click", closeModal));
}
async function handoffTask(tid, btn, refresh) {
  const ok = await confirmBox(t("task.handoff_confirm"), t("task.handoff"));
  if (!ok) return;
  const r = await act(btn, () => api(`/api/tasks/${tid}/handoff`, {body: {}}));
  if (!r) return;
  modal(t("task.handoff_done"), `<p style="margin:0">${t("task.handoff_text")}</p><div class="row wrap">${r.files.map((f) => `<a class="btn" href="${esc(f.url)}">${icon("dl").replace("<svg", '<svg width="15" height="15"')} ${esc(f.name)}</a>`).join("")}</div>`,
    `<button class="btn primary" data-close>${t("common.close")}</button>`);
  refresh();
}
function taskMenu(tid, refresh) {
  const m = modal(t("task.manage"), `
    <label class="f">${t("task.new_deadline")}<div class="row"><input class="input" type="date" id="tm-d" min="${isoIn(0)}"><button class="btn" id="tm-ds">${t("common.save")}</button></div></label>
    <div class="row wrap"><button class="btn" id="tm-post">${t("task.make_post")}</button><button class="btn bad" id="tm-cancel">${t("task.cancel")}</button></div>`);
  $("#tm-ds", m).onclick = async (e) => {
    if (!$("#tm-d").value) return;
    if (await act(e.currentTarget, () => api(`/api/tasks/${tid}`, {method: "PATCH", body: {deadline: $("#tm-d").value}}), t("common.saved"))) { closeModal(); refresh(); }
  };
  $("#tm-cancel", m).onclick = async (e) => {
    if (await act(e.currentTarget, () => api(`/api/tasks/${tid}`, {method: "PATCH", body: {status: "cancelled"}}), t("task.cancelled"))) { closeModal(); refresh(); }
  };
  $("#tm-post", m).onclick = async (e) => {
    const tasks = await api("/api/tasks?all=true");
    const tk = tasks.find((x) => x.id === tid);
    if (await act(e.currentTarget, () => api("/api/posts/draft", {body: {vacancy: tk.vacancy, task_id: tid}}), t("post.drafted"))) { closeModal(); go("#/approvals"); }
  };
}

// ------------------------------------------------------------------ nomzodlar
const GROUPS = {
  active: ["new", "screening", "testing"], short: ["shortlisted", "reserve"], interview: ["interview"], hired: ["hired"],
  closed: ["rejected", "declined", "unresponsive"], leads: ["lead"], all: null,
};
function filteredCands() {
  const f = S.candFilter, g = GROUPS[f.group];
  const q = f.q.trim().toLowerCase().replace(/^@/, "");
  return S.cands.filter((c) => (!g || g.includes(c.stage)) && c.stage !== "not_candidate" && (!f.vacancy || c.vacancy === f.vacancy) &&
    (!q || `${c.name} ${c.username || ""} ${c.phone || ""} ${c.id}`.toLowerCase().includes(q)))
    .sort((a, b) => (f.group === "short" || f.group === "interview") ? (b.score ?? -1) - (a.score ?? -1) : String(b.updated_at).localeCompare(String(a.updated_at)));
}
async function pageCandidates() {
  const c = $("#content");
  const f = S.candFilter;
  c.innerHTML = `<div class="split"><div class="list">
      <div class="list-f">
        <div class="row"><input class="input" type="search" id="cand-q" placeholder="${t("cand.search")}" value="${esc(f.q)}">
          <select class="input" id="cand-vac">${opt("", t("cand.all_vac"))}${vacancyOptions(f.vacancy)}</select></div>
        <div class="stage-tabs" id="cand-tabs"></div>
      </div>
      <div class="items" id="cand-items"><div class="empty">${t("common.loading")}</div></div>
    </div><div class="detail" id="cand-detail"><div class="empty" style="margin:auto"><b>${t("cand.pick")}</b>${t("cand.pick_sub", {k: keyLabel(S.hotkeys.next), p: keyLabel(S.hotkeys.prev)})}</div></div></div>`;
  $("#cand-q").oninput = (e) => { f.q = e.target.value; drawCandList(); };
  $("#cand-vac").onchange = (e) => { f.vacancy = e.target.value; drawCandList(); };
  try { S.cands = await api("/api/candidates"); } catch (e) { toast(errText(e), "bad"); S.cands = []; }
  if (S.param) { const id = +S.param; const cand = S.cands.find((x) => x.id === id); if (cand) f.group = Object.keys(GROUPS).find((g) => GROUPS[g]?.includes(cand.stage)) || "all"; S.sel = id; }
  drawCandList();
  if (S.sel && S.cands.some((x) => x.id === S.sel)) selectCand(S.sel); else S.sel = null;
}
function drawCandList() {
  const f = S.candFilter;
  const base = S.cands.filter((c) => !f.vacancy || c.vacancy === f.vacancy);
  const count = (g) => base.filter((c) => (!GROUPS[g] || GROUPS[g].includes(c.stage)) && c.stage !== "not_candidate").length;
  $("#cand-tabs").innerHTML = Object.keys(GROUPS).map((g) => `<button data-g="${g}" class="${f.group === g ? "on" : ""}">${t("grp." + g)}<span class="n">${count(g)}</span></button>`).join("");
  $$("#cand-tabs button").forEach((b) => b.onclick = () => { f.group = b.dataset.g; drawCandList(); });
  const list = filteredCands();
  $("#cand-items").innerHTML = list.length ? list.map((c) => `<div class="ci ${c.id === S.sel ? "on" : ""}" data-id="${c.id}">${avatar(c)}
      <div style="min-width:0"><div class="row"><span class="nm ellipsis">${esc(c.name)}</span>${c.ai_paused ? `<span class="badge warn" title="${t("cand.ai_paused")}">HR</span>` : ""}${c.needs_human ? '<span class="badge bad">!</span>' : ""}${c.duplicate_of ? `<span class="badge info" title="${t("cand.duplicate", {id: c.duplicate_of})}">2×</span>` : ""}</div>
        <div class="sub ellipsis">${esc(vacTitle(c.vacancy) || t("cand.no_vac"))} · ${esc(stageName(c.stage))}${c.files ? ` · 📎${c.files}` : ""}</div></div>
      <div class="col" style="align-items:flex-end;gap:3px">${scoreBadge(c.score)}<span class="faint small">${fmtTime(c.updated_at)}</span></div></div>`).join("")
    : `<div class="empty"><b>${t("cand.empty")}</b>${t("cand.empty_sub")}</div>`;
  $$("#cand-items .ci").forEach((el) => el.onclick = () => selectCand(+el.dataset.id));
}
const vacTitle = (slug) => (S.me?.vacancies || []).find((v) => v.slug === slug)?.title || slug || "";
async function selectCand(id, scroll = false) {
  S.sel = id;
  history.replaceState(null, "", "#/candidates/" + id);
  $$("#cand-items .ci").forEach((el) => { const on = +el.dataset.id === id; el.classList.toggle("on", on); if (on && scroll) el.scrollIntoView({block: "nearest"}); });
  if (S.chatTimer) clearInterval(S.chatTimer);
  await loadDetail(id);
  S.chatTimer = setInterval(() => { if (S.page === "candidates" && S.sel === id && !modalOpen()) loadDetail(id, true); }, 10000);
}
async function loadDetail(id, quiet = false) {
  try {
    const d = await api("/api/candidates/" + id);
    if (S.sel !== id) return;
    const changed = !S.detail || S.detail.candidate.id !== id || S.detail.messages.length !== d.messages.length || S.detail.candidate.stage !== d.candidate.stage || S.detail.evaluation?.id !== d.evaluation?.id;
    S.detail = d;
    if (!quiet || changed) renderDetail();
  } catch (e) { if (!quiet) toast(errText(e), "bad"); }
}
const pv = (v) => (v && typeof v === "object" && !Array.isArray(v) && "value" in v) ? pv(v.value) : typeof v === "string" || typeof v === "number" ? String(v) : Array.isArray(v) ? v.join(", ") : "";
function profileRows(p) {
  const order = ["full_name", "age", "phone", "location", "address", "work_history", "leave_reason", "education", "skills", "salary_expectation", "start_date", "languages"];
  const keys = [...order.filter((k) => p[k]), ...Object.keys(p).filter((k) => !order.includes(k))];
  return keys.filter((k) => p[k] && (p[k].value ?? p[k]) !== "" && (p[k].value ?? p[k]) != null).map((k) => {
    const v = p[k].value ?? p[k];
    const kk = PROF_ALIAS[k] || k;
    return `<dt>${esc(t("prof." + kk) === "prof." + kk ? k.replace(/_/g, " ") : t("prof." + kk))}</dt><dd>${esc(Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v)}</dd>`;
  }).join("");
}
function renderDetail() {
  const d = S.detail; if (!d) return;
  const c = d.candidate, ev = d.evaluation, data = ev?.data || {};
  const score = ev ? Math.round(ev.total) : null;
  const ringC = score == null ? "var(--line)" : score >= 70 ? "#22c55e" : score >= 50 ? "#f59e0b" : "#ef4444";
  const contact = [c.phone && `📞 ${esc(c.phone)}`, c.username && `<a href="https://t.me/${esc(c.username)}" target="_blank" rel="noopener">@${esc(c.username)}</a>`].filter(Boolean).join(" · ");
  const tabs = [["summary", t("cand.t_summary")], ["chat", t("cand.t_chat"), d.messages.length], ...(c.form_mode === "online" || c.form_link ? [["anketa", t("cand.t_anketa")]] : []), ["files", t("cand.t_files"), d.files.length], ["history", t("cand.t_history")]];
  const H = S.hotkeys;
  $("#cand-detail").innerHTML = `
    <div class="d-head">${avatar(c, "lg")}
      <div class="grow"><div class="row wrap"><h2>${esc(c.name)}</h2>${stageBadge(c.stage)}${c.ai_paused ? `<span class="badge warn">${t("cand.ai_paused")}</span>` : ""}</div>
        <div class="facts"><span>${esc(d.vacancy_title || t("cand.no_vac"))}</span>${contact ? `<span>${contact}</span>` : ""}<span>${t("cand.source")}: ${esc(sourceLabel(c))}</span><span>${t("cand.since")} ${fmtFull(c.created_at)}</span></div>
        ${c.needs_human ? `<div class="notice warn small" style="margin-top:8px">${esc(c.needs_human)}</div>` : ""}
        ${c.duplicate_of ? `<div class="notice small" style="margin-top:8px">${t("cand.duplicate", {id: c.duplicate_of})} <a href="#/candidates/${+c.duplicate_of}">${t("cand.open")}</a></div>` : ""}</div>
      <div class="ring" style="--p:${score ?? 0};--c:${ringC}" title="${t("cand.score")}"><b>${score ?? "—"}</b></div></div>
    <div class="d-actions">
      <button class="btn sm ok" data-a="shortlist">${t("cand.a_shortlist")} <kbd>${keyLabel(H.shortlist)}</kbd></button>
      <button class="btn sm" data-a="invite">${t("cand.a_invite")} <kbd>${keyLabel(H.invite)}</kbd></button>
      <button class="btn sm bad" data-a="reject">${t("cand.a_reject")} <kbd>${keyLabel(H.reject)}</kbd></button>
      <span class="grow"></span>
      <button class="btn sm" data-a="evaluate">${t("cand.a_evaluate")}</button>
      <button class="btn sm" data-a="pause">${c.ai_paused ? t("cand.a_resume_ai") : t("cand.a_take")}</button>
      <select class="input sm" data-a="stage" title="${t("cand.stage")}" aria-label="${t("cand.stage")}">${S.me.stages.map((s) => opt(s, stageName(s), s === c.stage)).join("")}</select>
    </div>
    <div class="tabs">${tabs.map(([k, l, n]) => `<button data-t="${k}" class="${S.dtab === k ? "on" : ""}">${l}${n ? `<span class="n">${n}</span>` : ""}</button>`).join("")}</div>
    <div class="d-body" id="d-body"></div>
    ${S.dtab === "chat" ? `<div class="composer"><textarea class="input" id="hr-msg" rows="1" style="min-height:38px" placeholder="${t("cand.write")}"></textarea><button type="button" class="pc-vo" id="hr-vo" aria-pressed="false" title="${t("cand.voice_send_t")}">${icon("mic")}<span>${t("cand.voice_send")}</span></button><button class="btn primary" id="hr-send">${icon("send").replace("<svg", '<svg width="15" height="15"')}</button></div>` : ""}`;
  $$(".tabs button", $("#cand-detail")).forEach((b) => b.onclick = () => { S.dtab = b.dataset.t; renderDetail(); });
  $$("[data-a]", $("#cand-detail")).forEach((b) => {
    if (b.tagName === "SELECT") { b.onchange = () => setStage(c.id, b.value); return; }
    b.onclick = () => ({shortlist: () => setStage(c.id, "shortlisted"), invite: () => inviteModal(c.id), reject: () => rejectModal(c.id),
      evaluate: () => act(b, () => api(`/api/candidates/${c.id}/evaluate`, {body: {}}), t("cand.evaluated")).then((r) => r && loadDetail(c.id)),
      pause: () => act(b, () => api(`/api/candidates/${c.id}/pause`, {body: {value: !c.ai_paused}})).then((r) => r && reloadCand(c.id))})[b.dataset.a]();
  });
  const body = $("#d-body");
  if (S.dtab === "summary") {
    const crit = (data.criteria || []).map((x) => {
      const meta = d.criteria[x.id] || {title: x.id};
      return `<div class="crit"><div><div>${esc(meta.title)}</div><div class="c">${esc(x.comment || "")}${x.evidence ? ` — <i>“${esc(x.evidence)}”</i>` : ""}${x.unproven ? ` <span class="badge warn">${t("cand.unproven")}</span>` : ""}</div></div>
        <div class="dots">${[1, 2, 3, 4, 5].map((i) => `<i class="${x.score != null && i <= x.score ? "f" : ""}"></i>`).join("")}</div><b>${x.score ?? "—"}</b></div>`;
    }).join("");
    const ko = (data.knockouts || []).filter((k) => k.status !== "pass");
    body.innerHTML = ev ? `<div class="col gap-lg">
        <div class="card card-b"><div class="row between"><h3>${t("cand.summary")}</h3><span class="faint small">${t("cand.verdict")}: <b>${esc(stageName(ev.verdict))}</b> · ${fmtFull(ev.created_at)}</span></div>
          <p style="margin:8px 0 0">${esc(data.summary || "")}</p>
          <div class="grid3" style="margin-top:12px"><div><div class="faint small">${t("cand.experience")}</div>${esc(data.experience_summary || pv((c.profile || {}).work_history) || pv((c.profile || {}).experience) || "—")}</div>
            <div><div class="faint small">${t("cand.salary")}</div>${esc(data.salary_expectation || pv((c.profile || {}).salary_expectation) || pv((c.profile || {}).salary) || "—")}</div>
            <div><div class="faint small">${t("cand.scores")}</div>${t("cand.crit_test", {c: ev.criteria_score != null ? Math.round(ev.criteria_score) : "—", t: ev.test_score != null ? Math.round(ev.test_score) : "—"})}</div></div></div>
        ${(data.reasons || []).length ? `<div class="notice"><b>${t("cand.reasons")}</b><ul class="clean pts">${data.reasons.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
        ${ko.length ? `<div class="notice ${ko.some((k) => k.status === "fail") ? "bad" : "warn"}"><b>${t("cand.knockouts")}</b><ul class="clean pts">${ko.map((k) => `<li>${esc(k.id)}: ${esc(k.status === "fail" ? t("cand.ko_fail") : t("cand.ko_unknown"))} — ${esc(k.evidence)}</li>`).join("")}</ul></div>` : ""}
        <div class="grid2"><div class="card card-b"><h3 style="color:var(--ok)">${t("cand.strengths")}</h3><ul class="clean pts">${(data.strengths || []).map((s) => `<li>${esc(s)}</li>`).join("") || `<li class="muted">${t("cand.none")}</li>`}</ul></div>
          <div class="card card-b"><h3 style="color:var(--bad)">${t("cand.risks")}</h3><ul class="clean pts">${(data.risks || []).map((s) => `<li>${esc(s)}</li>`).join("") || `<li class="muted">${t("cand.none")}</li>`}</ul></div></div>
        ${crit ? `<div class="card card-b"><h3>${t("cand.criteria")}</h3>${crit}</div>` : ""}
        ${(data.interview_questions || []).length ? `<div class="card card-b"><h3>${t("cand.iq")}</h3><ul class="clean pts">${data.interview_questions.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
        ${(data.missing_info || []).length ? `<div class="card card-b"><h3>${t("cand.missing")}</h3><ul class="clean pts">${data.missing_info.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
        <div class="card card-b"><h3>${t("cand.profile")}</h3><dl class="kv">${profileRows(c.profile) || `<dd class="faint">—</dd>`}</dl></div>
      </div>` : `<div class="col gap-lg"><div class="notice">${t("cand.not_evaluated")}</div>
        <div class="card card-b"><h3>${t("cand.profile")}</h3><dl class="kv">${profileRows(c.profile) || `<dd class="faint">—</dd>`}</dl></div>
        ${c.source_text ? `<div class="card card-b"><h3>${t("cand.source_text")}</h3><div class="quote">${esc(c.source_text)}</div></div>` : ""}</div>`;
  } else if (S.dtab === "chat") {
    body.innerHTML = `<div class="chat">${d.messages.map((m) => `<div class="msg ${esc(m.role)}">${m.role === "hr" ? `<div class="k">HR</div>` : m.kind !== "text" ? `<div class="k">${esc(t("kind." + m.kind) === "kind." + m.kind ? m.kind : t("kind." + m.kind))}</div>` : ""}${esc(m.text)}<div class="t">${fmtFull(m.created_at)}</div></div>`).join("") || `<div class="empty">${t("cand.no_msgs")}</div>`}</div>`;
    body.scrollTop = body.scrollHeight;
    const ta = $("#hr-msg"), send = $("#hr-send"), vo = $("#hr-vo");
    let asVoice = false;
    vo.onclick = () => { asVoice = !asVoice; vo.classList.toggle("on", asVoice); vo.setAttribute("aria-pressed", String(asVoice)); ta.placeholder = t(asVoice ? "cand.write_voice" : "cand.write"); };
    const doSend = async () => {
      const text = ta.value.trim(); if (!text) return;
      const r = await act(send, () => api(`/api/candidates/${c.id}/message`, {body: {text, voice: asVoice}}));
      if (r) {
        if (asVoice) toast(t(r.voice ? "cand.voice_sent" : "cand.voice_fell"), r.voice ? "ok" : "bad");
        ta.value = ""; loadDetail(c.id);
      }
    };
    send.onclick = doSend;
    ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); doSend(); } };
  } else if (S.dtab === "anketa") {
    renderAnketa(body, c.id);
  } else if (S.dtab === "files") {
    body.innerHTML = d.files.length ? `<div class="files">${d.files.map((f) => `<a class="file" href="/api/files/${f.id}" title="${esc(f.name)}">
        ${f.kind === "photo" ? `<img src="/api/files/${f.id}?inline=true" alt="">` : `<span class="ic">${esc((f.name.split(".").pop() || f.kind).slice(0, 4).toUpperCase())}</span>`}
        <div style="min-width:0"><div class="ellipsis" style="font-weight:600;color:var(--text)">${esc(f.name)}</div><div class="small faint">${esc(t("kind." + f.kind))} · ${Math.max(1, Math.round(f.size / 1024))} KB · ${fmtTime(f.created_at)}</div></div></a>`).join("")}</div>`
      : `<div class="empty"><b>${t("cand.no_files")}</b>${t("cand.no_files_sub")}</div>`;
  } else {
    body.innerHTML = `<div class="card">${d.events.map((e) => `<div class="feed"><div class="it"><span class="when" style="width:110px">${fmtFull(e.created_at)}</span><span class="grow"><b>${esc(evLabel(e.kind))}</b> <span class="muted">${esc(e.detail || "")}</span></span></div></div>`).join("") || `<div class="empty">—</div>`}</div>`;
  }
}
async function renderAnketa(body, id) {
  body.innerHTML = `<div class="empty">…</div>`;
  let A;
  try { A = await api(`/api/candidates/${id}/anketa`); } catch (e) { body.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.sel !== id || S.dtab !== "anketa") return;
  const ev = A.eval;
  const head = `<div class="card card-b"><div class="row between wrap"><h3>${t("ank.title")}</h3><span class="badge">${esc(t("ank.st_" + A.status))}</span></div>
    ${A.submitted_at ? `<div class="small faint">${t("ank.signed", {n: A.signed_name || "—", d: fmtFull(A.submitted_at)})}</div>` : ""}
    <div class="row wrap" style="margin-top:10px">
      ${A.link ? `<input class="input sm grow" readonly value="${esc(A.link)}" id="ank-link"><button class="btn sm" id="ank-copy">${t("ank.copy")}</button>` : `<span class="small faint">${t("ank.no_link")}</span>`}
      ${A.file_id ? `<a class="btn sm" href="/api/files/${+A.file_id}">${t("ank.docx")}</a>` : ""}</div></div>`;
  const score = ev ? `<div class="card card-b"><div class="row between"><h3>${t("ank.score")}</h3><b style="font-size:22px">${ev.score}/100</b></div>
    ${(ev.parts || []).map((p) => `<div class="crit"><div><div>${esc(p.label)}</div><div class="c">${esc(p.note || "")}</div></div><b>${p.points}/${p.max}</b></div>`).join("")}
    ${(ev.flags || []).length ? `<div class="notice warn small" style="margin-top:8px">${(ev.flags || []).map(esc).join("<br>")}</div>` : ""}
    <div class="small faint" style="margin-top:8px">${t("ank.meta", {m: A.meta.minutes, p: A.meta.paste, b: A.meta.blur})} ${t("ank.fair")}</div></div>` : "";
  const hr = ` <span class="badge warn">${t("ank.hr_only")}</span>`;
  const item = (it, secSens) => {
    const lab = `<dt>${esc(it.label)}${it.sens && !secSens ? hr : ""}</dt>`;
    if (it.kind === "table") return it.rows.length ? `${lab}<dd><table class="t small"><thead><tr>${it.cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${it.rows.map((r) => `<tr>${r.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</tbody></table></dd>` : "";
    return it.value ? `${lab}<dd style="white-space:pre-wrap">${esc(it.value)}</dd>` : "";
  };
  const ans = (A.view || []).map((s) => [s, s.items.map((it) => item(it, s.sens)).join("")]).filter(([, h]) => h)
    .map(([s, h]) => `<div class="card card-b"><h3>${esc(s.title)}${s.sens ? hr : ""}</h3><dl class="kv">${h}</dl></div>`).join("");
  body.innerHTML = `<div class="col gap-lg">${head}${score}${ans || (A.status === "submitted" ? "" : `<div class="empty">${t("ank.empty")}</div>`)}</div>`;
  const cp = $("#ank-copy", body);
  if (cp) cp.onclick = async () => { try { await navigator.clipboard.writeText(A.link); toast(t("ank.copied")); } catch { $("#ank-link", body).select(); } };
}
function sourceLabel(c) {
  const s = c.source || "";
  if (s.startsWith("post:")) return t("src.post", {chat: s.slice(5)});
  if (s.startsWith("kanal:")) return t("src.channel", {chat: s.slice(6)});
  return t("src." + (s || "inbound")) === "src." + (s || "inbound") ? s : t("src." + (s || "inbound"));
}
async function reloadCand(id) {
  try { S.cands = await api("/api/candidates"); } catch (e) { /* */ }
  if (S.page === "candidates") { drawCandList(); if (S.sel === id) loadDetail(id); }
}
async function setStage(id, stage) {
  const r = await act(null, () => api(`/api/candidates/${id}/stage`, {body: {stage}}), t("cand.stage_set", {s: stageName(stage)}));
  if (r) reloadCand(id);
}
function inviteModal(id) {
  const m = modal(t("cand.a_invite"), `
    <label class="f">${t("inv.when")}<span class="hint">${t("inv.when_hint")}</span><input class="input" id="inv-when" maxlength="200" placeholder="${t("inv.when_ph")}"></label>
    <label class="f">${t("inv.extra")}<textarea class="input" id="inv-extra" rows="3" placeholder="${t("inv.extra_ph")}"></textarea></label>
    <div class="notice small">${t("inv.note")}</div>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="inv-go">${t("inv.send")}</button>`);
  $("#inv-go", m).onclick = async (e) => {
    const when = $("#inv-when").value.trim(); if (!when) return $("#inv-when").focus();
    if (await act(e.currentTarget, () => api(`/api/candidates/${id}/invite`, {body: {when, extra: $("#inv-extra").value}}), t("inv.sent"))) { closeModal(); reloadCand(id); }
  };
}
function rejectModal(id) {
  const m = modal(t("cand.a_reject"), `<p style="margin:0">${t("rej.text")}</p>
    <label class="row"><span class="switch"><input type="checkbox" id="rej-n" checked><span></span></span>${t("rej.notify")}</label>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn bad" id="rej-go">${t("cand.a_reject")}</button>`);
  $("#rej-go", m).onclick = async (e) => {
    if (await act(e.currentTarget, () => api(`/api/candidates/${id}/reject`, {body: {value: $("#rej-n").checked}}), t("rej.done"))) { closeModal(); reloadCand(id); }
  };
}

// ------------------------------------------------------------------ tasdiqlar
async function pageApprovals() {
  const c = $("#content");
  c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let a;
  try { a = await api("/api/approvals"); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  S.approvals = a; S.leadSel = Math.min(S.leadSel, Math.max(0, a.leads.length - 1));
  const vacs = S.me?.vacancies || [];
  c.innerHTML = `<div class="col gap-lg">
    <div class="notice small">${t("appr.explain")}</div>
    <div class="card"><div class="card-h"><h2 class="grow">${t("appr.posts")} <span class="faint">${a.posts.length || ""}</span></h2>
      ${vacs.length ? `<select class="input sm" id="pd-vac" style="min-width:200px">${vacancyOptions()}</select><button class="btn sm" id="pd-new">${t("post.new")}</button>` : ""}</div>
      ${a.posts.length ? a.posts.map((p) => postCard(p, a)).join("") : `<div class="empty">${t("appr.no_posts")}</div>`}</div>
    <div class="card"><div class="card-h"><h2 class="grow">${t("appr.leads")} <span class="faint">${a.leads.length || ""}</span></h2><span class="faint small">${t("appr.daily", {n: a.daily_limit})}</span></div>
      ${a.leads.length ? a.leads.map((l, i) => `<div class="lead ${i === S.leadSel ? "sel" : ""}" data-id="${l.id}">
        <div class="col" style="gap:6px;min-width:0"><div class="row">${avatar(l)}<div><b>${esc(l.name)}</b><div class="small muted">${esc(sourceLabel(l))} · ${fmtTime(l.created_at)}${l.lead_score != null ? ` · ${t("appr.match")}: ${l.lead_score}` : ""}</div></div></div>
          ${l.lead_summary ? `<div class="small">${esc(l.lead_summary)}</div>` : ""}${l.source_text ? `<div class="quote">${esc(l.source_text)}</div>` : ""}</div>
        <div class="col"><button class="btn sm primary" data-l="approve">${t("appr.approve")} <kbd>${keyLabel(S.hotkeys.shortlist)}</kbd></button><button class="btn sm" data-l="skip">${t("appr.skip")} <kbd>${keyLabel(S.hotkeys.reject)}</kbd></button></div></div>`).join("")
      : `<div class="empty">${t("appr.no_leads")}</div>`}</div></div>`;
  if ($("#pd-new")) $("#pd-new").onclick = async (e) => {
    if (await act(e.currentTarget, () => api("/api/posts/draft", {body: {vacancy: $("#pd-vac").value}}), t("post.drafted"))) pageApprovals();
  };
  $$(".lead").forEach((el, i) => {
    el.onclick = () => { S.leadSel = i; $$(".lead").forEach((x, j) => x.classList.toggle("sel", j === i)); };
    $$("[data-l]", el).forEach((b) => b.onclick = (e) => { e.stopPropagation(); leadAction(+el.dataset.id, b.dataset.l); });
  });
  $$(".post-card").forEach(bindPost);
}
function postCard(p, a) {
  const chats = p.chats || [];
  const res = p.result && Object.keys(p.result).length ? `<div class="small" style="color:var(--bad)">${Object.entries(p.result).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join("<br>")}</div>` : "";
  return `<div class="card-b post-card" data-id="${p.id}" style="border-bottom:1px solid var(--line-2)"><div class="post">
    <div class="col"><div class="row"><b>${esc(vacTitle(p.vacancy))}</b>${p.status === "failed" ? `<span class="badge bad">${t("post.failed")}</span>` : `<span class="badge info">${t("post.draft")}</span>`}<span class="faint small">${fmtTime(p.created_at)}</span></div>
      <textarea class="input" data-f="text" maxlength="4000">${esc(p.text)}</textarea>${res}</div>
    <div class="col"><label class="f">${t("post.chats")}<span class="hint">${t("post.chats_hint")}</span>
        <div class="chips" data-f="chips">${chats.map((ch) => `<span class="chip">${esc(ch)}<button data-rm="${esc(ch)}">×</button></span>`).join("")}</div>
        <div class="row"><input class="input" data-f="add" placeholder="@kanal"><button class="btn sm" data-f="addb">+</button></div></label>
      ${a.post_chats.filter((x) => !chats.includes(x)).length ? `<div class="chips">${a.post_chats.filter((x) => !chats.includes(x)).map((x) => `<button class="btn sm ghost" data-addc="${esc(x)}">+ ${esc(x)}</button>`).join("")}</div>` : ""}
      ${a.can_post ? "" : `<div class="notice warn small">${t("post.no_tg")}</div>`}
      <div class="row wrap" style="margin-top:auto"><button class="btn primary" data-p="publish" ${a.can_post ? "" : "disabled"}>${t("post.publish")}</button>
        <button class="btn" data-p="save">${t("common.save")}</button><button class="btn ghost bad" data-p="reject">${t("post.reject")}</button></div></div></div></div>`;
}
function bindPost(el) {
  const id = +el.dataset.id;
  const p = S.approvals.posts.find((x) => x.id === id);
  let chats = [...(p.chats || [])];
  const drawChips = () => {
    $("[data-f=chips]", el).innerHTML = chats.map((ch) => `<span class="chip">${esc(ch)}<button data-rm="${esc(ch)}">×</button></span>`).join("");
    $$("[data-rm]", el).forEach((b) => b.onclick = () => { chats = chats.filter((x) => x !== b.dataset.rm); drawChips(); });
  };
  drawChips();
  const add = (v) => { v = v.trim(); if (v && !chats.includes(v)) chats.push(v); drawChips(); };
  $("[data-f=addb]", el).onclick = () => { add($("[data-f=add]", el).value); $("[data-f=add]", el).value = ""; };
  $("[data-f=add]", el).onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("[data-f=addb]", el).click(); } };
  $$("[data-addc]", el).forEach((b) => b.onclick = () => { add(b.dataset.addc); b.remove(); });
  const save = () => api(`/api/posts/${id}`, {body: {text: $("[data-f=text]", el).value, chats}});
  $$("[data-p]", el).forEach((b) => b.onclick = async () => {
    const a = b.dataset.p;
    if (a === "save") return act(b, save, t("common.saved"));
    if (a === "reject") { if (await act(b, () => api(`/api/posts/${id}/reject`, {body: {}}))) pageApprovals(); return; }
    if (!chats.length) return toast(t("err.no_chats"), "bad");
    const ok = await confirmBox(t("post.confirm", {n: chats.length, list: chats.map(esc).join(", ")}), t("post.publish"));
    if (!ok) return;
    const r = await act(b, async () => { await save(); return api(`/api/posts/${id}/publish`, {body: {}}); });
    if (r) { toast(r.status === "sent" ? t("post.sent") : t("post.failed"), r.status === "sent" ? "ok" : "bad"); pageApprovals(); refreshStatus(); }
  });
}
async function leadAction(id, a) {
  const r = await act(null, () => api(`/api/leads/${id}/${a}`, {body: {}}), a === "approve" ? t("appr.approved") : t("appr.skipped"));
  if (r) { await pageApprovals(); refreshStatus(); }
}

// ------------------------------------------------------------------ vakansiyalar
async function pageVacancies() {
  const c = $("#content");
  c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let d;
  try { d = await api("/api/vacancies"); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  const sc = (v, s) => v.counts[s] || 0;
  c.innerHTML = `<div class="col gap-lg">
    ${d.pending ? proposalCard(d.pending) : ""}
    <div class="row between"><span class="muted">${t("vac.sub")}</span><div class="row"><button class="btn" id="v-pack" title="${t("vac.pack_hint")}">${t("vac.pack")}</button><input type="file" id="v-pack-f" accept=".yaml,.yml" hidden><button class="btn" id="v-know">${t("vac.knowledge")}</button><button class="btn primary" id="v-new">${icon("plus").replace("<svg", '<svg width="15" height="15"')} ${t("vac.new")}</button></div></div>
    ${d.vacancies.length ? `<div class="vacs">${d.vacancies.map((v) => `<div class="card vac" data-slug="${esc(v.slug)}">
      <div class="card-h"><h3 class="grow ellipsis">${esc(v.title)}</h3><span class="badge ${v.status === "open" ? "ok" : v.status === "paused" ? "warn" : ""}">${t("vac.s_" + v.status)}</span></div>
      <div class="card-b col"><div class="small muted">${esc([v.salary, v.location_text, v.schedule].filter(Boolean).join(" · ") || "—")}</div>
        <div class="stats"><span><b>${["new", "screening", "testing"].reduce((n, s) => n + sc(v, s), 0)}</b>${t("vac.c_talk")}</span><span><b>${sc(v, "shortlisted") + sc(v, "interview")}</b>${t("vac.c_short")}</span><span><b>${sc(v, "hired")}</b>${t("vac.c_hired")}</span><span><b>${v.criteria}</b>${t("vac.c_crit")}</span><span><b>${v.tests}</b>${t("vac.c_tests")}</span></div>
        <div class="row wrap"><button class="btn sm" data-v="open">${t("vac.details")}</button><button class="btn sm" data-v="edit">${t("ve.edit")}</button><button class="btn sm" data-v="post">${t("post.new")}</button><span class="grow"></span>
          <select class="input sm" data-v="status" style="width:auto;max-width:100%">${["open", "paused", "closed"].map((s) => opt(s, t("vac.s_" + s), s === v.status)).join("")}</select></div></div></div>`).join("")}</div>`
      : `<div class="card"><div class="empty"><b>${t("vac.empty")}</b>${t("vac.empty_sub")}</div></div>`}
    ${d.history.length ? `<details class="faint small"><summary>${t("vac.history")}</summary><div class="row wrap" style="margin-top:8px">${d.history.map((h) => `<button class="btn sm" data-rb="${esc(h)}">${esc(h)}</button>`).join("")}</div></details>` : ""}
  </div>`;
  $("#v-new").onclick = vacancyModal;
  $("#v-know").onclick = knowledgeModal;
  $("#v-pack").onclick = () => $("#v-pack-f").click();
  $("#v-pack-f").onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const data_b64 = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
    if (await act($("#v-pack"), () => api("/api/setup/pack", {body: {name: f.name, data_b64}}))) { pageVacancies(); toast(t("prop.ready")); }
    e.target.value = "";
  };
  bindProposal(c);
  $$(".vac").forEach((el) => {
    const slug = el.dataset.slug;
    $("[data-v=open]", el).onclick = () => vacancyDetail(slug);
    $("[data-v=edit]", el).onclick = () => vacancyEdit(slug);
    $("[data-v=post]", el).onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/posts/draft", {body: {vacancy: slug}}), t("post.drafted"))) go("#/approvals"); };
    $("[data-v=status]", el).onchange = async (e) => { if (await act(null, () => api(`/api/vacancies/${slug}/status`, {body: {status: e.target.value}}), t("common.saved"))) { S.me = await api("/api/me"); pageVacancies(); } };
  });
  $$("[data-rb]", c).forEach((b) => b.onclick = async () => {
    if (!(await confirmBox(t("vac.rollback_q", {name: esc(b.dataset.rb)}), t("vac.rollback")))) return;
    if (await act(b, () => api(`/api/setup/rollback/${encodeURIComponent(b.dataset.rb)}`, {body: {}}), t("common.saved"))) { S.me = await api("/api/me"); pageVacancies(); }
  });
}
function proposalCard(p) {
  const list = (arr) => arr.length ? `<ul class="clean pts">${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  return `<div class="card" style="border-color:var(--accent)"><div class="card-h"><h2 class="grow">${t("prop.title")}</h2><span class="badge acc">${t("prop.waiting")}</span></div>
    <div class="card-b col"><div style="white-space:pre-wrap">${esc(p.summary || p.text)}</div>
      ${p.changes.length ? `<div><b class="small">${t("prop.changes")}</b>${list(p.changes)}</div>` : ""}
      ${p.questions.length ? `<div class="notice warn"><b>${t("prop.questions")}</b>${list(p.questions)}</div>` : ""}
      ${p.assumptions.length ? `<div class="small muted"><b>${t("prop.assumptions")}</b>${list(p.assumptions)}</div>` : ""}
      <textarea class="input" id="prop-more" rows="2" placeholder="${t("prop.refine_ph")}"></textarea>
      <div class="row"><button class="btn primary" id="prop-apply">${t("prop.apply")}</button><button class="btn" id="prop-refine">${t("prop.refine")}</button><span class="grow"></span><button class="btn ghost bad" id="prop-discard">${t("prop.discard")}</button></div></div></div>`;
}
function bindProposal(root) {
  if (!$("#prop-apply", root)) return;
  $("#prop-apply", root).onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/setup/apply", {body: {}}), t("prop.applied"))) { S.me = await api("/api/me"); pageVacancies(); } };
  $("#prop-discard", root).onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/setup/discard", {body: {}}))) pageVacancies(); };
  $("#prop-refine", root).onclick = async (e) => {
    const txt = $("#prop-more", root).value.trim(); if (!txt) return $("#prop-more", root).focus();
    if (await act(e.currentTarget, () => api("/api/setup/propose", {body: {instruction: txt, files: []}}))) pageVacancies();
  };
}
function vacancyModal() {
  const m = modal(t("vac.new"), `<div class="notice small">${t("vac.ai_note")}</div>
    <label class="f">${t("vac.role")}<input class="input" id="vf-role" maxlength="120" placeholder="${t("vac.role_ph")}"></label>
    <div class="grid2"><label class="f">${t("vac.headcount")}<input class="input" id="vf-n" type="number" min="1" value="1"></label>
      <label class="f">${t("vac.region")}<input class="input" id="vf-region" placeholder="${t("vac.region_ph")}"></label></div>
    <div class="grid2"><label class="f">${t("vac.salary")}<input class="input" id="vf-salary" placeholder="${t("vac.salary_ph")}"></label>
      <label class="f">${t("vac.schedule")}<input class="input" id="vf-sched" placeholder="${t("vac.schedule_ph")}"></label></div>
    <label class="f">${t("vac.industry")}<input class="input" id="vf-ind" placeholder="${t("vac.industry_ph")}"></label>
    <label class="f">${t("vac.requirements")}<textarea class="input" id="vf-req" rows="3" placeholder="${t("vac.requirements_ph")}"></textarea></label>
    <label class="f">${t("vac.notes")}<textarea class="input" id="vf-notes" rows="2"></textarea></label>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="vf-go">${t("vac.generate")}</button>`);
  $("#vf-go", m).onclick = async (e) => {
    const role = $("#vf-role").value.trim(); if (role.length < 2) return $("#vf-role").focus();
    const body = {role, headcount: +$("#vf-n").value || 1, region: $("#vf-region").value, industry: $("#vf-ind").value, salary: $("#vf-salary").value,
      schedule: $("#vf-sched").value, requirements: $("#vf-req").value, notes: $("#vf-notes").value};
    if (await act(e.currentTarget, () => api("/api/vacancies/create", {body}))) { closeModal(); pageVacancies(); toast(t("prop.ready")); }
  };
}
function knowledgeModal() {
  const m = modal(t("vac.knowledge"), `<div class="muted small">${t("know.sub")}</div>
    <textarea class="input" id="kn-text" rows="5" placeholder="${t("know.ph")}"></textarea>
    <label class="f">${t("know.files")}<span class="hint">PDF, DOCX, TXT, PNG/JPG · ≤10 MB · ≤5</span><input type="file" id="kn-files" multiple accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"></label>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="kn-go">${t("know.go")}</button>`);
  $("#kn-go", m).onclick = async (e) => {
    const files = await Promise.all([...$("#kn-files").files].slice(0, 5).map((f) => new Promise((res, rej) => {
      const r = new FileReader(); r.onload = () => res({name: f.name, data_b64: r.result}); r.onerror = rej; r.readAsDataURL(f);
    })));
    const instruction = $("#kn-text").value.trim();
    if (!instruction && !files.length) return $("#kn-text").focus();
    if (await act(e.currentTarget, () => api("/api/setup/propose", {body: {instruction, files}}))) { closeModal(); pageVacancies(); toast(t("prop.ready")); }
  };
}
async function vacancyDetail(slug) {
  const m = modal(t("vac.details"), `<div class="empty">${t("common.loading")}</div>`,
    `<button class="btn" data-close>${t("common.close")}</button><button class="btn primary" id="vd-edit">${t("ve.edit")}</button>`, "wide");
  $("#vd-edit", m).onclick = () => vacancyEdit(slug, true);
  let v;
  try { v = await api("/api/vacancies/" + encodeURIComponent(slug)); } catch (e) { closeModal(); return toast(errText(e), "bad"); }
  if (!m.isConnected) return;
  $(".modal-h h2", m).textContent = v.title;
  const li = (arr, f) => arr.length ? `<ul class="clean pts">${arr.map((x) => `<li>${f(x)}</li>`).join("")}</ul>` : `<div class="faint">—</div>`;
  $(".modal-b", m).innerHTML = `<dl class="kv"><dt>${t("vac.salary")}</dt><dd>${esc(v.salary_text || "—")}</dd><dt>${t("vac.region")}</dt><dd>${esc(v.location_text || "—")}</dd><dt>${t("vac.schedule")}</dt><dd>${esc(v.schedule || "—")}</dd>
      <dt>${t("vac.thresholds")}</dt><dd>${t("vac.thr", {s: v.thresholds?.shortlist ?? "—", r: v.thresholds?.reserve ?? "—"})}</dd></dl>
    ${v.description ? `<div style="white-space:pre-wrap" class="muted">${esc(v.description)}</div>` : ""}
    ${(v.duties || []).length ? `<h3>${t("vac.duties")}</h3>${li(v.duties, esc)}` : ""}
    <h3>${t("vac.must")}</h3>${li(v.must_have_all, esc)}
    <h3>${t("vac.criteria")}</h3>${li(v.criteria || [], (k) => `<b>${esc(k.title)}</b> <span class="faint">· ${t("vac.weight")} ${k.weight}</span>${k.rubric ? `<div class="small muted">${esc(k.rubric)}</div>` : ""}`)}
    <h3>${t("vac.tests")}</h3>${li(v.test || [], (q) => esc(q.question))}
    <div class="notice small">${t("vac.edit_hint")}</div>`;
}
// Vakansiyani forma orqali tahrirlash: GET → forma → POST (qisman). fromDetail — saqlangach batafsil oyna qayta ochiladi.
async function vacancyEdit(slug, fromDetail = false) {
  const url = "/api/vacancies/" + encodeURIComponent(slug);
  const m = modal(t("ve.title"), `<div class="empty">${t("common.loading")}</div>`,
    `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="ve-save">${t("common.save")}</button>`, "wide");
  let v;
  try { v = await api(url); } catch (e) { closeModal(); return toast(errText(e), "bad"); }
  if (!m.isConnected) return;
  const sal = v.salary || {}, thr = v.thresholds || {};
  const inp = (id, val, extra = "") => `<input class="input" id="${id}" value="${esc(val ?? "")}" ${extra}>`;
  const area = (id, arr, rows = 3) => `<textarea class="input" id="${id}" rows="${rows}">${esc((arr || []).join("\n"))}</textarea>`;
  const MUST_F = [{k: "id", type: "hidden"}, {k: "text", ph: t("co.must_text")}, {k: "ask", ph: t("co.must_ask"), w: "minmax(0,2fr)"}];
  const SCR_F = [{k: "id", type: "hidden"}, {k: "ask", ph: t("co.screen_ask")}];
  $(".modal-b", m).innerHTML = `
    <div class="grid2"><label class="f">${t("ve.name")}${inp("ve-title", v.title, 'maxlength="120"')}</label>
      <label class="f">${t("ve.status")}<select class="input" id="ve-status">${["open", "paused", "closed"].map((s) => opt(s, t("vac.s_" + s), s === v.status)).join("")}</select></label></div>
    <div class="grid2"><label class="f">${t("vac.region")}${inp("ve-loc", v.location, `placeholder="${esc(t("ve.location_ph"))}"`)}
        ${v.location_text ? `<span class="hint">${esc(t("ve.location_now", {a: v.location_text}))}</span>` : ""}</label>
      <label class="f">${t("vac.schedule")}${inp("ve-sched", v.schedule, `placeholder="${esc(t("vac.schedule_ph"))}"`)}</label></div>
    <div class="col"><b>${t("vac.salary")}</b>
      <div class="grid3"><label class="f">${t("ve.sal_min")}${inp("ve-smin", sal.min, 'type="number" min="0" step="1"')}</label>
        <label class="f">${t("ve.sal_max")}${inp("ve-smax", sal.max, 'type="number" min="0" step="1"')}</label>
        <label class="f">${t("ve.currency")}${inp("ve-cur", sal.currency, 'maxlength="20"')}</label></div>
      <label class="f">${t("ve.sal_note")}${inp("ve-snote", sal.note)}</label></div>
    <label class="f">${t("ve.description")}<textarea class="input" id="ve-desc" rows="3">${esc(v.description || "")}</textarea></label>
    <div class="grid2"><label class="f">${t("vac.duties")}<span class="hint">${t("ve.lines_hint")}</span>${area("ve-duties", v.duties, 4)}</label>
      <label class="f">${t("ve.conditions")}<span class="hint">${t("ve.lines_hint")}</span>${area("ve-cond", v.conditions, 4)}</label></div>
    <label class="f">${t("ve.aliases")}<span class="hint">${t("ve.aliases_hint")}</span>${area("ve-alias", v.aliases, 2)}</label>
    <div class="col"><b>${t("vac.must")}</b><span class="small faint">${t("ve.must_hint")}</span>${rowsHtml("ve-must", MUST_F, v.must_have, t("co.must_add"))}</div>
    <div class="col"><b>${t("co.screening")}</b>${rowsHtml("ve-scr", SCR_F, v.screening, t("co.screen_add"))}</div>
    <div class="col"><b>${t("vac.thresholds")}</b>
      <div class="grid2"><label class="f">${t("ve.shortlist")}${inp("ve-ths", thr.shortlist, 'type="number" min="0" max="100" step="1"')}</label>
        <label class="f">${t("ve.reserve")}${inp("ve-thr", thr.reserve, 'type="number" min="0" max="100" step="1"')}</label></div></div>`;
  bindRows(m);
  $("#ve-save", m).onclick = async (e) => {
    const val = (id) => $("#" + id, m).value;
    const lines = (id) => val(id).split("\n").map((s) => s.trim()).filter(Boolean);
    const num = (id) => { const s = val(id).trim(); return s === "" ? null : Math.round(+s); };
    const title = val("ve-title").trim();
    if (!title) return $("#ve-title", m).focus();
    const thresholds = {};
    if (val("ve-ths").trim() !== "") thresholds.shortlist = +val("ve-ths");
    if (val("ve-thr").trim() !== "") thresholds.reserve = +val("ve-thr");
    const body = {title, status: val("ve-status"), location: val("ve-loc"), schedule: val("ve-sched"),
      salary: {min: num("ve-smin"), max: num("ve-smax"), currency: val("ve-cur").trim(), note: val("ve-snote").trim()},
      description: val("ve-desc"), duties: lines("ve-duties"), conditions: lines("ve-cond"), aliases: lines("ve-alias"),
      must_have: readRows("ve-must", m), screening: readRows("ve-scr", m), thresholds};
    if (!(await act(e.currentTarget, () => api(url, {body}), t("ve.saved")))) return;
    closeModal();
    if (body.status !== v.status) { try { S.me = await api("/api/me"); } catch (err) { /* keyingi yuklashda yangilanadi */ } }
    if (S.page === "vacancies") pageVacancies();
    if (fromDetail) vacancyDetail(slug);
  };
}

// ------------------------------------------------------------------ 2.8.0: rollar (universal agent)
const ROLE_LANGS = ["uz", "ru", "en"];                       // uz_cyrl o'zbekcha lotindan avtomatik
const REC_KINDS = ["lead", "order", "booking", "task", "complaint", "request"];
const REC_ICON = {lead: "🆕", order: "🛒", booking: "📅", task: "📝", complaint: "⚠️", request: "📨"};
const ROLE_LISTS = ["can", "cannot", "collect", "handoff_when"];
function roleTitle(r) {
  const n = r && r.name;
  if (!n) return r?.slug || "—";
  if (typeof n === "string") return n;
  return n[S.lang] || (S.lang === "uz_cyrl" && n.uz ? toCyrillic(n.uz) : "") || n.uz || n.en || n.ru || Object.values(n)[0] || r.slug;
}
const chatStatusBadge = (s) => `<span class="badge ${s === "open" ? "ok" : s === "handoff" ? "warn" : ""}">${t("rc.s_" + s)}</span>`;
async function pageRoles() {
  if (S.locked) return go("#/home");     // 3.8.3: berilgan dasturda rollar paketdagidek, sahifa yo'q
  const tab = ["chats", "items"].includes(S.param) ? S.param : "roles";
  const c = $("#content");
  c.className = "content" + (tab === "chats" ? " flush" : "");
  const tabs = `<div class="seg role-tabs">${[["roles", t("roles.tab_roles")], ["chats", t("roles.tab_chats")], ["items", t("roles.tab_items")]]
    .map(([k, l]) => `<button data-rt="${k}" class="${k === tab ? "on" : ""}">${l}</button>`).join("")}</div>`;
  c.innerHTML = tab === "chats" ? `<div class="role-flush"><div class="role-bar">${tabs}</div><div id="role-body" class="role-split"></div></div>`
    : `<div class="col gap-lg">${tabs}<div id="role-body"><div class="empty">${t("common.loading")}</div></div></div>`;
  $$("[data-rt]", c).forEach((b) => b.onclick = () => go(b.dataset.rt === "roles" ? "#/roles" : "#/roles/" + b.dataset.rt));
  try {
    S.roles = await api("/api/roles");
    if (tab === "roles") rolesTab(); else if (tab === "chats") await roleChatsTab(); else await roleItemsTab();
  } catch (e) { $("#role-body").innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; }
}
function rolesTab() {
  const R = S.roles, on = R.roles.filter((r) => r.enabled);
  const rt = R.routing || {};
  const roleOpts = (sel, withAuto) => (withAuto ? opt("", t("roles.route_auto"), !sel) : "") + on.map((r) => opt(r.slug, roleTitle(r), r.slug === sel)).join("");
  const chLabel = (ch) => t("ch." + ch) === "ch." + ch ? ch : t("ch." + ch);
  $("#role-body").innerHTML = `<div class="col gap-lg">
    <div class="notice small">${t("roles.explain")} ${guideBtn("roles")}</div>
    <div class="card"><div class="card-h"><h2 class="grow">${t("roles.routing")}</h2>${on.length < 2 ? `<span class="badge">${t("roles.only_one")}</span>` : ""}</div>
      <div class="card-b col"><div class="grid2">
        <label class="f">${t("roles.default")}<select class="input" id="rt-def">${roleOpts(rt.default)}</select><span class="hint">${t("roles.default_hint")}</span></label>
        <div class="col">${R.channels.map((ch) => `<label class="f">${t("roles.channel_role", {ch: esc(chLabel(ch))})}<select class="input" data-rch="${esc(ch)}">${roleOpts((rt.channels || {})[ch], true)}</select></label>`).join("")}</div></div>
        <label class="row"><span class="switch"><input type="checkbox" id="rt-ai" ${rt.ai !== false ? "checked" : ""}><span></span></span>${t("roles.route_ai")}</label>
        <span class="hint">${t("roles.route_hint")}</span>
        <div class="row"><button class="btn primary sm" id="rt-save">${t("common.save")}</button></div></div></div>
    <div class="row between wrap"><div class="row wrap"><button class="btn primary" id="rl-gen">${icon("spark").replace("<svg", '<svg width="15" height="15"')} ${t("roles.new_ai")}</button>
      <button class="btn" id="rl-new">${t("roles.new_blank")}</button></div><span class="faint small">${t("roles.count", {n: R.roles.length, max: R.max})}</span></div>
    <div class="vacs roles-grid">${R.roles.map(roleCard).join("")}</div></div>`;
  $("#rt-save").onclick = async (e) => {
    const channels = {};
    $$("[data-rch]").forEach((s) => { if (s.value) channels[s.dataset.rch] = s.value; });
    if (await act(e.currentTarget, () => api("/api/roles-routing", {body: {default: $("#rt-def").value, ai: $("#rt-ai").checked, channels}}), t("common.saved"))) pageRoles();
  };
  $("#rl-gen").onclick = roleWizard;
  $("#rl-new").onclick = () => roleEditor(null, {slug: "", name: {uz: ""}, records: ["request"], max_turns: 40});
  $$(".role-card").forEach((el) => {
    const slug = el.dataset.slug, r = R.roles.find((x) => x.slug === slug);
    $("[data-on]", el).onchange = async (e) => {
      const want = e.target.checked;
      if (!await act(null, () => api(`/api/roles/${encodeURIComponent(slug)}/enabled`, {body: {enabled: want}}), want ? t("roles.enabled_toast") : t("roles.disabled_toast"))) e.target.checked = !want;
      else { pageRoles(); refreshNav(); }
    };
    $$("[data-ra]", el).forEach((b) => b.onclick = (e) => roleAction(r, b.dataset.ra, e.currentTarget));
  });
}
function roleCard(r) {
  const k = r.counts || {};
  const kind = r.hr ? `<span class="badge acc">HR</span>` : r.builtin ? `<span class="badge info">${t(r.modified ? "roles.modified" : "roles.builtin")}</span>` : `<span class="badge">${t("roles.custom")}</span>`;
  return `<div class="card role-card ${r.enabled ? "" : "off"}" data-slug="${esc(r.slug)}"><div class="card-b col">
    <div class="row between"><b class="grow ellipsis">${esc(roleTitle(r))}</b>${kind}<span class="switch" title="${t(r.enabled ? "roles.turn_off" : "roles.turn_on")}"><input type="checkbox" data-on ${r.enabled ? "checked" : ""}><span></span></span></div>
    <div class="small muted role-goal">${esc(r.hr ? t("roles.hr_goal") : r.goal || "—")}</div>
    ${r.records?.length ? `<div class="chips">${r.records.map((x) => `<span class="chip">${REC_ICON[x] || ""} ${t("rk." + x)}</span>`).join("")}</div>` : ""}
    <div class="stats"><div><b>${k.open || 0}</b>${t("roles.st_open")}</div><div><b>${k.handoff || 0}</b>${t("roles.st_handoff")}</div><div><b>${k.items_new || 0}</b>${t("roles.st_items")}</div></div>
    <div class="row wrap"><button class="btn sm" data-ra="edit">${t("roles.edit")}</button>${r.hr ? "" : `<button class="btn sm" data-ra="test">${t("roles.test")}</button><button class="btn sm ghost" data-ra="copy">${t("roles.copy")}</button>`}
      ${r.hr ? "" : r.builtin ? (r.modified ? `<button class="btn sm ghost" data-ra="reset">${t("roles.reset")}</button>` : "") : `<button class="btn sm ghost bad" data-ra="delete">${t("common.delete")}</button>`}</div></div></div>`;
}
async function roleAction(r, a, btn) {
  const slug = encodeURIComponent(r.slug);
  if (a === "edit") { const full = await act(btn, () => api(`/api/roles/${slug}`)); if (full) roleEditor(full); return; }
  if (a === "test") { const full = await act(btn, () => api(`/api/roles/${slug}`)); if (full) roleSandbox(full); return; }
  if (a === "copy") { const res = await act(btn, () => api(`/api/roles/${slug}/copy`, {body: {}}), t("roles.copied")); if (res) pageRoles(); return; }
  const reset = a === "reset";
  if (!await confirmBox(esc(t(reset ? "roles.reset_q" : "roles.delete_q", {name: roleTitle(r)})), reset ? t("roles.reset") : t("common.delete"), !reset)) return;
  if (await act(btn, () => api(`/api/roles/${slug}`, {method: "DELETE"}), reset ? t("roles.reset_done") : t("roles.deleted"))) pageRoles();
}
function roleForm(r) {
  const names = typeof r.name === "string" ? {uz: r.name} : (r.name || {});
  const lines = (k) => esc((r[k] || []).join("\n"));
  const ta = (k, rows = 3) => `<label class="f">${t("rf." + k)}<textarea class="input" data-rf="${k}" rows="${rows}">${ROLE_LISTS.includes(k) ? lines(k) : esc(r[k] || "")}</textarea><span class="hint">${t("rf." + k + "_hint")}</span></label>`;
  return `<div class="col">
    <div class="grid3">${ROLE_LANGS.map((l) => `<label class="f">${t("rf.name")} · ${l.toUpperCase()}<input class="input" data-rn="${l}" maxlength="80" value="${esc(names[l] || "")}"></label>`).join("")}</div>
    <div class="grid2">${ta("goal", 2)}${ta("audience", 2)}</div>
    <div class="grid2">${ta("tone", 2)}${ta("greeting", 2)}</div>
    ${ta("persona", 3)}
    <div class="grid2">${ta("can", 5)}${ta("cannot", 5)}</div>
    <div class="grid2">${ta("collect", 4)}${ta("handoff_when", 4)}</div>
    <label class="f">${t("rf.records")}<div class="chips">${REC_KINDS.map((k) => `<label class="chip check-chip"><input type="checkbox" data-rk="${k}" ${(r.records || []).includes(k) ? "checked" : ""}> ${REC_ICON[k]} ${t("rk." + k)}</label>`).join("")}</div><span class="hint">${t("rf.records_hint")}</span></label>
    <div class="grid2"><label class="f">${t("rf.keywords")}<input class="input" data-rf="keywords" value="${esc((r.keywords || []).join(", "))}"><span class="hint">${t("rf.keywords_hint")}</span></label>
      <label class="f">${t("rf.max_turns")}<input class="input" type="number" min="4" max="200" data-rf="max_turns" value="${r.max_turns || 40}"><span class="hint">${t("rf.max_turns_hint")}</span></label></div>
    ${ta("faq", 6)}</div>`;
}
function readRoleForm(m, base) {
  const name = {};
  $$("[data-rn]", m).forEach((i) => { if (i.value.trim()) name[i.dataset.rn] = i.value.trim(); });
  if (name.uz) name.uz_cyrl = toCyrillic(name.uz);
  const out = {...base, name};
  $$("[data-rf]", m).forEach((i) => {
    const k = i.dataset.rf;
    if (ROLE_LISTS.includes(k)) out[k] = i.value.split("\n").map((s) => s.trim()).filter(Boolean);
    else if (k === "keywords") out[k] = i.value.split(/[,\n]/).map((s) => s.trim().toLowerCase()).filter(Boolean);
    else if (k === "max_turns") out[k] = Math.max(4, Math.min(200, +i.value || 40));
    else out[k] = i.value.trim();
  });
  out.records = $$("[data-rk]", m).filter((i) => i.checked).map((i) => i.dataset.rk);
  return out;
}
function slugFrom(s) {
  const map = {"ʻ": "", "ʼ": "", "'": "", "‘": "", "’": "", "`": ""};
  return (s || "").toLowerCase().replace(/[ʻʼ'‘’`]/g, (ch) => map[ch]).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
}
function roleEditor(full, draft) {
  const isNew = !full, r = full || draft;
  if (r.hr) {
    const m = modal(esc(roleTitle(r)), `<div class="col"><div class="notice small">${t("roles.hr_note")}</div>
      <label class="f">${t("rf.keywords")}<input class="input" id="hr-kw" value="${esc((r.keywords || []).join(", "))}"><span class="hint">${t("rf.keywords_hint")}</span></label></div>`,
      `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="re-save">${t("common.save")}</button>`);
    $("#re-save", m).onclick = async (e) => {
      const keywords = $("#hr-kw", m).value.split(/[,\n]/).map((s) => s.trim().toLowerCase()).filter(Boolean);
      if (await act(e.currentTarget, () => api(`/api/roles/${encodeURIComponent(r.slug)}`, {method: "PUT", body: {role: {...r, keywords}}}), t("common.saved"))) { closeModal(); pageRoles(); }
    };
    return;
  }
  let mode = "form";
  const yamlNow = r.yaml || "";
  const m = modal(isNew ? t("roles.new_title") : t("roles.edit_title", {name: esc(roleTitle(r))}),
    `<div class="col"><div class="row between wrap"><div class="seg" id="re-mode"><button data-m="form" class="on">${t("roles.mode_form")}</button><button data-m="yaml">YAML</button></div>
      ${isNew ? `<label class="f row" style="gap:8px">${t("rf.slug")}<input class="input sm" id="re-slug" maxlength="40" value="${esc(r.slug || "")}" placeholder="savdo-2"></label>` : `<span class="faint small">${esc(r.slug)}</span>`}</div>
      <div id="re-form">${roleForm(r)}</div><div id="re-yaml" class="hidden"><textarea class="input mono" id="re-y" rows="22" spellcheck="false">${esc(yamlNow)}</textarea><span class="hint">${t("roles.yaml_hint")}</span></div>
      <div class="notice small">${t("roles.limits_note")}</div></div>`,
    `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn" id="re-test">${t("roles.test")}</button>
     ${isNew ? `<label class="row small"><span class="switch"><input type="checkbox" id="re-on" checked><span></span></span>${t("roles.enable_now")}</label>` : ""}
     <button class="btn primary" id="re-save">${t("common.save")}</button>`, "wide");
  const slugIn = $("#re-slug", m);
  if (slugIn) {
    let touched = !!r.slug;
    slugIn.oninput = () => { touched = true; };
    $("[data-rn=uz]", m).addEventListener("input", (e) => { if (!touched) slugIn.value = slugFrom(e.target.value); });
  }
  const collect = () => {
    if (mode === "yaml") return {yaml: $("#re-y", m).value};
    const role = readRoleForm(m, {...r});
    delete role.yaml; delete role.title; delete role.enabled; delete role.builtin; delete role.modified; delete role.counts;
    if (isNew) role.slug = (slugIn?.value || "").trim() || slugFrom(role.name.uz || role.name.en || role.name.ru);
    return {role};
  };
  $$("[data-m]", $("#re-mode", m)).forEach((b) => b.onclick = async () => {
    if (b.dataset.m === mode) return;
    if (b.dataset.m === "yaml") {   // forma → YAML: server bilan bir xil ko'rinishda
      const body = collect();
      const y = await act(b, () => api("/api/roles-yaml", {body}));
      if (!y) return;
      $("#re-y", m).value = y.yaml;
    } else {
      const res = await act(b, () => api("/api/roles-yaml", {body: {yaml: $("#re-y", m).value}}));
      if (!res) return;
      $("#re-form", m).innerHTML = roleForm(res.role);
      if (slugIn && res.role.slug) slugIn.value = res.role.slug;
    }
    mode = b.dataset.m;
    $$("[data-m]", $("#re-mode", m)).forEach((x) => x.classList.toggle("on", x.dataset.m === mode));
    $("#re-form", m).classList.toggle("hidden", mode !== "form");
    $("#re-yaml", m).classList.toggle("hidden", mode !== "yaml");
  });
  $("#re-test", m).onclick = async (e) => {
    const body = collect();
    const res = await act(e.currentTarget, () => api("/api/roles-yaml", {body}));
    if (res) roleSandbox(res.role, () => roleEditor(full, {...res.role, yaml: res.yaml}));
  };
  $("#re-save", m).onclick = async (e) => {
    const body = collect();
    const path = isNew ? "/api/roles" : `/api/roles/${encodeURIComponent(r.slug)}`;
    if (isNew) body.enabled = $("#re-on", m).checked;
    if (await act(e.currentTarget, () => api(path, {method: isNew ? "POST" : "PUT", body}), t("common.saved"))) { closeModal(); pageRoles(); }
  };
}
function roleWizard() {
  const m = modal(t("roles.new_ai"), `<div class="col"><p class="muted small" style="margin:0">${t("roles.ai_intro")}</p>
    <textarea class="input" id="rw-d" rows="6" maxlength="3000" placeholder="${esc(t("roles.ai_ph"))}"></textarea>
    <div class="chips">${["ai_ex1", "ai_ex2", "ai_ex3"].map((k) => `<button class="btn sm ghost" data-ex="${k}">${esc(t("roles." + k).split(":")[0])}</button>`).join("")}</div>
    <span class="hint">${t("roles.ai_cost")}</span></div>`,
    `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="rw-go">${icon("spark").replace("<svg", '<svg width="15" height="15"')} ${t("roles.ai_make")}</button>`);
  $$("[data-ex]", m).forEach((b) => b.onclick = () => { $("#rw-d", m).value = t("roles." + b.dataset.ex); });
  $("#rw-go", m).onclick = async (e) => {
    const d = $("#rw-d", m).value.trim();
    if (d.length < 10) { toast(t("roles.ai_short"), "bad"); return; }
    const res = await act(e.currentTarget, () => api("/api/roles-generate", {body: {description: d}}));
    if (res) { toast(t("roles.ai_ready"), "ok"); roleEditor(null, {...res.role, yaml: res.yaml}); }
  };
}
function roleSandbox(r, back) {
  const dialog = [];
  const m = modal(t("roles.test_title", {name: esc(roleTitle(r))}), `<div class="col">
    <div class="notice small">${t("roles.test_note")}</div>
    <div class="chat sandbox" id="sb-chat"><div class="empty small">${t("roles.test_empty")}</div></div>
    <div class="row"><textarea class="input grow" id="sb-in" rows="2" placeholder="${esc(t("roles.test_ph"))}"></textarea><button class="btn primary" id="sb-send">${t("chat.send")}</button></div></div>`,
    `${back ? `<button class="btn" id="sb-back">${t("roles.back_edit")}</button>` : ""}<button class="btn" id="sb-reset">${t("roles.test_reset")}</button><button class="btn" data-close>${t("common.close")}</button>`, "wide");
  const box = $("#sb-chat", m);
  const draw = (extra = "") => {
    box.innerHTML = dialog.map((d) => `<div class="msg ${d.direction === "in" ? "candidate" : "agent"}">${esc(d.text)}${d.note ? `<div class="k">${d.note}</div>` : ""}</div>`).join("") + extra;
    box.scrollTop = box.scrollHeight;
  };
  const send = async () => {
    const inp = $("#sb-in", m), text = inp.value.trim();
    if (!text) return;
    inp.value = "";
    dialog.push({direction: "in", text});
    draw(`<div class="msg agent faint"><i class="spin"></i> ${t("chat.thinking")}</div>`);
    const body = r.slug && !back ? {slug: r.slug, dialog} : {role: r, dialog};
    const res = await act(null, () => api("/api/roles-test", {body: {...body, dialog: dialog.map(({direction, text: x}) => ({direction, text: x}))}}));
    if (!res) { dialog.pop(); inp.value = text; draw(); return; }
    const notes = [];
    (res.records || []).forEach((x) => notes.push(`${REC_ICON[x.kind] || ""} ${esc(t("rk." + x.kind))}: ${esc(x.title)}`));
    if (res.transfer_to) notes.push(esc(t("roles.would_transfer", {role: res.transfer_to})));
    if (res.handoff) notes.push(esc(t("roles.would_handoff", {why: res.handoff_reason || "—"})));
    if (res.done) notes.push(esc(t("roles.would_close")));
    dialog.push({direction: "out", text: res.reply || "…", note: notes.join("<br>")});
    draw();
  };
  $("#sb-send", m).onclick = send;
  $("#sb-in", m).onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
  $("#sb-reset", m).onclick = () => { dialog.length = 0; box.innerHTML = `<div class="empty small">${t("roles.test_empty")}</div>`; };
  if (back) $("#sb-back", m).onclick = back;
}
async function roleChatsTab() {
  S.rcf = S.rcf || {role: "", status: ""};
  const body = $("#role-body");
  const roles = S.roles.roles;
  body.innerHTML = `<div class="list"><div class="list-f">
      <select class="input" id="rc-role">${opt("", t("roles.all_roles"), !S.rcf.role)}${roles.filter((r) => !r.hr).map((r) => opt(r.slug, roleTitle(r), r.slug === S.rcf.role)).join("")}</select>
      <div class="stage-tabs" id="rc-st">${["", "open", "handoff", "closed"].map((s) => `<button data-s="${s}" class="${s === S.rcf.status ? "on" : ""}">${s ? t("rc.s_" + s) : t("common.all")}</button>`).join("")}</div></div>
      <div class="items" id="rc-items"><div class="empty">${t("common.loading")}</div></div></div>
    <div class="detail" id="rc-detail"><div class="empty">${t("rc.pick")}</div></div>`;
  $("#rc-role").onchange = (e) => { S.rcf.role = e.target.value; roleChatsTab(); };
  $$("#rc-st button").forEach((b) => b.onclick = () => { S.rcf.status = b.dataset.s; roleChatsTab(); });
  let d;
  try { d = await api(`/api/role-chats?role=${encodeURIComponent(S.rcf.role)}&status=${S.rcf.status}`); }
  catch (e) { $("#rc-items").innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  const titles = Object.fromEntries(roles.map((r) => [r.slug, roleTitle(r)]));
  $("#rc-items").innerHTML = d.chats.length ? d.chats.map((ch) => `<div class="ci ${ch.id === S.rchat ? "on" : ""}" data-id="${ch.id}">${avatar(ch)}
      <div style="min-width:0"><div class="nm ellipsis">${esc(ch.name || (ch.username ? "@" + ch.username : "#" + ch.id))}</div>
        <div class="sub ellipsis">${esc(titles[ch.role] || ch.role)} · ${esc(ch.last_text || "")}</div></div>
      <div class="col" style="align-items:flex-end;gap:4px">${chatStatusBadge(ch.status)}<span class="faint small">${fmtTime(ch.updated_at)}</span></div></div>`).join("")
    : `<div class="empty"><b>${t("rc.none")}</b>${roles.filter((r) => r.enabled).length < 2 ? t("rc.none_hint") : ""}</div>`;
  $$("#rc-items .ci").forEach((el) => el.onclick = () => { S.rchat = +el.dataset.id; $$("#rc-items .ci").forEach((x) => x.classList.toggle("on", x === el)); roleChatDetail(S.rchat); });
  if (S.rchat && d.chats.some((x) => x.id === S.rchat)) roleChatDetail(S.rchat);
}
async function roleChatDetail(id) {
  const box = $("#rc-detail");
  box.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let d;
  try { d = await api(`/api/role-chats/${id}`); } catch (e) { box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  const ch = d.chat;
  const kind = {in: "candidate", out: "agent", manager: "hr"};
  const who = {in: "", out: "AI", manager: t("rc.manager")};
  box.innerHTML = `<div class="d-head">${avatar(ch, "lg")}<div class="grow" style="min-width:0"><div class="row wrap"><h2 style="margin:0">${esc(ch.name || "#" + ch.id)}</h2>${chatStatusBadge(ch.status)}${ch.ai_paused ? `<span class="badge warn">${t("rc.ai_paused")}</span>` : ""}</div>
      <div class="facts"><span>${esc(d.role_title)}</span>${ch.username ? `<span>@${esc(ch.username)}</span>` : ""}<span>${esc(t("ch." + ch.channel) === "ch." + ch.channel ? ch.channel : t("ch." + ch.channel))}</span><span>${t("rc.turns", {n: ch.turns})}</span></div>
      ${ch.note ? `<div class="notice warn small" style="margin-top:8px">${esc(ch.note)}</div>` : ""}</div></div>
    <div class="d-actions"><button class="btn sm ${ch.ai_paused ? "primary" : ""}" id="rc-pause">${icon(ch.ai_paused ? "play" : "pause").replace("<svg", '<svg width="14" height="14"')} ${t(ch.ai_paused ? "rc.ai_resume" : "rc.ai_pause")}</button>
      <a class="btn sm ghost" href="/api/role-chats/${ch.id}/export" download>${icon("dl").replace("<svg", '<svg width="14" height="14"')} ${t("rc.export")}</a>
      <button class="btn sm ghost bad" id="rc-del">${t("rc.delete")}</button></div>
    <div class="d-body"><div class="chat">${d.messages.map((x) => `<div class="msg ${kind[x.direction] || "candidate"}">${who[x.direction] ? `<div class="k">${who[x.direction]}</div>` : ""}${esc(x.text)}<div class="t">${fmtTime(x.created_at)}</div></div>`).join("") || `<div class="empty">${t("rc.no_msgs")}</div>`}</div>
      ${d.items.length ? `<h3 style="margin:18px 0 8px">${t("roles.tab_items")}</h3>${d.items.map(itemRow).join("")}` : ""}</div>
    ${d.can_send ? `<div class="composer"><textarea class="input grow" id="rc-text" rows="2" placeholder="${esc(t("rc.reply_ph"))}"></textarea><button class="btn primary" id="rc-send">${t("chat.send")}</button></div>`
      : `<div class="composer"><div class="notice warn small grow">${t("rc.cant_send")}</div></div>`}`;
  const body = $(".d-body", box); body.scrollTop = body.scrollHeight;
  bindItemRows(box, () => roleChatDetail(id));
  $("#rc-pause").onclick = async (e) => { if (await act(e.currentTarget, () => api(`/api/role-chats/${id}/pause`, {body: {paused: !ch.ai_paused}}), t(ch.ai_paused ? "rc.resumed" : "rc.paused"))) roleChatsTab(); };
  $("#rc-del").onclick = async () => {
    if (!await confirmBox(t("rc.delete_q"), t("rc.delete"), true)) return;
    if (await act(null, () => api(`/api/role-chats/${id}`, {method: "DELETE"}), t("rc.deleted"))) { S.rchat = null; roleChatsTab(); }
  };
  if ($("#rc-send")) {
    const send = async (e) => {
      const ta = $("#rc-text"), text = ta.value.trim();
      if (!text) return;
      if (await act($("#rc-send"), () => api(`/api/role-chats/${id}/message`, {body: {text}}), t("rc.sent"))) roleChatDetail(id);
    };
    $("#rc-send").onclick = send;
    $("#rc-text").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
  }
}
function itemRow(it) {
  return `<div class="ritem" data-iid="${it.id}"><div class="ritem-ic">${REC_ICON[it.kind] || "•"}</div>
    <div class="grow" style="min-width:0"><div class="row wrap"><b>${esc(it.title)}</b><span class="badge">${t("rk." + it.kind)}</span><span class="faint small">${fmtTime(it.created_at)}</span></div>
      ${it.details ? `<div class="small">${esc(it.details)}</div>` : ""}${it.contact ? `<div class="small muted">${t("ri.contact")}: ${esc(it.contact)}</div>` : ""}</div>
    <div class="seg sm">${["new", "done", "cancelled"].map((s) => `<button data-is="${s}" class="${it.status === s ? "on" : ""}">${t("ri.s_" + s)}</button>`).join("")}</div></div>`;
}
function bindItemRows(root, reload) {
  $$(".ritem", root).forEach((el) => $$("[data-is]", el).forEach((b) => b.onclick = async () => {
    if (b.classList.contains("on")) return;
    if (await act(null, () => api(`/api/role-items/${el.dataset.iid}/status`, {body: {status: b.dataset.is}}))) reload();
  }));
}
async function roleItemsTab() {
  S.rif = S.rif || {status: "new", role: ""};
  const roles = S.roles.roles.filter((r) => !r.hr);
  const box = $("#role-body");
  box.innerHTML = `<div class="card"><div class="card-h"><div class="seg" id="ri-st">${["new", "done", "cancelled", ""].map((s) => `<button data-s="${s}" class="${s === S.rif.status ? "on" : ""}">${s ? t("ri.s_" + s) : t("common.all")}</button>`).join("")}</div>
      <span class="grow"></span><select class="input sm" id="ri-role" style="max-width:220px">${opt("", t("roles.all_roles"), !S.rif.role)}${roles.map((r) => opt(r.slug, roleTitle(r), r.slug === S.rif.role)).join("")}</select></div>
    <div class="card-b" id="ri-list"><div class="empty">${t("common.loading")}</div></div></div>`;
  $$("#ri-st button").forEach((b) => b.onclick = () => { S.rif.status = b.dataset.s; roleItemsTab(); });
  $("#ri-role").onchange = (e) => { S.rif.role = e.target.value; roleItemsTab(); };
  let d;
  try { d = await api(`/api/role-items?status=${S.rif.status}&role=${encodeURIComponent(S.rif.role)}`); }
  catch (e) { $("#ri-list").innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  const titles = Object.fromEntries(S.roles.roles.map((r) => [r.slug, roleTitle(r)]));
  $("#ri-list").innerHTML = d.items.length ? d.items.map((it) => itemRow(it).replace('<div class="seg sm">',
    `<div class="col" style="align-items:flex-end;gap:6px"><span class="faint small">${esc(titles[it.role] || it.role)}</span>${it.chat_id ? `<button class="btn sm ghost" data-chat="${it.chat_id}">${t("ri.open_chat")}</button>` : ""}</div><div class="seg sm">`)).join("")
    : `<div class="empty"><b>${t("ri.none")}</b>${t("ri.none_hint")}</div>`;
  bindItemRows($("#ri-list"), roleItemsTab);
  $$("[data-chat]", $("#ri-list")).forEach((b) => b.onclick = () => { S.rchat = +b.dataset.chat; S.rcf = {role: "", status: ""}; go("#/roles/chats"); });
}

// ------------------------------------------------------------------ sozlamalar
const SET_TABS = ["ai", "voice", "telegram", "channels", "company", "screening", "interface", "users", "billing", "account"];
// ------------------------------------------------------------------ skillar (2.9.0)
// Skill = rolga qo'shimcha ish usuli (Claude formati: SKILL.md). Shablonli skill AI'siz ham ishlaydi.
const SK_TABS = ["skills", "runs", "plugins", "connectors", "check"];
const isAdmin = () => ((S.me && S.me.user) || S.user || {}).role === "admin";
const fileB64 = (f) => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
function pickFile(accept) {
  return new Promise((res) => {
    const i = document.createElement("input");
    i.type = "file"; i.accept = accept;
    i.onchange = () => res(i.files[0] || null);
    i.click();
  });
}
function saveBlob(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.append(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
}
async function postDownload(path, body, fallback) {
  let r;
  try {
    r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, credentials: "same-origin", body: JSON.stringify(body)});
  } catch (e) { throw new ApiError(0, "network"); }
  if (!r.ok) {
    let d = "";
    try { d = (await r.json()).detail; } catch (e) { d = String(r.status); }
    throw new ApiError(r.status, d);
  }
  const m = /filename\*=UTF-8''([^;]+)/i.exec(r.headers.get("content-disposition") || "");
  saveBlob(await r.blob(), m ? decodeURIComponent(m[1]) : fallback);
}
const skRole = (slug) => slug === "*" ? t("sk.all_roles") : ((S.sk?.roles || []).find((r) => r.slug === slug)?.title || slug);
const skSrc = (s) => { const k = "sk.src_" + s; return t(k) === k ? s : t(k); };
const ic15 = (n) => icon(n).replace("<svg", '<svg width="15" height="15"');

async function pageSkills() {
  const tab = SK_TABS.includes(S.param) ? S.param : "skills";
  const c = $("#content");
  c.innerHTML = `<div class="col gap-lg"><div class="seg sk-tabs">${SK_TABS.map((k) => `<button data-sk="${k}" class="${k === tab ? "on" : ""}">${t("sk.tab_" + k)}</button>`).join("")}</div>
    <div id="sk-body"><div class="empty">${t("common.loading")}</div></div></div>`;
  $$("[data-sk]", c).forEach((b) => b.onclick = () => go(b.dataset.sk === "skills" ? "#/skills" : "#/skills/" + b.dataset.sk));
  try {
    S.sk = await api("/api/skillpacks?lang=" + S.lang);
    await ({skills: skillsTab, runs: runsTab, plugins: pluginsTab, connectors: connectorsTab, check: checkTab})[tab]();
  } catch (e) { if (e.status !== 401) $("#sk-body").innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; }
}

// ---- 1) Skillar ro'yxati
function skillsTab() {
  const D = S.sk;
  $("#sk-body").innerHTML = `<div class="col gap-lg">
    <div class="notice small">${t("sk.explain")} ${guideBtn("skills")}</div>
    ${D.ai ? "" : `<div class="notice warn small">${t("sk.no_ai")}</div>`}
    <div class="row between wrap"><div class="row wrap"><button class="btn primary" id="sk-up">${ic15("plus")} ${t("sk.upload")}</button>
      <span class="hint small faint">${t("sk.upload_hint")}</span></div><span class="faint small">${t("sk.count", {n: D.skills.length})}</span></div>
    ${isAdmin() ? `<div class="card sk-video"><div class="card-b col gap">
      <div class="row between wrap"><div class="col grow"><b>${ic15("film")} ${t("sk.video_title")} ${guideBtn("video-skill")}</b><span class="small muted">${t("sk.video_line")}</span></div>
        <button class="btn" id="sk-vid">${ic15("film")} ${t("sk.video_btn")}</button></div>
      <div id="sk-video" class="col"></div></div></div>` : ""}
    <div class="vacs roles-grid">${D.skills.map(skillCard).join("") || `<div class="empty">${t("sk.none")}</div>`}</div></div>`;
  $("#sk-up").onclick = (e) => skillUpload(e.currentTarget);
  if ($("#sk-vid")) { $("#sk-vid").onclick = (e) => skillVideo(e.currentTarget); S.skVideoWasActive = false; skVideoLoad(); }
  $$(".sk-card").forEach((el) => {
    const s = D.skills.find((x) => x.slug === el.dataset.slug);
    const sw = $("[data-on]", el);
    if (sw) sw.onchange = async (e) => {
      const want = e.target.checked;
      if (!await act(null, () => api(`/api/skillpacks/${encodeURIComponent(s.slug)}/enabled`, {body: {enabled: want}}), t(want ? "sk.enabled_toast" : "sk.disabled_toast"))) e.target.checked = !want;
      else s.enabled = want;
    };
    $$("[data-sa]", el).forEach((b) => b.onclick = (e) => skillAction(s, b.dataset.sa, e.currentTarget));
  });
}
function skillCard(s) {
  const tpl = s.template;
  const badges = `<span class="badge ${s.source === "builtin" ? "info" : ""}">${esc(skSrc(s.source))}</span>`
    + (tpl ? `<span class="badge acc">${t("sk.mode_template")}</span>` : `<span class="badge">${t("sk.mode_api")}</span>`);
  const roles = s.roles.length ? s.roles.map(skRole).join(", ") : t("sk.no_roles");
  const admin = isAdmin();
  return `<div class="card role-card sk-card ${s.enabled ? "" : "off"}" data-slug="${esc(s.slug)}"><div class="card-b col">
    <div class="row between"><b class="grow ellipsis" title="${esc(s.name)}">${esc(s.name)}</b>${badges}
      ${s.approved ? `<span class="switch" title="${t(s.enabled ? "sk.turn_off" : "sk.turn_on")}"><input type="checkbox" data-on ${s.enabled ? "checked" : ""}><span></span></span>` : ""}</div>
    <div class="small muted role-goal">${esc(s.description || "—")}</div>
    ${s.approved ? "" : `<div class="notice warn small">${t(admin ? "sk.pending_admin" : "sk.pending")}${s.scripts.length ? " " + t("sk.scripts", {n: s.scripts.length}) : ""}</div>`}
    ${tpl ? `<div class="small">${esc(t("sk.tpl_line", {n: tpl.questions, fmt: tpl.format.toUpperCase()}))} · <span class="muted">${t("sk.chat_" + tpl.use_in_chat)}</span></div>` : ""}
    <div class="small"><span class="muted">${t("sk.roles")}:</span> ${esc(roles)}</div>
    <div class="row wrap">
      ${tpl && s.approved ? `<button class="btn sm primary" data-sa="fill">${t("sk.fill")}</button>` : ""}
      <button class="btn sm" data-sa="view">${t("sk.view")}</button>
      <button class="btn sm" data-sa="roles">${t("sk.roles_btn")}</button>
      <a class="btn sm ghost" href="/api/skillpacks/${encodeURIComponent(s.slug)}/export" download>${t("sk.export")}</a>
      ${admin && s.source !== "builtin" ? `<button class="btn sm" data-sa="edit">${t("sk.edit")}</button>` : ""}
      ${!s.approved && admin ? `<button class="btn sm primary" data-sa="approve">${t("sk.approve")}</button>` : ""}
      ${admin ? (s.source === "builtin" ? `<button class="btn sm ghost" data-sa="reset">${t("roles.reset")}</button>` : `<button class="btn sm ghost bad" data-sa="delete">${t("common.delete")}</button>`) : ""}
    </div></div></div>`;
}
async function skillAction(s, a, btn) {
  const slug = encodeURIComponent(s.slug);
  if (a === "view") { const full = await act(btn, () => api(`/api/skillpacks/${slug}?lang=${S.lang}`)); if (full) skillViewer(full); return; }
  if (a === "fill") { const full = await act(btn, () => api(`/api/skillpacks/${slug}?lang=${S.lang}`)); if (full) skillForm(full); return; }
  if (a === "roles") return skillRoles(s);
  if (a === "edit") return skillEdit(s, btn);
  if (a === "approve") {
    if (!await confirmBox(esc(t("sk.approve_q", {name: s.name})) + (s.scripts.length ? `<br><br><span class="small">${esc(t("sk.scripts", {n: s.scripts.length}))}</span>` : ""), t("sk.approve"))) return;
    if (await act(btn, () => api(`/api/skillpacks/${slug}/approve`, {body: {}}), t("sk.approved"))) pageSkills();
    return;
  }
  const reset = a === "reset";
  if (!await confirmBox(esc(t(reset ? "sk.reset_q" : "sk.delete_q", {name: s.name})), reset ? t("roles.reset") : t("common.delete"), !reset)) return;
  if (await act(btn, () => api(`/api/skillpacks/${slug}`, {method: "DELETE"}), t(reset ? "roles.reset_done" : "sk.deleted"))) pageSkills();
}
async function skillUpload(btn) {
  const f = await pickFile(".zip,application/zip");
  if (!f) return;
  if (f.size > 20 * 1024 * 1024) return toast(t("sk.too_big"), "bad");
  const res = await act(btn, async () => api("/api/skillpacks", {body: {name: f.name, data_b64: await fileB64(f)}}));
  if (!res) return;
  const notes = [];
  if (res.renamed?.length) notes.push(t("sk.renamed", {n: res.renamed.length}));
  if (res.skipped?.length) notes.push(t("sk.skipped", {n: res.skipped.length, files: res.skipped.slice(0, 5).join(", ")}));
  toast(t("sk.uploaded", {name: res.skill.name}) + (notes.length ? " " + notes.join(" ") : ""), "ok");
  pageSkills();
}
// ---- videodan skill (2.10.0): video → kadrlar + ovoz → AI → tasdiq kutayotgan qoralama
const VIDEO_ACCEPT = ".mp4,.mov,.m4v,.webm,.mkv,.avi,.3gp,.mpeg,.mpg,.wmv,video/*";
const skvActive = (j) => j.status === "queued" || j.status === "working";
const mmss = (sec) => `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, "0")}`;
function skVideoJob(j) {
  let head;
  if (skvActive(j)) head = `<span class="spin"></span> <span>${t("sk.video_stage_" + j.stage)}</span>`;
  else if (j.status === "done") head = `<span class="badge ok">${t("sk.video_done")}</span> <b>${esc(j.skill_name || j.slug || "")}</b> <span class="small muted">${t("sk.video_done_hint")}</span>`;
  else head = `<span class="badge bad">${t("sk.video_failed")}</span> <span class="small">${esc(j.error === "restart" ? t("sk.video_restart") : errText({detail: j.error || ""}))}</span>`;
  const meta = [esc(j.filename), j.seconds ? mmss(j.seconds) : "", j.cost_usd ? "$" + j.cost_usd.toFixed(4) : ""].filter(Boolean).join(" · ");
  const notes = j.status === "done" && j.notes.length ? `<div class="small muted">${j.notes.map(skVideoNote).join("<br>")}</div>` : "";
  return `<div class="skv-job col"><div class="row wrap">${head}</div><div class="small faint">${meta}</div>${notes}</div>`;
}
function skVideoNote(n) {   // server izohni kod bilan yuboradi: "no_audio", "uncertain:3"
  const [code, x] = n.split(":"), k = "sk.video_note_" + code, txt = t(k, {n: x});
  return esc(txt === k ? n : txt);
}
async function skVideoLoad() {
  if (!$("#sk-video")) return;
  let D;
  try { D = await api("/api/skill-video"); } catch { return; }
  const box = $("#sk-video");
  if (!box) return;   // foydalanuvchi boshqa sahifaga o'tib ketgan
  S.skVideo = D;
  box.innerHTML = D.jobs.slice(0, 5).map(skVideoJob).join("");
  const active = D.jobs.some(skvActive);
  if (S.skVideoWasActive && !active) { S.skVideoWasActive = false; return pageSkills(); }   // yangi qoralama skill ro'yxatda ko'rinsin
  S.skVideoWasActive = active;
  if (active) S.timers.push(setTimeout(skVideoLoad, 3000));
}
async function skillVideo(btn) {
  const D = await act(btn, () => api("/api/skill-video"));
  if (!D) return;
  const m = modal(t("sk.video_title"), `<div class="col gap">
    ${D.ai ? "" : `<div class="notice bad small">${t("sk.video_need_ai")}</div>`}
    <div class="small">${t("sk.video_how")}</div>
    <ol class="small sk-steps"><li>${t("sk.video_s1")}</li><li>${t("sk.video_s2")}</li><li>${t("sk.video_s3")}</li></ol>
    <div class="notice warn small">${t("sk.video_privacy")}</div>
    <div class="small faint">${esc(t("sk.video_limits", {mb: D.max_mb, min: D.max_minutes}))}</div>
    <div id="skv-prog" class="small muted"></div></div>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="skv-pick" ${D.ai ? "" : "disabled"}>${t("sk.video_pick")}</button>`);
  $("#skv-pick", m).onclick = async (e) => {
    const f = await pickFile(VIDEO_ACCEPT);
    if (!f) return;
    const ext = (/\.[^.]+$/.exec(f.name)?.[0] || "").toLowerCase();
    if (!D.ext.includes(ext)) return toast(t("err.video_type"), "bad");
    if (f.size > D.max_mb * 1024 * 1024) return toast(t("err.video_too_big"), "bad");
    $("#skv-prog", m).textContent = t("sk.video_sending", {name: f.name});
    const res = await act(e.currentTarget, () => api(`/api/skill-video?name=${encodeURIComponent(f.name)}&lang=${S.lang}`, {raw: f, type: f.type || "application/octet-stream"}), t("sk.video_started"));
    if (!res) { $("#skv-prog", m).textContent = ""; return; }
    closeModal();
    S.skVideoWasActive = true;
    skVideoLoad();
  };
}
// ---- SKILL.md / template.yaml tahriri (o'zgarsa — qayta tasdiq kerak)
async function skillEdit(s, btn) {
  const slug = encodeURIComponent(s.slug);
  const f = await act(btn, () => api(`/api/skillpacks/${slug}/files`));
  if (!f) return;
  const m = modal(esc(t("sk.edit_title", {name: s.name})), `<div class="col gap">
    <div class="notice warn small">${t("sk.edit_note")}</div>
    <label class="col"><b class="small">SKILL.md</b><textarea class="input mono" rows="14" id="ske-md" spellcheck="false"></textarea></label>
    <label class="col"><b class="small">template.yaml</b><span class="hint">${t("sk.edit_tpl_hint")}</span><textarea class="input mono" rows="10" id="ske-tpl" spellcheck="false"></textarea></label></div>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="ske-save">${t("common.save")}</button>`, "wide");
  $("#ske-md", m).value = f.skill_md;
  $("#ske-tpl", m).value = f.template_yaml;
  $("#ske-save", m).onclick = async (e) => {
    const tpl = $("#ske-tpl", m).value;
    const body = {skill_md: $("#ske-md", m).value, template_yaml: tpl.trim() ? tpl : null};
    if (await act(e.currentTarget, () => api(`/api/skillpacks/${slug}/files`, {method: "PUT", body}), t("sk.edit_saved"))) { closeModal(); pageSkills(); }
  };
}
function skillViewer(s) {
  const files = s.files.map((f) => `<span class="chip">${esc(f)}</span>`).join("");
  modal(esc(s.name), `<div class="col gap">
    ${s.template_error ? `<div class="notice bad small">${t("sk.tpl_broken")}</div>` : ""}
    ${s.scripts.length ? `<div class="notice warn small">${esc(t("sk.scripts", {n: s.scripts.length}))}</div>` : ""}
    <div class="small muted">${esc(s.description || "")}</div>
    <pre class="sk-text">${esc(s.body || "")}</pre>
    <div class="small"><b>${t("sk.files")}</b></div><div class="chips">${files || "—"}</div></div>`,
  `<button class="btn" data-close>${t("common.close")}</button>`, "wide");
}
function skillRoles(s) {
  const roles = (S.sk.roles || []).filter((r) => !r.hr);
  const all = s.roles.includes("*");
  const m = modal(esc(t("sk.roles_title", {name: s.name})), `<div class="col gap">
    <div class="small muted">${t("sk.roles_hint")}</div>
    <label class="row"><input type="checkbox" id="skr-all" ${all ? "checked" : ""}> <b>${t("sk.all_roles")}</b></label>
    <div class="col" id="skr-list">${roles.map((r) => `<label class="row"><input type="checkbox" data-r="${esc(r.slug)}" ${all || s.roles.includes(r.slug) ? "checked" : ""} ${all ? "disabled" : ""}> ${esc(r.title)}${r.enabled ? "" : ` <span class="faint small">(${t("sk.role_off")})</span>`}</label>`).join("") || `<div class="empty">${t("sk.no_roles")}</div>`}</div></div>`,
  `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="skr-save">${t("common.save")}</button>`);
  $("#skr-all", m).onchange = (e) => $$("[data-r]", m).forEach((c) => { c.disabled = e.target.checked; if (e.target.checked) c.checked = true; });
  $("#skr-save", m).onclick = async (e) => {
    const picked = $("#skr-all", m).checked ? ["*"] : $$("[data-r]", m).filter((c) => c.checked).map((c) => c.dataset.r);
    if (await act(e.currentTarget, () => api(`/api/skillpacks/${encodeURIComponent(s.slug)}/roles`, {body: {roles: picked}}), t("common.saved"))) { closeModal(); pageSkills(); }
  };
}

// ---- shablon formasi (AI'siz hujjat)
function skWhen(q, vals) {
  return Object.entries(q.when || {}).every(([k, want]) => (Array.isArray(want) ? want : [want]).map(String).includes(String(vals[k] ?? "")));
}
function skField(q) {
  const id = `skq-${q.id}`, req = q.required ? ' <span class="req">*</span>' : "";
  const hint = q.hint ? `<span class="hint">${esc(q.hint)}</span>` : "";
  let input;
  if (q.type === "choice") input = `<select class="input" id="${id}" data-q="${q.id}"><option value="">${t("sk.pick")}</option>${q.options.map((o) => opt(o.value, o.label)).join("")}</select>`;
  else if (q.type === "yesno") input = `<select class="input" id="${id}" data-q="${q.id}"><option value="">${t("sk.pick")}</option>${opt("yes", t("common.yes"))}${opt("no", t("common.no"))}</select>`;
  else if (q.type === "long") input = `<textarea class="input" rows="3" id="${id}" data-q="${q.id}"></textarea>`;
  else {
    const type = {number: "number", email: "email", date: "date", phone: "tel"}[q.type] || "text";
    const lim = q.type === "number" ? `${q.min != null ? ` min="${q.min}"` : ""}${q.max != null ? ` max="${q.max}"` : ""} step="any"` : "";
    input = `<input class="input" type="${type}" id="${id}" data-q="${q.id}"${lim}>`;
  }
  const unit = q.unit ? ` <span class="faint">(${esc(q.unit)})</span>` : "";
  return `<label class="f sk-q" data-wrap="${q.id}">${esc(q.ask)}${unit}${req}${input}${hint}<span class="sk-err hidden" data-err="${q.id}"></span></label>`;
}
function skillForm(s) {
  const F = s.form;
  if (!F) return toast(t("err.no_template"), "bad");
  const m = modal(esc(F.title || s.name), `<div class="col gap sk-form">
    ${F.intro ? `<div class="notice small">${nl2br(F.intro)}</div>` : ""}
    ${F.questions.map(skField).join("")}</div>`,
  `<span class="grow faint small">${t("sk.form_fmt", {fmt: (F.format || "").toUpperCase()})}</span><button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="skf-go">${t("sk.make_doc")}</button>`, "wide");
  const vals = () => Object.fromEntries($$("[data-q]", m).filter((el) => !el.closest(".hidden")).map((el) => [el.dataset.q, el.value.trim()]));
  const sync = () => {   // shartli savollar: oldingi javobga qarab ko'rinadi
    const v = Object.fromEntries($$("[data-q]", m).map((el) => [el.dataset.q, el.value.trim()]));
    F.questions.forEach((q) => { const w = $(`[data-wrap="${q.id}"]`, m); if (w) w.classList.toggle("hidden", !skWhen(q, v)); });
  };
  $$("[data-q]", m).forEach((el) => { el.addEventListener("change", sync); el.addEventListener("input", sync); });
  sync();
  $("#skf-go", m).onclick = async (e) => {
    $$("[data-err]", m).forEach((x) => { x.classList.add("hidden"); x.textContent = ""; x.closest("label").classList.remove("has-err"); });
    const r = await act(e.currentTarget, () => api("/api/skill-runs", {body: {skill: s.slug, answers: vals(), lang: S.lang}}));
    if (!r) return;
    if (!r.ok) {
      let first = null;
      Object.entries(r.errors || {}).forEach(([k, msg]) => {
        const x = $(`[data-err="${k}"]`, m);
        if (x) { x.textContent = msg; x.classList.remove("hidden"); x.closest("label").classList.add("has-err"); first = first || x; }
      });
      if (first) first.closest("label").scrollIntoView({block: "center", behavior: "smooth"});
      return toast(t("sk.fix_errors"), "bad");
    }
    closeModal();
    runResult(r.run);
  };
}
function handoffBtns(run) {
  return (S.sk?.handoff || []).map((h) => `<button class="btn sm" data-ho="${esc(h.target)}">${ic15("send")} ${esc(h.name)}</button>`).join("");
}
function bindHandoff(root, run) {
  $$("[data-ho]", root).forEach((b) => b.onclick = (e) => handoffOpen(e.currentTarget, `/api/skill-runs/${run.id}/handoff`, b.dataset.ho));
}
// 3.4.0: umumiy — promptni ChatGPT/Claude'da maydonga yozilgan holda ochadi (Enter'ni foydalanuvchi bosadi)
// 3.9.2: avval kompyuterdagi ilova (Claude Desktop, ChatGPT ilovasi). Panel shu kompyuterda bo'lsa ilovani server
// ochadi; ilova yo'q bo'lsa — brauzer. Har safar aniq oyna chiqadi: nima ochildi va qaysi tugmani bosish kerak.
// Hech narsa o'zi yuborilmaydi: Enter/«Yuborish» — foydalanuvchida.
async function copyPrompt(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { return false; }
}
async function handoffOpen(btn, path, target) {
  const r = await act(btn, () => api(path, {body: {target}}));
  if (!r) return;
  const app = r.app || {};
  if (!r.local) return handoffRemote(path, r);
  if (!app.url) {                       // Gemini: havola orqali prompt berib bo'lmaydi — nusxa + Alt+Space
    const ok = await copyPrompt(r.prompt);
    return handoffNotice(path, r, {mode: "hint", copied: ok});
  }
  const viaApp = r.installed === true;
  const needCopy = viaApp ? app.copy : r.copy;
  const copied = needCopy ? await copyPrompt(r.prompt) : null;
  const o = await act(btn, () => api(path, {body: {target, open: true, where: viaApp ? "app" : "browser"}}));
  if (!o) return;
  if (o.opened === "app") return handoffNotice(path, r, {mode: "app", copied});
  if (viaApp) {                         // ilova topildi-yu, ochilmadi — brauzerga o'tamiz
    const ok2 = r.copy && copied === null ? await copyPrompt(r.prompt) : copied;
    const b = await act(btn, () => api(path, {body: {target, open: true, where: "browser"}}));
    if (b && b.opened === "browser") return handoffNotice(path, r, {mode: "browser", why: "app_failed", copied: r.copy ? ok2 : null});
    return handoffRemote(path, r, true);
  }
  if (o.opened === "browser") return handoffNotice(path, r, {mode: "browser", why: r.installed === false ? "no_app" : "unknown", copied});
  return handoffRemote(path, r, true);
}
function hoSteps(list) {
  return `<ol class="ho-steps">${list.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>`;
}
function hoPromptBox(prompt, copied) {
  if (copied !== false) return "";
  return `<div class="notice bad small">${esc(t("sk.copy_failed"))}</div><textarea class="input" rows="6" readonly id="ho-p">${esc(prompt)}</textarea>`;
}
function handoffNotice(path, r, {mode, why = "", copied = null}) {
  const app = r.app || {}, an = app.name || r.name;
  let title, lead, steps;
  const paste = copied === null ? [] : [t("ho.step_paste")];
  if (mode === "app") {
    title = t("ho.app_opened", {app: an});
    lead = copied === null ? t("ho.lead_prefilled") : t("ho.lead_copied");
    steps = copied === null ? [t("ho.step_check"), t("ho.step_enter")] : [...paste, t("ho.step_enter")];
  } else if (mode === "browser") {
    title = t("ho.browser_opened", {name: r.name});
    lead = t(why === "no_app" ? "ho.no_app" : why === "app_failed" ? "ho.app_failed" : "ho.unknown_app", {app: an});
    steps = copied === null ? [t("ho.step_check"), t("ho.step_enter")] : [...paste, t("ho.step_enter")];
  } else {
    title = t("ho.hint_title", {app: an});
    lead = copied === false ? "" : t("ho.lead_hint");
    steps = [t("ho.step_alt_space", {app: an}), t("ho.step_paste"), t("ho.step_enter")];
  }
  const back = mode === "browser" ? "" : `<button class="btn" data-ho-browser>${ic15("eye")} ${esc(t("ho.open_browser"))}</button>`;
  const m = modal(esc(title), `<div class="col gap">
      ${lead ? `<p class="ho-lead">${esc(lead)}</p>` : ""}${hoSteps(steps)}${hoPromptBox(r.prompt, copied)}
      <p class="hint small">${esc(t("ho.never_sends"))}</p></div>`,
    `${back}<button class="btn primary" data-close>${esc(t("ho.got_it"))}</button>`, "ho-modal");
  const ta = $("#ho-p", m); if (ta) { ta.focus(); ta.select(); }
  const bb = $("[data-ho-browser]", m);
  if (bb) bb.onclick = async () => {
    const ok = r.copy ? await copyPrompt(r.prompt) : null;
    const b = await act(bb, () => api(path, {body: {target: r.target, open: true, where: "browser"}}));
    if (b && b.opened === "browser") handoffNotice(path, r, {mode: "browser", why: mode === "app" ? "app_failed" : "unknown", copied: r.copy ? ok : null});
    else handoffRemote(path, r, true);
  };
}
// Internet orqali kirilgan (yoki server hech narsa ocholmagan): foydalanuvchi o'z kompyuterida bosadigan havolalar
async function handoffRemote(path, r, failed = false) {
  const app = r.app || {}, an = app.name || r.name;
  const copied = (r.copy || app.copy || !app.url) ? await copyPrompt(r.prompt) : null;
  const steps = [];
  if (copied) steps.push(t("ho.step_paste"));
  steps.push(t("ho.step_enter"));
  const appBtn = app.url ? `<a class="btn primary" href="${esc(app.url)}" data-ho-app>${ic15("send")} ${esc(t("ho.open_app", {app: an}))}</a>` : "";
  const webBtn = `<a class="btn${app.url ? "" : " primary"}" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${ic15("eye")} ${esc(t("ho.open_browser"))}</a>`;
  const m = modal(esc(t("ho.remote_title", {name: r.name})), `<div class="col gap">
      <p class="ho-lead">${esc(failed ? t("ho.open_failed") : t(app.url ? "ho.remote_hint" : "ho.remote_hint_noapp", {app: an}))}</p>
      ${hoSteps(steps)}${hoPromptBox(r.prompt, copied)}
      <p class="hint small">${esc(t("ho.never_sends"))}</p></div>`,
    `${webBtn}${appBtn}`, "ho-modal");
  const ta = $("#ho-p", m); if (ta) { ta.focus(); ta.select(); }
}
function skPromptBox(prompt) {
  const m = modal(t("sk.prompt"), `<textarea class="input" rows="12" readonly id="skp">${esc(prompt)}</textarea>`, `<button class="btn primary" data-close>${t("common.close")}</button>`, "wide");
  const ta = $("#skp", m); ta.focus(); ta.select();
}
function runResult(run) {
  const m = modal(t("sk.result_title"), `<div class="col gap">
    <div class="notice ok small">${esc(t("sk.doc_ready", {name: run.title || run.skill_name}))}</div>
    ${run.summary ? `<pre class="sk-text">${esc(run.summary)}</pre>` : ""}
    <div class="row wrap">${run.has_file ? `<a class="btn primary sm" href="/api/skill-runs/${run.id}/download" download>${ic15("dl")} ${t("sk.download")}</a>` : ""}</div>
    ${run.prompt ? `<div class="small"><b>${t("sk.handoff")}</b><div class="hint">${t("sk.handoff_hint")}</div></div><div class="row wrap">${handoffBtns(run)}</div>` : ""}</div>`,
  `<a class="btn" href="#/skills/runs" data-close>${t("sk.all_results")}</a><button class="btn primary" data-close>${t("common.close")}</button>`);
  bindHandoff(m, run);
}

// ---- 2) Natijalar
async function runsTab() {
  const {runs} = await api("/api/skill-runs");
  const stat = (s) => `<span class="badge ${s === "done" ? "ok" : s === "active" ? "info" : ""}">${t("sk.st_" + s) === "sk.st_" + s ? esc(s) : t("sk.st_" + s)}</span>`;
  $("#sk-body").innerHTML = `<div class="col gap-lg"><div class="notice small">${t("sk.runs_explain")}</div>
    ${runs.length ? `<div class="col gap">${runs.map((r) => `<div class="card sk-run" data-id="${r.id}"><div class="card-b col">
      <div class="row between wrap"><b class="grow">${esc(r.title || r.skill_name)}</b>${stat(r.status)}<span class="faint small">${fmtFull(r.created_at)}</span></div>
      <div class="small muted">${esc(r.skill_name)}${r.chat_id ? " · " + t("sk.from_chat") : " · " + t("sk.from_panel")}</div>
      ${r.summary ? `<details class="more"><summary class="small">${t("sk.summary")}</summary><pre class="sk-text">${esc(r.summary)}</pre></details>` : ""}
      <div class="row wrap">${r.has_file ? `<a class="btn sm primary" href="/api/skill-runs/${r.id}/download" download>${ic15("dl")} ${t("sk.download")}</a>` : ""}
        ${r.prompt ? handoffBtns(r) : ""}<button class="btn sm ghost bad" data-del>${t("common.delete")}</button></div></div></div>`).join("")}</div>`
      : `<div class="empty">${t("sk.no_runs")}</div>`}</div>`;
  $$(".sk-run").forEach((el) => {
    const r = runs.find((x) => String(x.id) === el.dataset.id);
    bindHandoff(el, r);
    $("[data-del]", el).onclick = async (e) => {
      if (!await confirmBox(esc(t("sk.run_delete_q")), t("common.delete"), true)) return;
      if (await act(e.currentTarget, () => api(`/api/skill-runs/${r.id}`, {method: "DELETE"}), t("sk.deleted"))) runsTab();
    };
  });
}

// ---- 3) Plaginlar (rollar + skillar bitta faylda)
function pluginsTab() {
  const D = S.sk;
  const roles = D.roles.filter((r) => !r.hr), skills = D.skills.filter((s) => s.approved);
  $("#sk-body").innerHTML = `<div class="col gap-lg"><div class="notice small">${t("pl.explain", {ext: D.plugin_ext})} ${guideBtn("plugins")}</div>
    <div class="card"><div class="card-h"><h2 class="grow">${t("pl.import")}</h2></div><div class="card-b col">
      <div class="row wrap"><button class="btn primary" id="pl-pick">${ic15("plus")} ${t("pl.pick")}</button><span class="hint small faint">${t("pl.import_hint")}</span></div>
      <div id="pl-report"></div></div></div>
    <div class="card"><div class="card-h"><h2 class="grow">${t("pl.export")}</h2></div><div class="card-b col">
      <div class="grid2"><label class="f">${t("pl.name")}<input class="input" id="pl-name" maxlength="80" placeholder="${t("pl.name_ph")}"></label>
        <label class="f">${t("pl.author")}<input class="input" id="pl-author" maxlength="120" value="${esc(S.me?.company || "")}"></label></div>
      <label class="f">${t("pl.desc")}<input class="input" id="pl-desc" maxlength="500"></label>
      <div class="grid2"><div class="col"><b class="small">${t("pl.roles")}</b>${roles.map((r) => `<label class="row small"><input type="checkbox" data-pr="${esc(r.slug)}"> ${esc(r.title)}</label>`).join("") || `<span class="faint small">—</span>`}</div>
        <div class="col"><b class="small">${t("pl.skills")}</b>${skills.map((s) => `<label class="row small"><input type="checkbox" data-ps="${esc(s.slug)}"> ${esc(s.name)}</label>`).join("") || `<span class="faint small">—</span>`}</div></div>
      <div class="row"><button class="btn primary sm" id="pl-make">${ic15("dl")} ${t("pl.make")}</button></div></div></div></div>`;
  $("#pl-make").onclick = (e) => act(e.currentTarget, () => postDownload("/api/plugins/export", {
    name: $("#pl-name").value.trim(), author: $("#pl-author").value.trim(), description: $("#pl-desc").value.trim(),
    roles: $$("[data-pr]").filter((c) => c.checked).map((c) => c.dataset.pr), skills: $$("[data-ps]").filter((c) => c.checked).map((c) => c.dataset.ps),
  }, "plagin" + D.plugin_ext), t("pl.made"));
  $("#pl-pick").onclick = async (e) => {
    const f = await pickFile(D.plugin_ext + ",.zip");
    if (!f) return;
    const btn = e.currentTarget;
    const body = {name: f.name, data_b64: await fileB64(f)};
    const rep = await act(btn, () => api("/api/plugins/import", {body}));
    if (rep) pluginReport(rep, body);
  };
}
function pluginReport(rep, body) {
  const p = rep.plugin || {};
  const line = (x, kind) => `<li>${esc(kind === "role" ? x.title || x.slug : x.slug)}${x.renamed ? ` <span class="faint">→ ${esc(x.as)}</span>` : ""}${x.skipped ? ` <span class="badge warn">${t("pl.skipped")}</span>` : ""}${x.template ? ` <span class="badge acc">${t("sk.mode_template")}</span>` : ""}${x.scripts?.length ? ` <span class="badge warn">${esc(t("sk.scripts", {n: x.scripts.length}))}</span>` : ""}</li>`;
  const warn = (rep.warnings || []).map((w) => `<li>${esc(t("pl.w_" + w) === "pl.w_" + w ? w : t("pl.w_" + w))}</li>`).join("");
  $("#pl-report").innerHTML = `<div class="col gap">
    <div class="${rep.applied ? "notice ok" : "notice"} small"><b>${esc(p.name || "")}</b> ${esc(p.version || "")}${p.author ? " · " + esc(p.author) : ""}${p.description ? `<br>${esc(p.description)}` : ""}</div>
    <div class="grid2"><div><b class="small">${t("pl.roles")}</b><ul class="small">${(rep.roles || []).map((x) => line(x, "role")).join("") || "<li>—</li>"}</ul></div>
      <div><b class="small">${t("pl.skills")}</b><ul class="small">${(rep.skills || []).map((x) => line(x, "skill")).join("") || "<li>—</li>"}</ul></div></div>
    ${warn ? `<div class="notice warn small"><ul>${warn}</ul></div>` : ""}
    ${rep.applied ? `<div class="notice ok small">${t("pl.applied")}</div>` : isAdmin() ? `<div class="row"><button class="btn primary sm" id="pl-apply">${t("pl.install")}</button><span class="hint small faint">${t("pl.install_hint")}</span></div>` : `<div class="notice small">${t("pl.need_admin")}</div>`}</div>`;
  const ap = $("#pl-apply");
  if (ap) ap.onclick = async (e) => {
    const r = await act(e.currentTarget, () => api("/api/plugins/import", {body: {...body, apply: true}}), t("pl.applied_toast"));
    if (r) { S.sk = await api("/api/skillpacks?lang=" + S.lang); pluginReport(r, body); }
  };
}

// ---- 4) Fayl tekshirish (maket chop etishga yoki internetga yaroqlimi)
const IMG_PRESETS = [
  ["vizitka", "mm", 90, 50, 2], ["a4", "mm", 210, 297, 3], ["a5", "mm", 148, 210, 3], ["a3", "mm", 297, 420, 3],
  ["flayer", "mm", 100, 210, 2], ["banner", "mm", 3000, 6000, 0], ["post", "px", 1080, 1350], ["story", "px", 1080, 1920], ["square", "px", 1080, 1080],
];
function checkTab() {
  $("#sk-body").innerHTML = `<div class="col gap-lg"><div class="notice small">${t("img.explain")}</div>
    <div class="card"><div class="card-b col">
      <label class="f">${t("img.preset")}<select class="input" id="ic-pre">${opt("", t("img.custom"))}${IMG_PRESETS.map((p) => opt(p[0], t("img.p_" + p[0]))).join("")}</select></label>
      <div class="seg sm" id="ic-mode"><button data-m="mm" class="on">${t("img.print")}</button><button data-m="px">${t("img.screen")}</button></div>
      <div class="grid2" id="ic-mm"><label class="f">${t("img.w_mm")}<input class="input" type="number" min="1" id="ic-wmm"></label><label class="f">${t("img.h_mm")}<input class="input" type="number" min="1" id="ic-hmm"></label>
        <label class="f">${t("img.bleed")}<input class="input" type="number" min="0" max="50" value="0" id="ic-bleed"><span class="hint">${t("img.bleed_hint")}</span></label>
        <label class="f">${t("img.dpi")}<input class="input" type="number" min="30" max="1200" value="300" id="ic-dpi"><span class="hint">${t("img.dpi_hint")}</span></label></div>
      <div class="grid2 hidden" id="ic-px"><label class="f">${t("img.w_px")}<input class="input" type="number" min="1" id="ic-wpx"></label><label class="f">${t("img.h_px")}<input class="input" type="number" min="1" id="ic-hpx"></label></div>
      <div class="row"><button class="btn primary" id="ic-go">${ic15("search")} ${t("img.pick")}</button><span class="hint small faint">${t("img.pick_hint")}</span></div>
      <div id="ic-res"></div></div></div></div>`;
  let mode = "mm";
  const setMode = (md) => { mode = md; $$("#ic-mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === md)); $("#ic-mm").classList.toggle("hidden", md !== "mm"); $("#ic-px").classList.toggle("hidden", md !== "px"); };
  $$("#ic-mode button").forEach((b) => b.onclick = () => setMode(b.dataset.m));
  $("#ic-pre").onchange = (e) => {
    const p = IMG_PRESETS.find((x) => x[0] === e.target.value);
    if (!p) return;
    setMode(p[1]);
    if (p[1] === "mm") { $("#ic-wmm").value = p[2]; $("#ic-hmm").value = p[3]; $("#ic-bleed").value = p[4]; $("#ic-dpi").value = p[2] >= 1000 ? 100 : 300; }
    else { $("#ic-wpx").value = p[2]; $("#ic-hpx").value = p[3]; }
  };
  $("#ic-go").onclick = async (e) => {
    const num = (id) => +$(id).value || 0;
    const target = mode === "mm" ? {width_mm: num("#ic-wmm"), height_mm: num("#ic-hmm"), bleed_mm: num("#ic-bleed"), min_dpi: num("#ic-dpi") || 300}
      : {width_px: num("#ic-wpx"), height_px: num("#ic-hpx")};
    if (mode === "mm" ? !(target.width_mm && target.height_mm) : !(target.width_px && target.height_px)) return toast(t("err.img_no_target"), "bad");
    const f = await pickFile("image/*,.tif,.tiff");
    if (!f) return;
    if (f.size > 40 * 1024 * 1024) return toast(t("err.img_too_big"), "bad");
    const btn = e.currentTarget;
    const r = await act(btn, async () => api("/api/skill-tools/image-check", {body: {name: f.name, data_b64: await fileB64(f), ...target}}));
    if (r) imgResult(r, f.name);
  };
}
function imgResult(r, name) {
  const lvl = {ok: ["ok", "img.lvl_ok"], warn: ["warn", "img.lvl_warn"], fail: ["bad", "img.lvl_fail"]}[r.level] || ["", r.level];
  const facts = [[t("img.f_file"), name], [t("img.f_format"), r.format], [t("img.f_px"), `${r.width_px} × ${r.height_px} px`], [t("img.f_mode"), r.mode]];
  if (r.dpi_meta) facts.push([t("img.f_dpi_meta"), r.dpi_meta]);
  if (r.effective_dpi) facts.push([t("img.f_eff_dpi"), r.effective_dpi]);
  if (r.need_px) facts.push([t("img.f_need"), `${r.need_px[0]} × ${r.need_px[1]} px`]);
  const issue = (i) => {
    const k = "img.i_" + i.code;
    return `<li class="${i.level === "fail" ? "fail" : "warn"}"><span class="badge ${i.level === "fail" ? "bad" : "warn"}">${t(i.level === "fail" ? "img.lvl_fail_s" : "img.lvl_warn_s")}</span> ${esc(t(k, i.params || {}) === k ? i.code : t(k, i.params || {}))}</li>`;
  };
  $("#ic-res").innerHTML = `<div class="col gap"><div class="notice ${lvl[0]}"><b>${t(lvl[1])}</b></div>
    <div class="cost-rows">${facts.map(([k, v]) => `<div class="cost-row"><span class="grow">${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div>
    ${r.issues.length ? `<ul class="sk-issues">${r.issues.map(issue).join("")}</ul>` : ""}
    <div class="small faint">${t("img.note")}</div></div>`;
}

// ---- 5) Konnektorlar (2.10.0): MCP orqali tashqi xizmatlar (CRM, Notion, Google Sheets…), rollar va rahbar tasdig'i
// Havola matni: domen va yo'l (bir saytdagi ikki havola bir xil ko'rinmasin), uzun bo'lsa qisqartiriladi.
const linkLabel = (u) => { const s = u.replace(/^https?:\/\//, "").replace(/\/$/, ""); return s.length > 48 ? s.slice(0, 47) + "…" : s; };
const CONN_AUTH = ["oauth", "oauth_client", "token", "header", "none"];
async function connectorsTab() {
  if (!isAdmin()) { $("#sk-body").innerHTML = `<div class="notice">${t("cn.need_admin")}</div>`; return; }
  S.cn = await api("/api/connectors?lang=" + S.lang);
  const [calls, recent] = await Promise.all([api("/api/connector-calls?status=pending"), api("/api/connector-calls")]);
  const D = S.cn;
  const tplCard = (tp) => `<div class="card cn-tpl"><div class="card-b col gap">
      <div class="row between"><b>${esc(tp.name || t("cn.custom"))}</b><span class="badge">${t("cn.auth_" + tp.auth)}</span></div>
      <div class="small">${esc(tp.price)}</div>
      <details class="more"><summary>${t("cn.steps")}</summary><ol class="small cn-steps">${tp.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
        ${tp.note ? `<div class="notice warn small">${esc(tp.note)}</div>` : ""}
        <div class="small">${tp.links.map((l) => `<a href="${esc(l)}" target="_blank" rel="noopener noreferrer">${esc(linkLabel(l))}</a>`).join(" · ")}</div></details>
      <div class="row between"><span class="faint small">${t("cn.checked", {d: tp.checked})}</span><button class="btn primary sm" data-add="${esc(tp.slug)}">${ic15("plus")} ${t("cn.add")}</button></div></div></div>`;
  $("#sk-body").innerHTML = `<div class="col gap-lg">
    <div class="notice small">${t("cn.explain")} ${guideBtn("connectors")}</div>
    ${calls.calls.length ? `<div class="card"><div class="card-h"><h2 class="grow">${t("cn.pending", {n: calls.calls.length})}</h2></div><div class="card-b col gap">${calls.calls.map(callRow).join("")}</div></div>` : ""}
    <div class="card"><div class="card-h"><h2 class="grow">${t("cn.mine")}</h2><span class="faint small">${D.connectors.length}</span></div>
      <div class="card-b col gap">${D.connectors.map(connRow).join("") || `<div class="empty">${t("cn.none")}</div>`}</div></div>
    <div><h3 class="sk-h">${t("cn.templates")}</h3><div class="vacs roles-grid">${D.templates.map(tplCard).join("")}</div></div>
    ${recent.calls.filter((c) => c.status !== "pending").length ? `<details class="more card"><summary class="card-b">${t("cn.history")}</summary><div class="card-b cost-rows">${recent.calls.filter((c) => c.status !== "pending").slice(0, 30).map((c) => `<div class="cost-row small"><span class="grow">№${c.id} · ${esc(c.connector || "—")} · <code>${esc(c.tool)}</code> · ${esc(skRole(c.role))}</span><span class="badge ${{done: "ok", failed: "bad", denied: "warn", expired: ""}[c.status] || ""}">${t("cn.st_" + c.status)}</span>${c.deliver ? `<button class="btn sm" data-ds="${c.id}">${ic15("send")} ${t("ds.open")}</button>` : ""}</div>`).join("")}</div></details>` : ""}
  </div>`;
  $$("[data-add]").forEach((b) => b.onclick = () => connForm(D.templates.find((x) => x.slug === b.dataset.add)));
  $$("[data-call]").forEach((b) => b.onclick = async (e) => {
    const [id, how] = b.dataset.call.split(":");
    if (how === "approve" && !(await confirmBox(t("cn.approve_q"), t("cn.approve")))) return;
    const r = await act(e.currentTarget, () => api(`/api/connector-calls/${id}/${how}`, {body: {}}));
    if (r) {
      toast(t(how === "approve" ? (r.status === "done" ? "cn.approved" : "cn.approved_fail") : "cn.denied"), r.status === "failed" ? "bad" : "ok");
      // 3.9.1: tayyor maket — darhol ko'rib, mijozga agentning o'z kanalidan yuborish oynasi
      if (how === "approve" && r.deliver) { connectorsTab(); designSendModal(r.call_id || +id, r.text || ""); return; }
      // 3.4.0: Kompyuter asboblari natijasi (maket papkasi, fayllar) darhol ko'rinadi
      if (how === "approve" && r.text && /^(design_create|run_script|list_apps|open_file)$/.test(r.tool || "")) {
        modal(t("cn.result"), `<pre class="cn-args">${esc(r.text)}</pre>`, `<button class="btn primary" data-close>${t("common.close")}</button>`);
      }
      connectorsTab();
    }
  });
  $$("[data-ds]").forEach((b) => b.onclick = () => designSendModal(+b.dataset.ds));
  $$(".cn-row").forEach((el) => connRowBind(el, D.connectors.find((c) => String(c.id) === el.dataset.id)));
  if (!S.cnMsg) {
    S.cnMsg = true;
    window.addEventListener("message", (e) => {
      if (e.origin === location.origin && e.data === "hr-connector-done" && location.hash.startsWith("#/skills/connectors")) connectorsTab().catch(() => {});
    });
  }
}
function callRow(c) {
  return `<div class="cn-call"><div class="row between wrap"><div><b>№${c.id}</b> · ${esc(c.connector || "—")} · <code>${esc(c.tool)}</code></div>
      <span class="faint small">${esc(skRole(c.role))} · ${esc(fmtTime(c.requested_at))}</span></div>
    <pre class="cn-args">${esc(JSON.stringify(c.args, null, 2).slice(0, 2000))}</pre>
    <div class="row"><button class="btn primary sm" data-call="${c.id}:approve">${t("cn.approve")}</button><button class="btn sm" data-call="${c.id}:deny">${t("cn.deny")}</button>
      <span class="hint small faint">${t("cn.pending_hint")}</span></div></div>`;
}
// ---- 3.9.1: Tayyor maketni ko'rish va rahbar bosganda agentning o'z kanalidan mijozga yuborish.
// Agent o'zi hech narsa yubormaydi: fayl faqat shu oynadagi tugma bosilganda, maket so'ralgan suhbatga ketadi.
const kbSize = (n) => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
const dsChannel = (ch) => ch === "telegram" ? "Telegram" : (t("ib.k_" + ch) !== "ib.k_" + ch ? t("ib.k_" + ch) : ch);
async function designSendModal(id, resultText = "", caption = null) {
  let d;
  try { d = await api(`/api/connector-calls/${id}/design?lang=${S.lang}`); }
  catch (e) { if (e.status !== 401) toast(errText(e), "bad"); return; }
  const to = d.to, ok = !!(to && to.can_send);
  const src = (f) => `/api/connector-calls/${id}/design/file?name=${encodeURIComponent(f.name)}`;
  const who = to ? (to.name || (to.username ? "@" + to.username : "—")) : "";
  const fileCard = (f) => `<div class="ds-file${f.sent_at ? " sent" : ""}">
      <a class="ds-prev" href="${src(f)}" target="_blank" rel="noopener" title="${t("ds.open_full")}">${f.kind === "image"
        ? `<img src="${src(f)}" alt="${esc(f.name)}" loading="lazy">` : `<span class="ds-pdf">${icon("file")}<b>PDF</b></span>`}</a>
      <div class="ds-meta"><b title="${esc(f.name)}">${esc(f.name)}</b><span class="faint small">${kbSize(f.size)}</span>
        ${f.sent_at ? `<span class="badge ok">${t("ds.sent_at", {d: esc(fmtTime(f.sent_at))})}</span>` : ""}
        ${f.too_big ? `<span class="small bad-t">${t("err.ds_too_big")}</span>` : ""}</div>
      <button class="btn ${f.sent_at ? "" : "primary"} sm" data-send="${esc(f.name)}"${ok && !f.too_big ? "" : " disabled"}>${ic15("send")} ${t(f.sent_at ? "ds.again" : "ds.send")}</button></div>`;
  const body = `<div class="col gap-lg">
    ${to ? `<div class="ds-to">${icon("user").replace("<svg", '<svg width="18" height="18"')}<span class="grow">${t("ds.to", {name: `<b>${esc(who)}</b>`})}</span><span class="badge">${esc(dsChannel(to.channel))}</span></div>`
      : `<div class="notice warn small">${t("err.ds_no_chat")}</div>`}
    ${to && !ok ? `<div class="notice warn small">${t("err.ds_no_file_channel")}</div>` : ""}
    ${d.files.length ? `<div class="ds-grid">${d.files.map(fileCard).join("")}</div>` : `<div class="notice small">${t("ds.no_files")}</div>`}
    ${d.files.length ? `<label class="col"><span class="small">${t("ds.caption")}</span><textarea id="ds-cap" rows="3" maxlength="1000"></textarea></label>
      <div class="hint small faint">${t("ds.hint")}</div>` : ""}
    ${resultText ? `<details class="more"><summary class="small">${t("cn.result")}</summary><pre class="cn-args">${esc(resultText)}</pre></details>` : ""}</div>`;
  const m = modal(t("ds.title"), body, `<button class="btn" data-close>${t("common.close")}</button>`, "wide ds-modal");
  const cap = $("#ds-cap", m);
  if (cap) cap.value = caption === null ? d.caption : caption;
  $$("[data-send]", m).forEach((b) => b.onclick = async (e) => {
    const name = b.dataset.send, again = !!b.closest(".ds-file.sent"), text = cap ? cap.value : "";
    if (again && !(await confirmBox(t("ds.again_q", {name: esc(name), to: esc(who)}), t("ds.again")))) { designSendModal(id, resultText, text); return; }
    const r = await act(again ? null : e.currentTarget, () => api(`/api/connector-calls/${id}/design/send`, {body: {name, caption: text, again}}));
    if (r) { toast(t("ds.sent_ok", {name: who}), "ok"); designSendModal(id, resultText, text); }
    else if (again) designSendModal(id, resultText, text);
  });
}
function connRow(c) {
  const st = c.connected ? `<span class="badge ok">${t("cn.connected")}</span>` : `<span class="badge warn">${t("cn.not_connected")}</span>`;
  const on = c.tools.filter((x) => x.on).length;
  const oauth = c.auth === "oauth" || c.auth === "oauth_client";
  return `<div class="cn-row" data-id="${c.id}"><div class="row between wrap">
      <div class="col"><div class="row wrap"><b>${esc(c.name)}</b>${st}${c.enabled ? "" : `<span class="badge">${t("cn.off")}</span>`}</div>
        <span class="faint small">${esc(c.url)} · ${t("cn.auth_" + c.auth)}${c.secret.set && c.secret.last4 ? ` · …${esc(c.secret.last4)}` : ""}</span>
        ${c.last_error ? `<span class="small bad-t">${esc(errText({detail: "conn_" + c.last_error}))}</span>` : ""}</div>
      <label class="switch" title="${t("cn.enabled")}"><input type="checkbox" data-en ${c.enabled ? "checked" : ""}><span></span></label></div>
    <div class="row wrap">
      ${oauth ? `<button class="btn ${c.connected ? "" : "primary"} sm" data-do="oauth">${t(c.connected ? "cn.reconnect" : "cn.connect")}</button>` : ""}
      <button class="btn sm" data-do="sync">${ic15("refresh")} ${t("cn.sync")}</button>
      <button class="btn sm" data-do="tools">${t("cn.tools", {on, n: c.tools.length})}</button>
      <button class="btn sm" data-do="edit">${t("cn.edit")}</button>
      ${c.connected || c.secret.set ? `<button class="btn sm" data-do="disconnect">${t("cn.disconnect")}</button>` : ""}
      <button class="btn ghost sm" data-do="delete">${t("common.delete")}</button></div>
    <div class="cn-tools hidden"></div></div>`;
}
function connRowBind(el, c) {
  const reload = () => connectorsTab();
  $("[data-en]", el).onchange = async (e) => { if (await act(null, () => api(`/api/connectors/${c.id}`, {method: "PUT", body: {enabled: e.target.checked}}))) reload(); };
  $$("[data-do]", el).forEach((b) => b.onclick = async (e) => {
    const btn = e.currentTarget, what = b.dataset.do;
    if (what === "oauth") {
      const w = window.open("about:blank", "hr_connector", "width=560,height=720");
      const r = await act(btn, () => api(`/api/connectors/${c.id}/oauth`, {body: {}}));
      if (!r) { if (w) w.close(); return; }
      if (w) { w.location.href = r.url; toast(t("cn.oauth_opened")); } else { location.href = r.url; }
    } else if (what === "sync") {
      if (await act(btn, () => api(`/api/connectors/${c.id}/sync`, {body: {}}), t("cn.synced"))) reload();
    } else if (what === "tools") {
      const box = $(".cn-tools", el);
      box.classList.toggle("hidden");
      if (!box.classList.contains("hidden")) toolsEditor(box, c);
    } else if (what === "edit") {
      connForm(S.cn.templates.find((x) => x.slug === c.template) || S.cn.templates.find((x) => x.slug === "custom"), c);
    } else if (what === "disconnect") {
      if (await confirmBox(t("cn.disconnect_q", {name: esc(c.name)}), t("cn.disconnect"), true) &&
          await act(btn, () => api(`/api/connectors/${c.id}/disconnect`, {body: {}}), t("cn.disconnected"))) reload();
    } else if (what === "delete") {
      if (await confirmBox(t("cn.delete_q", {name: esc(c.name)}), t("common.delete"), true) &&
          await act(btn, () => api(`/api/connectors/${c.id}`, {method: "DELETE"}), t("cn.deleted"))) reload();
    }
  });
}
function toolsEditor(box, c) {
  const roles = S.cn.roles.filter((r) => !r.hr);
  if (!c.tools.length) { box.innerHTML = `<div class="notice small">${t(c.connected || c.auth === "none" || c.secret.set ? "cn.no_tools_sync" : "cn.no_tools_connect")}</div>`; return; }
  box.innerHTML = `<div class="col gap"><div class="notice small">${t("cn.tools_explain")}</div>
    ${roles.length ? "" : `<div class="notice warn small">${t("cn.no_roles")}</div>`}
    <div class="cn-tool-list">${c.tools.map((x) => `<div class="cn-tool" data-tool="${esc(x.name)}">
      <label class="row"><input type="checkbox" data-t-on ${x.on ? "checked" : ""}> <code>${esc(x.name)}</code>
        <span class="badge ${x.write ? "warn" : "ok"}">${t(x.write ? "cn.write" : "cn.read")}</span></label>
      ${x.description ? `<div class="small faint">${esc(x.description.slice(0, 240))}</div>` : ""}
      <div class="row wrap small"><span class="faint">${t("cn.who")}:</span>
        <label class="row"><input type="checkbox" data-t-all ${x.roles.includes("*") ? "checked" : ""}> ${t("sk.all_roles")}</label>
        ${roles.map((r) => `<label class="row"><input type="checkbox" data-t-role="${esc(r.slug)}" ${x.roles.includes(r.slug) ? "checked" : ""}> ${esc(r.title)}</label>`).join("")}</div>
      <label class="row small"><input type="checkbox" data-t-ap ${x.approval ? "checked" : ""} ${x.write ? "disabled" : ""}> ${t(x.write ? "cn.approval_locked" : "cn.approval")}</label></div>`).join("")}</div>
    <div class="row"><button class="btn primary sm" data-t-save>${t("common.save")}</button></div></div>`;
  $$(".cn-tool", box).forEach((row) => {
    const all = $("[data-t-all]", row), each = $$("[data-t-role]", row);
    const sync = () => each.forEach((r) => { r.disabled = all.checked; });
    all.onchange = sync; sync();
  });
  $("[data-t-save]", box).onclick = async (e) => {
    const rules = {};
    $$(".cn-tool", box).forEach((row) => {
      const all = $("[data-t-all]", row).checked;
      rules[row.dataset.tool] = {on: $("[data-t-on]", row).checked, approval: $("[data-t-ap]", row).checked,
        roles: all ? ["*"] : $$("[data-t-role]", row).filter((r) => r.checked).map((r) => r.dataset.tRole)};
    });
    const r = await act(e.currentTarget, () => api(`/api/connectors/${c.id}/rules`, {method: "PUT", body: {rules}}), t("cn.rules_saved"));
    if (r) { Object.assign(c, r); toolsEditor(box, c); }
  };
}
function connForm(tp, cur = null) {
  const custom = !tp || tp.slug === "custom";
  const auth0 = cur ? cur.auth : tp.auth;
  const urlFixed = !custom && tp.url;
  const m = modal(cur ? esc(cur.name) : t("cn.add_title", {name: esc(tp.name || t("cn.custom"))}), `<div class="col gap">
    <label class="f">${t("cn.name")}<input class="input" id="cf-name" maxlength="80" value="${esc(cur ? cur.name : tp.name || "")}"></label>
    <label class="f">${t("cn.url")}<input class="input" id="cf-url" maxlength="2000" spellcheck="false" placeholder="https://…" value="${esc(cur ? cur.url : tp.url || "")}" ${urlFixed ? "readonly" : ""}>
      <span class="hint">${t(urlFixed ? "cn.url_fixed" : "cn.url_hint")}</span></label>
    <label class="f">${t("cn.auth")}<select class="input" id="cf-auth" ${custom ? "" : "disabled"}>${CONN_AUTH.map((a) => opt(a, t("cn.auth_" + a), a === auth0)).join("")}</select></label>
    <div id="cf-extra"></div>
    <div class="small faint">${t("cn.secret_note")}</div></div>`,
    `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="cf-save">${t("common.save")}</button>`);
  const extra = () => {
    const a = $("#cf-auth", m).value;
    const keep = cur && cur.secret.set ? t("cn.keep_secret") : "";
    $("#cf-extra", m).innerHTML =
      a === "token" ? `<label class="f">${t("cn.token")}<input class="input" id="cf-secret" type="password" autocomplete="off" spellcheck="false" placeholder="${keep}"></label>`
      : a === "header" ? `<div class="grid2"><label class="f">${t("cn.header_name")}<input class="input" id="cf-hname" maxlength="64" spellcheck="false" placeholder="x-api-key" value="${esc(cur?.header_name || "")}"></label>
          <label class="f">${t("cn.header_value")}<input class="input" id="cf-secret" type="password" autocomplete="off" spellcheck="false" placeholder="${keep}"></label></div>`
      : a === "oauth_client" ? `<div class="notice small">${t("cn.redirect_hint")}<br><code class="cn-copy">${esc(S.cn.redirect_uri)}</code></div>
          <label class="f">${t("cn.client_id")}<input class="input" id="cf-cid" spellcheck="false" placeholder="${cur?.client?.own ? t("cn.keep_secret") : ""}"></label>
          <label class="f">${t("cn.client_secret")}<input class="input" id="cf-csec" type="password" autocomplete="off" spellcheck="false" placeholder="${cur?.client?.own ? t("cn.keep_secret") : ""}"></label>`
      : a === "oauth" ? `<div class="notice small">${t("cn.oauth_hint")}</div>`
      : `<div class="notice warn small">${t("cn.none_hint")}</div>`;
  };
  $("#cf-auth", m).onchange = extra; extra();
  $("#cf-save", m).onclick = async (e) => {
    const v = (id) => ($(id, m)?.value || "").trim();
    const body = {name: v("#cf-name"), url: v("#cf-url"), auth: $("#cf-auth", m).value, header_name: v("#cf-hname"),
      secret: v("#cf-secret"), client_id: v("#cf-cid"), client_secret: v("#cf-csec")};
    const r = await act(e.currentTarget, () => cur ? api(`/api/connectors/${cur.id}`, {method: "PUT", body})
      : api("/api/connectors", {body: {...body, template: tp.slug}}), t("cn.saved"));
    if (!r) return;
    closeModal();
    if (!cur && r.auth !== "oauth" && r.auth !== "oauth_client") await act(null, () => api(`/api/connectors/${r.id}/sync`, {body: {}}));
    connectorsTab();
  };
}

async function pageSettings() {
  const tab = SET_TABS.includes(S.param) && (!["screening", "channels"].includes(S.param) || hrOn()) ? S.param : "ai";
  S.settingsTab = tab;
  const c = $("#content");
  let st;
  try { st = await api("/api/settings"); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  S.settings = st;
  const tabs = SET_TABS.filter((x) => (!["users", "billing"].includes(x) || st.is_admin) && (!["screening", "channels"].includes(x) || hrOn()));
  const SIC = {ai: "spark", voice: "mic", telegram: "plane", channels: "hash", company: "building", screening: "check", interface: "sliders", users: "people", billing: "card", account: "user"};
  const groups = [["ai", "voice", "telegram", "channels"], ["company", "screening", "users", "billing"], ["interface", "account"]];
  const nav = groups.map((g) => g.filter((x) => tabs.includes(x)).map((x) => `<button data-s="${x}" class="${x === tab ? "on" : ""}">${icon(SIC[x])}<span>${t("set." + x)}</span></button>`).join("")).join('<div class="sep"></div>');
  c.innerHTML = `<div class="settings"><nav class="snav">${nav}</nav><div class="sec" id="sec"></div></div>`;
  $$(".snav button").forEach((b) => b.onclick = () => go("#/settings/" + b.dataset.s));
  ({ai: setAI, voice: setVoice, telegram: setTelegram, channels: setChannels, company: setCompany, screening: setScreening, interface: setInterface, users: setUsers, billing: setBilling, account: setAccount})[tab]($("#sec"), st);
}
const cardSec = (title, sub, body) => `<div class="card"><div class="card-h"><div class="grow"><h2>${title}</h2>${sub ? `<div class="sub">${sub}</div>` : ""}</div></div><div class="card-b">${body}</div></div>`;

function setAI(el, st) {
  const ai = st.ai;
  // 3.0: asosiy va suhbat modeli «Model tanlash» kartasida (istalgan provayder); bu yerda faqat Gemini ovoz modellari.
  const FIELDS = [["tts_model", "ai-tts", "ai.tts_model", "ai.tts_hint"], ["stt_model", "ai-stt", "ai.stt_model", "ai.stt_hint"]];
  const mrow = ([f, id, lk, hk]) => `<div class="mrow" data-f="${f}"><div><b>${t(lk)}</b><div class="hint">${t(hk)} · ${t("ai.default")}: ${esc(ai.defaults[f])}</div><div class="st" id="${id}-st"></div></div>
    <div><input class="input" id="${id}" list="${id}-list" value="${esc(ai[f])}" spellcheck="false" autocomplete="off"><datalist id="${id}-list"></datalist></div></div>`;
  el.innerHTML = `<div id="pv-box"></div><div id="pv-pick"></div>` + cardSec(t("ai.title"), t("ai.sub"), `
    <label class="f" for="ai-key">${t("ai.key")}<span class="hint">${ai.has_key ? t("ai.key_saved") : t("ai.key_hint")}</span></label>
    <div class="keyrow"><input class="input grow" id="ai-key" type="password" autocomplete="off" spellcheck="false" placeholder="${ai.has_key ? "••••••••••••••••••••" : t("ai.key_ph")}">
      <button class="btn" id="ai-eye" type="button" title="${t("ai.show")}">${icon("eye").replace("<svg", '<svg width="16" height="16"')}</button>
      <a class="btn" href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">${t("ai.get_key")}</a></div>
    <div class="actions"><button class="btn primary" id="ai-save">${t("ai.save_check")}</button><button class="btn" id="ai-test">${t("ai.test_only")}</button></div>
    <div id="ai-check"></div>
    <details class="more" id="ai-models"><summary>${t("ai.models_section")}</summary><div class="hint small faint" style="margin:6px 0 4px">${t("ai.models_sub")}</div>${FIELDS.map(mrow).join("")}</details>
    <details class="more"><summary>${t("ai.more_section")}</summary><div class="grid2" style="margin-top:12px">
      <label class="f">${t("ai.report_lang")}<span class="hint">${t("ai.report_lang_hint")}</span><select class="input" id="ai-lang">${["uz", "uz_cyrl", "ru", "en"].map((l) => opt(l, t("lang." + l), l === ai.report_lang)).join("")}</select></label>
      <label class="f">${t("ai.rpm")}<span class="hint">${t("ai.rpm_hint")}</span><input class="input" id="ai-rpm" type="number" min="1" max="1000" value="${esc(ai.rpm || "")}"></label></div></details>
    <div class="small faint">${t("ai.note")}</div>`);
  setProviders($("#pv-box", el), $("#pv-pick", el), ai);
  const models = () => Object.fromEntries(FIELDS.map(([f, id]) => [f, $("#" + id).value.trim()]));
  $("#ai-eye").onclick = () => { const k = $("#ai-key"); k.type = k.type === "password" ? "text" : "password"; };
  const showCheck = (r) => {
    const box = $("#ai-check");
    if (!r) { box.innerHTML = `<div class="check wait"><div class="hd"><span class="ic">…</span><div class="grow"><div class="ttl">${t("ai.checking")}</div></div></div></div>`; return; }
    if (r.ok) {
      box.innerHTML = `<div class="check ok" role="status"><div class="hd"><span class="ic">✓</span><div class="grow"><div class="ttl">${t("ai.ok_title")}</div>
        <div class="why">${t("ai.ok_sub", {n: r.models.length})}${r.source === "typed" ? " " + t("ai.ok_typed") : ""}</div></div></div></div>`;
    } else {
      const k = "ai.e_" + r.code, why = t(k) === k ? t("ai.e_unknown") : t(k);
      box.innerHTML = `<div class="check bad" role="alert"><div class="hd"><span class="ic">!</span><div class="grow"><div class="ttl">${t("ai.bad_title")}${r.ping_model ? ` · ${esc(r.ping_model)}` : ""}</div>
        <div class="why">${esc(why)}</div>${r.detail ? `<div class="g">${t("ai.google_says")}: ${esc(r.detail)}</div>` : ""}</div></div></div>`;
    }
    let missing = false;
    for (const [f, id] of FIELDS) {
      const c = (r.check || {})[f], stEl = $(`#${id}-st`);
      if (!c) { stEl.innerHTML = ""; continue; }
      if (c.ok) stEl.innerHTML = `<span class="st ok">✓ ${t("ai.m_ok")}</span>`;
      else {
        missing = true;
        stEl.innerHTML = `<span class="st bad">✗ ${t("ai.m_missing")}</span>${c.suggest ? ` · ${t("ai.m_suggest", {m: `<b style="display:inline">${esc(c.suggest)}</b>`})} <button class="btn sm" data-apply="${id}" data-m="${esc(c.suggest)}">${t("ai.apply")}</button>` : ""}`;
      }
    }
    $$("[data-apply]", el).forEach((b) => b.onclick = () => { $("#" + b.dataset.apply).value = b.dataset.m; b.parentElement.innerHTML = ""; });
    if (missing) $("#ai-models").open = true;
    if (r.models && r.models.length) {
      const text = r.models.filter((m) => !m.includes("tts") && !/embedding|image|live|native-audio|robotics|computer-use/.test(m));
      const tts = r.models.filter((m) => m.includes("tts"));
      for (const id of ["ai-stt"]) $(`#${id}-list`).innerHTML = text.map((m) => `<option value="${esc(m)}">`).join("");
      $("#ai-tts-list").innerHTML = tts.map((m) => `<option value="${esc(m)}">`).join("");
    }
  };
  const runCheck = async (btn, typed) => {
    showCheck(null);
    const r = await act(btn, () => api("/api/settings/ai/test", {body: {...models(), ...(typed ? {api_key: typed} : {})}}));
    if (r) showCheck(r); else $("#ai-check").innerHTML = "";
    return r;
  };
  $("#ai-test").onclick = (e) => runCheck(e.currentTarget, $("#ai-key").value.trim());
  $("#ai-save").onclick = async (e) => {
    const btn = e.currentTarget, key = $("#ai-key").value.trim();
    const body = {...models(), report_lang: $("#ai-lang").value, rpm: +$("#ai-rpm").value || null};
    if (key) body.api_key = key;
    if (!(await act(btn, () => api("/api/settings/ai", {body})))) return;
    $("#ai-key").value = ""; $("#ai-key").placeholder = "••••••••••••••••••••";
    toast(t("common.saved"), "ok");
    await runCheck(btn, "");
    refreshStatus();
    setProviders($("#pv-box", el), $("#pv-pick", el), ai);
  };
}

// 3.0: istalgan AI provayder kaliti, eng arzon modelni avtomatik tanlash, chegaralar.
// Kalitning o'zi brauzerga hech qachon qaytmaydi: faqat bor-yo'qligi va oxirgi 4 belgisi.
async function setProviders(box, pickBox, ai) {
  let P;
  try { P = await api("/api/settings/providers"); } catch (e) { box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  const pname = (p) => p.id === "custom" ? t("pv.name_custom") : p.name;
  const pvModels = {};   // tekshiruvda provayder qaytargan modellar (OpenRouter, o'z serveringiz)
  const money = (v) => v == null ? "—" : "$" + (+v < 0.1 ? (+v).toFixed(3) : (+v).toFixed(2));
  const byId = Object.fromEntries(P.providers.flatMap((p) => p.models.map((m) => [m.id, {...m, prov: p}])));
  const label = (id) => { const m = byId[id]; if (m) return `${pname(m.prov)} · ${m.name}`;
    const pr = P.providers.find((p) => id.startsWith(p.id + ":")); return pr ? `${pname(pr)} · ${id.slice(pr.id.length + 1)}` : id; };
  const mtable = (p) => !p.models.length ? `<div class="hint">${t("pv.models_any")}</div>` : `<table class="t pv-t"><thead><tr><th>${t("pv.model")}</th><th>${t("pv.tier")}</th><th>${t("pv.in")}</th><th>${t("pv.out")}</th></tr></thead><tbody>${
    p.models.map((m) => `<tr><td><code>${esc(m.name)}</code>${m.vision ? ` <span class="badge">${t("pv.vision")}</span>` : ""}</td><td>${t("pv.tier_" + m.tier)}</td>
      <td>${money(m.in)}</td><td>${money(m.out)}${m.in != null && !m.confirmed ? ` <span class="badge warn" title="${t("pv.unconfirmed_t")}">${t("pv.unconfirmed")}</span>` : ""}</td></tr>`).join("")}</tbody></table>
    <div class="hint small">${t("pv.per_m", {date: esc(P.checked)})}</div>`;
  const pnote = (p) => { const k = "pv.note_" + p.id; return t(k) === k ? p.note : t(k); };
  const src = (p) => p.source === "env" ? ` <span class="faint small">${t("pv.src_env", {env: esc(p.env || "")})}</span>`
    : p.source === "global" ? ` <span class="faint small">${t("pv.src_global")}</span>` : "";
  const status = (p) => p.has_key ? `<span class="badge ok">✓ ${t("pv.saved")} ${esc(p.masked)}</span>${src(p)}` : `<span class="badge">${t("pv.no_key")}</span>`;
  const row = (p) => `<details class="prov" data-p="${esc(p.id)}"><summary><b>${esc(pname(p))}</b>${guideBtn("ai-" + p.id)}${status(p)}<span class="grow"></span>${p.models.length ? `<span class="small faint">${t("pv.models_n", {n: p.models.length})}</span>` : ""}</summary><div class="prov-b">
    ${pnote(p) ? `<div class="hint">${esc(pnote(p))}</div>` : ""}
    ${p.id === "gemini" ? `<div class="notice">${t("pv.gemini_below")}</div>` : `
    <label class="f">${t("ai.key")}<span class="hint">${p.has_key ? t("ai.key_saved") : t("pv.key_hint")}</span></label>
    <div class="keyrow"><input class="input grow pv-key" type="password" autocomplete="off" spellcheck="false" placeholder="${p.has_key ? esc(p.masked) : t("pv.key_ph")}"></div>
    ${p.id === "custom" ? `<label class="f">${t("pv.base_url")}<span class="hint">${t("pv.base_url_hint")}</span><input class="input pv-url" spellcheck="false" placeholder="https://…/v1" value="${esc(p.base_url || "")}"></label>` : ""}
    <div class="actions"><button class="btn primary pv-save">${t("ai.save_check")}</button><button class="btn pv-test">${t("ai.test_only")}</button>${p.has_key ? `<button class="btn ghost pv-del">${t("pv.delete")}</button>` : ""}</div>
    <div class="pv-check"></div>`}
    <div class="row">${p.key_url ? `<a class="btn sm" href="${esc(p.key_url)}" target="_blank" rel="noopener">${t("ai.get_key")} ↗</a>` : ""}${p.pricing_url ? `<a class="btn sm" href="${esc(p.pricing_url)}" target="_blank" rel="noopener">${t("pv.prices")} ↗</a>` : ""}</div>
    ${mtable(p)}</div></details>`;
  const keyed = P.providers.filter((p) => p.has_key).length;
  box.innerHTML = cardSec(t("pv.title") + guideBtn("ai-openai"), t("pv.sub"), `<div class="hint">${t("pv.count", {n: keyed, all: P.providers.length})}</div>
    <div class="provs">${P.providers.map(row).join("")}</div><div class="small faint">${t("pv.privacy")}</div>`);
  const showCheck = (d, r) => {
    const out = $(".pv-check", d);
    if (!r) { out.innerHTML = `<div class="check wait"><div class="hd"><span class="ic">…</span><div class="grow"><div class="ttl">${t("ai.checking")}</div></div></div></div>`; return; }
    if (r.ok) { out.innerHTML = `<div class="check ok" role="status"><div class="hd"><span class="ic">✓</span><div class="grow"><div class="ttl">${t("pv.ok_title")}</div><div class="why">${t("ai.ok_sub", {n: r.models.length})}${r.source === "typed" ? " " + t("ai.ok_typed") : ""}</div></div></div></div>`; return; }
    const k = "pv.e_" + r.code, why = t(k) === k ? t("pv.e_unknown") : t(k);
    out.innerHTML = `<div class="check bad" role="alert"><div class="hd"><span class="ic">!</span><div class="grow"><div class="ttl">${t("ai.bad_title")}</div><div class="why">${esc(why)}</div>${r.detail ? `<div class="g">${t("pv.says")}: ${esc(r.detail)}</div>` : ""}</div></div></div>`;
  };
  const test = async (d, btn, typed) => {
    showCheck(d, null);
    const url = $(".pv-url", d);
    const r = await act(btn, () => api(`/api/settings/providers/${d.dataset.p}/test`, {body: {...(typed ? {api_key: typed} : {}), ...(url ? {base_url: url.value.trim()} : {})}}));
    if (r && r.ok && r.models.length) { pvModels[d.dataset.p] = r.models; fillList(); }
    if (r) showCheck(d, r); else $(".pv-check", d).innerHTML = "";
  };
  const reload = () => { setProviders(box, pickBox, ai); refreshStatus(); };
  $$("details.prov", box).forEach((d) => {
    if (d.dataset.p === "gemini") return;
    $(".pv-test", d).onclick = (e) => test(d, e.currentTarget, $(".pv-key", d).value.trim());
    $(".pv-save", d).onclick = async (e) => {
      const key = $(".pv-key", d).value.trim(), url = $(".pv-url", d), body = {};
      if (key) body.api_key = key;
      if (url) body.base_url = url.value.trim();
      if (!Object.keys(body).length) { toast(t("pv.nothing"), "bad"); return; }
      if (!(await act(e.currentTarget, () => api(`/api/settings/providers/${d.dataset.p}`, {body})))) return;
      toast(t("common.saved"), "ok");
      await test(d, e.currentTarget, "");
      reload();
    };
    const del = $(".pv-del", d);
    if (del) del.onclick = async (e) => {
      if (!confirm(t("pv.delete_q"))) return;
      if (await act(e.currentTarget, () => api(`/api/settings/providers/${d.dataset.p}`, {body: {api_key: ""}}), t("pv.deleted"))) reload();
    };
  });
  // Model tanlash: "auto" — kalit bor provayderlar ichidan eng arzoni; yoki aniq model.
  const options = (cur, role) => {
    const auto = P.auto[role];
    let html = opt("auto", auto ? t("pv.auto_is", {m: label(auto)}) : t("pv.auto_none"), cur === "auto");
    let seen = cur === "auto";
    for (const p of P.providers) {
      if (!p.models.length) continue;
      html += `<optgroup label="${esc(pname(p))}${p.has_key ? "" : " — " + t("pv.no_key")}">` + p.models.map((m) => {
        if (m.id === cur) seen = true;
        return `<option value="${esc(m.id)}"${m.id === cur ? " selected" : ""}${!p.has_key && m.id !== cur ? " disabled" : ""}>${esc(m.name)} · ${money(m.in)} / ${money(m.out)}</option>`;
      }).join("") + "</optgroup>";
    }
    for (const p of P.providers.filter((x) => !x.models.length && x.has_key))
      html += `<optgroup label="${esc(pname(p))}">${opt("__type:" + p.id, t("pv.type_model"), false)}</optgroup>`;
    if (!seen && cur) html = opt(cur, label(cur), true) + html;
    return html;
  };
  pickBox.innerHTML = cardSec(t("pv.pick_title") + guideBtn("ai-models"), t("pv.pick_sub"), `<div class="grid2">
    <label class="f">${t("ai.model")}<span class="hint">${t("pv.main_hint")}</span><select class="input" id="pv-main">${options(P.model || "auto", "main")}</select><input class="input hidden" id="pv-main-x" list="pv-ml" spellcheck="false" placeholder="${t("pv.type_ph")}"></label>
    <label class="f">${t("ai.chat_model")}<span class="hint">${t("pv.fast_hint")}</span><select class="input" id="pv-fast">${options(P.chat_model || "auto", "fast")}</select><input class="input hidden" id="pv-fast-x" list="pv-ml" spellcheck="false" placeholder="${t("pv.type_ph")}"></label>
    <label class="f">${t("ai.budget")}<span class="hint">${t("ai.budget_hint")}</span><input class="input" id="pv-budget" type="number" min="0" max="99999" step="0.5" placeholder="${t("ai.budget_none")}" value="${ai.daily_budget > 0 ? esc(ai.daily_budget) : ""}"></label>
    <label class="f">${t("pv.task_cap")}<span class="hint">${t("pv.task_cap_hint")}</span><input class="input" id="pv-cap" type="number" min="0" max="99999" step="0.01" placeholder="${t("ai.budget_none")}" value="${P.max_task_usd > 0 ? esc(P.max_task_usd) : ""}"></label></div>
    <div class="actions"><button class="btn primary" id="pv-pick-save">${t("common.save")}</button></div>
    <datalist id="pv-ml"></datalist><div class="small faint">${t("pv.voice_note")}</div>`);
  function fillList() { const dl = $("#pv-ml"); if (dl) dl.innerHTML = [...new Set(Object.values(pvModels).flat())].slice(0, 500).map((m) => `<option value="${esc(m)}">`).join(""); }
  fillList();
  // OpenRouter / o'z serveringiz: model nomi qo'lda yoziladi (provayder:model).
  const pick = (id) => {
    const sel = $("#" + id), x = $("#" + id + "-x");
    sel.onchange = () => { const typed = sel.value.startsWith("__type:"); x.classList.toggle("hidden", !typed); if (typed) x.focus(); };
    return () => {
      if (!sel.value.startsWith("__type:")) return sel.value;
      const name = x.value.trim();
      return name ? sel.value.slice(7) + ":" + name : null;
    };
  };
  const mainVal = pick("pv-main"), fastVal = pick("pv-fast");
  $("#pv-pick-save").onclick = async (e) => {
    const model = mainVal(), chat_model = fastVal();
    if (!model || !chat_model) { toast(t("pv.type_ph"), "bad"); return; }
    const body = {model, chat_model,
      daily_budget: Math.max(0, +$("#pv-budget").value || 0), max_task_usd: Math.max(0, +$("#pv-cap").value || 0)};
    if (await act(e.currentTarget, () => api("/api/settings/ai", {body}), t("common.saved"))) refreshStatus();
  };
}

function setVoice(el, st) {
  const v = st.voice;
  let sel = v.voice, gender = "";
  const draw = () => {
    $("#vg").innerHTML = Object.entries(v.voices).filter(([, [g]]) => !gender || g === gender).map(([name, [g, style]]) =>
      `<div class="voice ${name === sel ? "on" : ""}" data-v="${esc(name)}"><div><b>${esc(name)}</b><small>${g === "f" ? t("voice.f") : t("voice.m")} · ${esc(t("vs." + style) === "vs." + style ? style : t("vs." + style))}</small></div><button class="btn sm ghost" data-play="${esc(name)}" title="${t("voice.listen")}">▶</button></div>`).join("");
    $$("#vg .voice").forEach((x) => x.onclick = () => { sel = x.dataset.v; draw(); });
    $$("#vg [data-play]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); preview(b.dataset.play, b); });
  };
  el.innerHTML = cardSec(t("voice.title"), t("voice.sub"), `
    <label class="f">${t("voice.mode")}<div class="seg" id="vm">${["mirror", "always", "never"].map((m) => `<button data-m="${m}" class="${m === v.replies ? "on" : ""}">${t("voice.m_" + m)}</button>`).join("")}</div><span class="hint">${t("voice.mode_hint")}</span></label>
    <label class="f">${t("voice.owner")}<div class="seg" id="vo">${["mirror", "always", "never"].map((m) => `<button data-m="${m}" class="${m === v.owner ? "on" : ""}">${t("voice.o_" + m)}</button>`).join("")}</div><span class="hint">${t("voice.owner_hint")}</span></label>
    <label class="f">${t("voice.speed")}<div class="seg" id="vsp">${["slow", "normal", "fast"].map((m) => `<button data-s="${m}" class="${m === (v.speed || "fast") ? "on" : ""}">${t("voice.sp_" + m)}</button>`).join("")}</div><span class="hint">${t("voice.speed_hint")}</span></label>
    <div class="row between"><b>${t("voice.choose")}</b><div class="seg" id="vgf"><button data-g="" class="on">${t("common.all")}</button><button data-g="f">${t("voice.f")}</button><button data-g="m">${t("voice.m")}</button></div></div>
    <div class="voice-grid" id="vg"></div>
    <label class="f">${t("voice.sample")}<div class="row"><input class="input" id="v-text" placeholder="${t("voice.sample_ph")}"><button class="btn" id="v-play">▶ ${t("voice.listen")}</button></div></label>
    <audio id="v-audio" class="hidden"></audio>
    <div class="row"><button class="btn primary" id="v-save">${t("common.save")}</button></div>`) + `<div id="pr-box"></div><div id="el-box"></div><div id="live-box"></div>`;
  setPronounce($("#pr-box", el));
  setEleven($("#el-box", el));
  setLive($("#live-box", el));
  let mode = v.replies, owner = v.owner || "mirror", speed = v.speed || "fast";
  // 3.13.0: gapirish tezligi — tanlangach namunani shu tezlikda tinglash mumkin
  $$("#vsp button").forEach((b) => b.onclick = () => { speed = b.dataset.s; $$("#vsp button").forEach((x) => x.classList.toggle("on", x === b)); });
  $$("#vm button").forEach((b) => b.onclick = () => { mode = b.dataset.m; $$("#vm button").forEach((x) => x.classList.toggle("on", x === b)); });
  $$("#vo button").forEach((b) => b.onclick = () => { owner = b.dataset.m; $$("#vo button").forEach((x) => x.classList.toggle("on", x === b)); });
  $$("#vgf button").forEach((b) => b.onclick = () => { gender = b.dataset.g; $$("#vgf button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  const preview = async (name, btn) => {
    const r = await act(btn, () => api("/api/voice/preview", {body: {voice: name, text: $("#v-text").value, speed}}));
    if (r) { const a = $("#v-audio"); a.src = r.audio; a.play(); }
  };
  $("#v-play").onclick = (e) => preview(sel, e.currentTarget);
  $("#v-save").onclick = (e) => act(e.currentTarget, () => api("/api/settings/voice", {body: {replies: mode, voice: sel, owner, speed}}), t("common.saved"));
  draw();
}

// 3.12.0: talaffuz ro'yxati — ovozda nomlar qanday aytilishi (yozma xabarlar o'zgarmaydi)
async function setPronounce(box) {
  let P;
  try { P = await api("/api/settings/pronounce"); } catch (e) { if (box.isConnected && e.status !== 401) box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  let rows = P.items.map((x) => ({...x}));
  const read = () => { rows = $$(".pr-row", box).map((r) => ({w: $(".pr-w", r).value.trim(), s: $(".pr-s", r).value.trim()})); };
  const draw = () => {
    const sug = P.suggest.filter((x) => !rows.some((r) => r.w.toLowerCase() === x.w.toLowerCase()));
    box.innerHTML = cardSec(t("pr.title"), t("pr.sub"), `
      ${sug.length ? `<div class="small">${t("pr.suggest")} ${sug.map((x, i) => `<button class="btn sm ghost" data-sug="${i}">${esc(x.w)} → ${esc(x.s)}</button>`).join(" ")}</div>` : ""}
      <div class="col gap">${rows.map((r, i) => `<div class="row pr-row"><input class="input grow pr-w" maxlength="60" value="${esc(r.w)}" placeholder="${esc(t("pr.written"))}" aria-label="${esc(t("pr.written"))}"><span class="faint">→</span><input class="input grow pr-s" maxlength="60" value="${esc(r.s)}" placeholder="${esc(t("pr.said"))}" aria-label="${esc(t("pr.said"))}"><button class="btn sm ghost" data-del="${i}" title="${esc(t("common.delete"))}">✕</button></div>`).join("")}</div>
      ${rows.length ? "" : `<div class="small faint">${t("pr.empty")}</div>`}
      <div class="row"><button class="btn" id="pr-add"${rows.length >= P.max ? " disabled" : ""}>+ ${t("pr.add")}</button><button class="btn primary" id="pr-save">${t("common.save")}</button></div>`);
    $$("[data-sug]", box).forEach((b) => b.onclick = () => { read(); rows.push({...sug[+b.dataset.sug]}); draw(); });
    $$("[data-del]", box).forEach((b) => b.onclick = () => { read(); rows.splice(+b.dataset.del, 1); draw(); });
    $("#pr-add", box).onclick = () => { read(); rows.push({w: "", s: ""}); draw(); $$(".pr-w", box).pop()?.focus(); };
    $("#pr-save", box).onclick = async (e) => {
      read();
      const items = rows.filter((r) => r.w && r.s);
      const r = await act(e.currentTarget, () => api("/api/settings/pronounce", {body: {items}}), t("common.saved"));
      if (r) { P = r; rows = r.items.map((x) => ({...x})); draw(); }
    };
  };
  draw();
}

// Jonli Telegram qo'ng'iroqlari (Gemini Live) — alohida endpoint, ovoz bo'limi ichida.
async function setLive(box) {
  let L;
  try { L = await api("/api/settings/live"); } catch (e) { if (box.isConnected && e.status !== 401) box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  const model = L.live_model && L.live_model !== L.default_model ? L.live_model : "";
  box.innerHTML = cardSec(t("live.title"), t("live.sub"), `
    <div class="notice small">${t("live.note")}</div>
    <label class="row"><span class="switch"><input type="checkbox" id="lv-on" ${L.live_calls ? "checked" : ""}><span></span></span>${t("live.enable")}</label>
    <div class="grid2"><label class="f">${t("live.model")}<span class="hint">${t("live.model_hint")}</span><input class="input" id="lv-model" value="${esc(model)}" placeholder="${esc(L.default_model)}" maxlength="80" spellcheck="false" autocomplete="off"></label>
      <label class="f">${t("live.max")}<span class="hint">${t("live.max_hint")}</span><input class="input" id="lv-max" type="number" min="1" max="60" step="1" value="${esc(L.live_max_minutes)}"></label>
      <label class="f">${t("live.silence")}<span class="hint">${t("live.silence_hint")}</span><input class="input" id="lv-silence" type="number" min="500" max="5000" step="100" value="${esc(L.live_silence_ms)}"></label>
      <label class="f">${t("live.voice")}<span class="hint">${t("live.voice_hint")}</span><select class="input" id="lv-voice">
        <option value="auto"${!["gemini", "eleven"].includes(L.live_voice) ? " selected" : ""}>${t("live.voice_auto")}</option>
        <option value="gemini"${L.live_voice === "gemini" ? " selected" : ""}>${t("live.voice_gemini")}</option>
        <option value="eleven"${L.live_voice === "eleven" ? " selected" : ""}>${t("live.voice_eleven")}</option></select></label></div>
    <div id="lv-voice-note"></div>
    <div class="small">${L.available ? `<span style="color:var(--ok)">✓ ${t("live.ok")}</span>`
      : `<span style="color:var(--bad)">✗ ${t("live.missing")}</span>${L.reason ? ` <span class="faint">· ${esc(L.reason)}</span>` : ""}`}</div>
    <div class="row"><button class="btn primary" id="lv-save">${t("common.save")}</button></div>`);
  // 3.11.0: ElevenLabs ovozi — tezlik va narx haqida ogohlantirish, kalit bo'lmasa — Gemini ovozi ishlatiladi
  const voiceNote = () => {
    const el = $("#lv-voice-note", box);
    if (!el) return;
    const v = $("#lv-voice", box).value;
    const eleven = v === "eleven" || (v === "auto" && L.eleven_key && L.eleven_all);
    const err = L.voice_error && L.voice_error.error ? `<div class="small bad-t">${t("live.voice_err", {e: esc(L.voice_error.error === "no_key" ? t("live.voice_no_key") : L.voice_error.error), t: esc(fmtTime(L.voice_error.at))})}</div>` : "";
    el.innerHTML = `<div class="small">${t(eleven ? "live.voice_now_eleven" : "live.voice_now_gemini")}</div>`
      + (eleven || v === "eleven" ? `<div class="notice warn small">${t("live.voice_note")}${L.eleven_key ? "" : `<br>${t("live.voice_no_key")}`}</div>` : "") + err;
  };
  $("#lv-voice", box).onchange = voiceNote;
  voiceNote();
  $("#lv-save", box).onclick = async (e) => {
    const max = Math.round(+$("#lv-max", box).value);
    if (!(max >= 1 && max <= 60)) { toast(t("live.max_bad"), "bad"); return $("#lv-max", box).focus(); }
    const silence = Math.round(+$("#lv-silence", box).value);
    if (!(silence >= 500 && silence <= 5000)) { toast(t("live.silence_bad"), "bad"); return $("#lv-silence", box).focus(); }
    const body = {live_calls: $("#lv-on", box).checked, live_model: $("#lv-model", box).value.trim() || L.default_model, live_max_minutes: max, live_silence_ms: silence, live_voice: $("#lv-voice", box).value};
    const r = await act(e.currentTarget, () => api("/api/settings/live", {body}), t("common.saved"));
    if (!r) return;
    if (r.restarted) toast(t("live.restarted"), "ok");
    setLive(box);
  };
}

function setTelegram(el, st) {
  const tg = st.telegram;
  if (tg.connected) {
    const me = tg.me || {};
    el.innerHTML = cardSec(t("tg.title") + guideBtn("telegram-account"), t("tg.sub"), `
      <div class="row gap-lg"><div class="ava lg" style="background:#229ED9">${esc(initials(me.name || "TG"))}</div>
        <div class="grow"><b>${esc(me.name || "—")}</b><div class="muted small">${me.username ? "@" + esc(me.username) + " · " : ""}${esc(me.phone ? "+" + String(me.phone).replace(/^\+/, "") : "")}</div></div>
        <span class="badge ${tg.state === "on" ? "ok" : tg.state === "error" ? "bad" : "warn"}">${t("tg.s_" + tg.state)}</span></div>
      ${tg.error ? `<div class="notice bad small">${esc(tg.error)}</div>` : ""}
      <div class="notice small">${t("tg.working")}</div>
      <div class="row"><button class="btn" id="tg-re">${t("tg.restart")}</button><span class="grow"></span><button class="btn bad" id="tg-out">${t("tg.disconnect")}</button></div>`);
    $("#tg-re").onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/telegram/restart", {body: {}}))) { refreshStatus(); setTimeout(pageSettings, 1500); } };
    $("#tg-out").onclick = async (e) => {
      if (!(await confirmBox(t("tg.disconnect_q"), t("tg.disconnect"), true))) return;
      if (await act(e.currentTarget, () => api("/api/telegram/logout", {body: {}}))) { refreshStatus(); pageSettings(); }
    };
    return;
  }
  el.innerHTML = cardSec(t("tg.title") + guideBtn("telegram-account"), t("tg.sub"), `
    <div class="notice small">${t("tg.howto")}</div>
    <div class="steps"><b id="tg-s1">1. ${t("tg.step1")}</b> → <span id="tg-s2">2. ${t("tg.step2")}</span> → <span id="tg-s3">3. ${t("tg.step3")}</span></div>
    <div id="tg-form"></div>`);
  const f = $("#tg-form");
  const step = (n) => { ["tg-s1", "tg-s2", "tg-s3"].forEach((id, i) => { $("#" + id).outerHTML = `<${i + 1 === n ? "b" : "span"} id="${id}">${i + 1}. ${t("tg.step" + (i + 1))}</${i + 1 === n ? "b" : "span"}>`; }); };
  const finish = (r) => { toast(t("tg.connected", {name: r.me?.name || ""}), "ok"); refreshStatus(); setTimeout(pageSettings, 1200); };
  f.innerHTML = `<div class="col"><div class="grid2"><label class="f">API ID<input class="input mono" id="tg-id" inputmode="numeric" value="${esc(tg.api_id)}"></label>
      <label class="f">API Hash<input class="input mono" id="tg-hash" type="password" placeholder="${tg.has_hash ? "••••••••" : ""}"></label></div>
    <label class="f">${t("tg.phone")}<span class="hint">${t("tg.phone_hint")}</span><input class="input" id="tg-phone" placeholder="+998 90 123 45 67"></label>
    <div><button class="btn primary" id="tg-send">${t("tg.send_code")}</button></div></div>`;
  $("#tg-send").onclick = async (e) => {
    const body = {api_id: +$("#tg-id").value.trim(), api_hash: $("#tg-hash").value.trim(), phone: $("#tg-phone").value.trim()};
    if (!body.api_id || !body.api_hash || !body.phone) return toast(t("tg.fill_all"), "bad");
    if (!(await act(e.currentTarget, () => api("/api/telegram/code", {body})))) return;
    step(2);
    f.innerHTML = `<div class="col"><label class="f">${t("tg.code")}<span class="hint">${t("tg.code_hint")}</span><input class="input mono" id="tg-code" inputmode="numeric" maxlength="12" style="max-width:200px;font-size:18px;letter-spacing:3px"></label>
      <div><button class="btn primary" id="tg-in">${t("tg.sign_in")}</button></div></div>`;
    $("#tg-code").focus();
    $("#tg-in").onclick = async (e2) => {
      const r = await act(e2.currentTarget, () => api("/api/telegram/sign_in", {body: {code: $("#tg-code").value.trim()}}));
      if (!r) return;
      if (r.status === "ok") return finish(r);
      step(3);
      f.innerHTML = `<div class="col"><label class="f">${t("tg.password")}<span class="hint">${t("tg.password_hint")}</span><input class="input" id="tg-pw" type="password" style="max-width:320px"></label>
        <div><button class="btn primary" id="tg-pwb">${t("tg.sign_in")}</button></div></div>`;
      $("#tg-pw").focus();
      $("#tg-pwb").onclick = async (e3) => {
        const r2 = await act(e3.currentTarget, () => api("/api/telegram/password", {body: {password: $("#tg-pw").value}}));
        if (r2 && r2.status === "ok") finish(r2);
      };
    };
  };
}

async function setChannels(el, st) {
  el.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  const ch = await api("/api/channels").catch((e) => { toast(errText(e), "bad"); return null; });
  if (!ch) return;
  const lists = {post: [...ch.post_chats], monitor: [...ch.monitor_chats], kw: [...ch.keywords]};
  el.innerHTML = cardSec(t("ch.title"), t("ch.sub"), `
      <div class="grid2"><div class="col"><b>${t("ch.post")}</b><span class="small muted">${t("ch.post_hint")}</span><div class="chips" id="l-post"></div>
          <div class="row"><input class="input" id="a-post" placeholder="@kanal_nomi"><button class="btn sm" data-add="post">+</button></div></div>
        <div class="col"><b>${t("ch.monitor")}</b><span class="small muted">${t("ch.monitor_hint")}</span><div class="chips" id="l-monitor"></div>
          <div class="row"><input class="input" id="a-monitor" placeholder="@ish_bor_toshkent"><button class="btn sm" data-add="monitor">+</button></div></div></div>
      <div class="col"><b>${t("ch.keywords")}</b><span class="small muted">${t("ch.keywords_hint")}</span><div class="chips" id="l-kw"></div>
        <div class="row" style="max-width:420px"><input class="input" id="a-kw"><button class="btn sm" data-add="kw">+</button></div></div>
      <div class="grid3"><label class="f">${t("ch.limit")}<span class="hint">${t("ch.limit_hint")}</span><input class="input" id="c-limit" type="number" min="0" max="200" value="${ch.daily_outreach_limit}"></label>
        <label class="f">${t("ch.owners")}<span class="hint">${t("ch.owners_hint")}</span><input class="input mono" id="c-owners" value="${esc(ch.owner_ids)}"></label>
        <label class="f">${t("ch.report")}<span class="hint">${t("ch.report_hint")}</span><input class="input" id="c-report" value="${esc(ch.report_chat)}"></label></div>
      <div class="row"><button class="btn primary" id="c-save">${t("common.save")}</button></div>`) +
    cardSec(t("ch.find"), t("ch.find_sub"), `<div class="row"><input class="input" type="search" id="c-q" placeholder="${t("ch.find_ph")}"><button class="btn" id="c-go">${icon("search").replace("<svg", '<svg width="15" height="15"')} ${t("ch.search")}</button></div><div id="c-res"></div>`) +
    cardSec(t("ad.title"), t("ad.sub"), `
      ${sw("c-ad", ch.ad_placement, t("ad.enabled"), t("ad.enabled_hint"))}
      <div class="grid3"><label class="f">${t("ad.daily")}<input class="input" id="c-addaily" type="number" min="0" max="20" value="${ch.ad_daily_contacts}"></label>
        <label class="f">${t("ad.min_members")}<input class="input" id="c-admin" type="number" min="0" value="${ch.ad_min_members}"></label>
        <label class="f">${t("ad.queries")}<span class="hint">${t("ad.queries_hint")}</span><input class="input" id="c-adq" value="${esc((ch.ad_queries || []).join(", "))}"></label></div>
      <div id="c-ads"></div>`) +
    cardSec(t("ch.rank"), t("ch.rank_sub"), ch.ranking.length ? `<table class="t"><thead><tr><th>${t("ch.channel")}</th><th>${t("ch.posts")}</th><th>${t("ch.cands")}</th><th>${t("ch.short")}</th><th>${t("ch.quality")}</th></tr></thead><tbody>
      ${ch.ranking.map((r) => `<tr><td>${esc(r.chat)}</td><td>${r.posts}</td><td>${r.candidates}</td><td>${r.shortlisted}</td><td><div class="row"><div class="bar grow" style="max-width:120px"><i style="width:${r.quality}%"></i></div>${r.quality}%</div></td></tr>`).join("")}</tbody></table>` : `<div class="faint">${t("ch.rank_empty")}</div>`);
  const draw = (k) => {
    $("#l-" + k).innerHTML = lists[k].map((x) => `<span class="chip">${esc(x)}<button data-rm="${esc(x)}">×</button></span>`).join("") || `<span class="faint small">—</span>`;
    $$(`#l-${k} [data-rm]`).forEach((b) => b.onclick = () => { lists[k] = lists[k].filter((x) => x !== b.dataset.rm); draw(k); });
  };
  const add = (k, v) => { v = (v || "").trim(); if (v && !lists[k].includes(v)) { lists[k].push(v); draw(k); } };
  ["post", "monitor", "kw"].forEach((k) => {
    draw(k);
    const inp = $("#a-" + k);
    $(`[data-add=${k}]`).onclick = () => { add(k, inp.value); inp.value = ""; };
    inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); add(k, inp.value); inp.value = ""; } };
  });
  $("#c-save").onclick = (e) => act(e.currentTarget, () => api("/api/channels", {body: {post_chats: lists.post, monitor_chats: lists.monitor, keywords: lists.kw,
    daily_outreach_limit: +$("#c-limit").value || 0, owner_ids: $("#c-owners").value, report_chat: $("#c-report").value,
    ad_placement: $("#c-ad").checked, ad_daily_contacts: +$("#c-addaily").value || 0, ad_min_members: +$("#c-admin").value || 0,
    ad_queries: $("#c-adq").value.split(",").map((x) => x.trim()).filter(Boolean)}}), t("common.saved"));
  const drawAds = (ads) => {
    const btn = (a, act2, label) => `<button class="btn sm" data-ad="${a.id}" data-act="${act2}">${t(label)}</button>`;
    $("#c-ads").innerHTML = ads.length ? `<table class="t"><thead><tr><th>${t("ch.channel")}</th><th>${t("ad.activity")}</th><th>${t("ad.status")}</th><th>${t("ch.cands")}</th><th>${t("ch.short")}</th><th></th></tr></thead><tbody>
      ${ads.map((a) => `<tr><td><b>${esc(a.title || a.ref)}</b><div class="small muted">${esc(a.ref)} · ${esc(a.admin || t("ad.no_admin"))}</div></td>
        <td class="small">${t("ch.members", {n: (a.members || 0).toLocaleString()})} · ${t("ad.per_day", {n: a.posts_per_day})} · ${Math.round((a.job_share || 0) * 100)}%</td>
        <td class="small">${t("ad.st_" + a.status)}${a.price ? `<div class="muted">${esc(a.price)}</div>` : ""}</td><td>${a.candidates}</td><td>${a.shortlisted}${a.per_shortlisted ? `<div class="small muted">≈ ${a.per_shortlisted} ${esc(a.currency || "")}</div>` : ""}</td>
        <td style="text-align:right;white-space:nowrap">${["found", "skipped", "no_admin", "declined"].includes(a.status) ? btn(a, "approve", "ad.approve") : ""}
          ${["offer", "contacted"].includes(a.status) ? btn(a, "paid", "ad.paid") + " " + btn(a, "nopay", "ad.nopay") : ""}
          ${a.status === "found" ? btn(a, "skip", "ad.skip") : ""}</td></tr>`).join("")}</tbody></table>
      <div class="hint small">${t("ad.pay_note")}</div>` : `<div class="faint">${t("ad.empty")}</div>`;
    $$("#c-ads [data-ad]").forEach((b) => b.onclick = async (e) => {
      const r = await act(e.currentTarget, () => api(`/api/ads/${b.dataset.ad}/${b.dataset.act}`, {body: {}}));
      if (r) { if (r.message) toast(r.message.split("\n")[0]); drawAds(r.ads); }
    });
  };
  drawAds(ch.ads || []);
  const search = async (btn) => {
    const q = $("#c-q").value.trim(); if (q.length < 3) return;
    const r = await act(btn, () => api("/api/channels/search?q=" + encodeURIComponent(q)));
    if (!r) return;
    $("#c-res").innerHTML = r.length ? `<table class="t" style="margin-top:10px"><tbody>${r.map((x) => {
      const ref = x.username ? "@" + x.username : String(x.id);
      return `<tr><td><b>${esc(x.title)}</b><div class="small muted">${esc(ref)} · ${t("ch.kind_" + x.kind) === "ch.kind_" + x.kind ? esc(x.kind) : t("ch.kind_" + x.kind)}</div></td><td class="small">${x.members ? t("ch.members", {n: x.members.toLocaleString()}) : ""}</td>
        <td style="text-align:right;white-space:nowrap">${x.can_post ? `<button class="btn sm" data-to="post" data-ref="${esc(ref)}">+ ${t("ch.to_post")}</button>` : ""} <button class="btn sm" data-to="monitor" data-ref="${esc(ref)}">+ ${t("ch.to_monitor")}</button></td></tr>`;
    }).join("")}</tbody></table>` : `<div class="faint" style="margin-top:10px">${t("ch.nothing")}</div>`;
    $$("#c-res [data-to]").forEach((b) => b.onclick = () => { add(b.dataset.to, b.dataset.ref); b.disabled = true; toast(t("ch.added")); });
  };
  $("#c-go").onclick = (e) => search(e.currentTarget);
  $("#c-q").onkeydown = (e) => { if (e.key === "Enter") search($("#c-go")); };
  if (st.telegram.state !== "on") { $("#c-go").disabled = true; $("#c-res").innerHTML = `<div class="notice warn small" style="margin-top:10px">${t("post.no_tg")}</div>`; }
}

// ------------------------------------------------------------------ qator-roʻyxat muharriri (qayta ishlatiladi)
// fields: [{k, ph?, w?, type?}] — type "hidden" (masalan id) koʻrinmaydi, lekin saqlanadi; w — grid ustun kengligi.
function rowHtml(fields, item = {}) {
  const cols = fields.filter((f) => f.type !== "hidden").map((f) => f.w || "minmax(0,1fr)").concat("auto").join(" ");
  return `<div class="rrow" style="grid-template-columns:${cols}">${fields.map((f) => f.type === "hidden"
    ? `<input type="hidden" data-k="${esc(f.k)}" value="${esc(item[f.k])}">`
    : `<input class="input" data-k="${esc(f.k)}"${f.type ? ` type="${esc(f.type)}"` : ""} value="${esc(item[f.k])}" placeholder="${esc(f.ph || "")}">`).join("")}
    <button class="btn ghost sm" type="button" data-row-del title="${esc(t("co.row_del"))}">${icon("x").replace("<svg", '<svg width="14" height="14"')}</button></div>`;
}
function rowsHtml(id, fields, items, addLabel) {
  return `<div class="rows" id="${id}" data-fields="${esc(JSON.stringify(fields))}">${(items || []).map((x) => rowHtml(fields, x)).join("")}</div>
    <div><button class="btn sm" type="button" data-row-add="${id}">${icon("plus").replace("<svg", '<svg width="14" height="14"')} ${esc(addLabel)}</button></div>`;
}
// Bitta delegatsiya ishlovchisi; root qayta chizilsa ham ikki marta ulanmaydi.
function bindRows(root) {
  if (root._rowsBound) return;
  root._rowsBound = true;
  root.addEventListener("click", (e) => {
    const del = e.target.closest("[data-row-del]");
    if (del && root.contains(del)) { del.closest(".rrow").remove(); return; }
    const add = e.target.closest("[data-row-add]");
    if (!add || !root.contains(add)) return;
    const box = $("#" + add.dataset.rowAdd, root);
    box.insertAdjacentHTML("beforeend", rowHtml(JSON.parse(box.dataset.fields)));
    box.lastElementChild.querySelector("input:not([type=hidden])")?.focus();
  });
}
// Koʻrinadigan maydonlari hammasi boʻsh qatorlar tashlab yuboriladi.
function readRows(id, root = document) {
  const box = $("#" + id, root);
  const vis = JSON.parse(box.dataset.fields).filter((f) => f.type !== "hidden").map((f) => f.k);
  return $$(".rrow", box).map((r) => Object.fromEntries($$("[data-k]", r).map((i) => [i.dataset.k, i.value.trim()])))
    .filter((o) => vis.some((k) => o[k]));
}

// address-check `where` yoʻli → oʻqiladigan matn: company.common_screening.2.ask → "Kompaniya › Skrining savollari › #3 › Savol"
const CO_WHERE = {name: "co.name", industry: "co.industry", about: "co.about", address: "co.address", contacts: "co.contacts",
  office_hours: "co.office_hours", links: "co.links", title: "co.link_title", interview: "co.interview", place: "co.iv_place",
  slots: "co.iv_slots", what_to_bring: "co.iv_bring", contact_person: "co.iv_contact", agent_role: "co.role", greeting: "co.greeting",
  tone: "co.tone", response_sla: "co.sla", policies: "co.policies", common_must_have: "co.must", must_have: "co.must",
  common_screening: "co.screening", screening: "co.screening", text: "co.must_text", ask: "co.screen_ask",
  location: "vac.region", schedule: "vac.schedule", duties: "vac.duties", conditions: "co.w_conditions", description: "co.w_description"};
function whereLabel(where) {
  return String(where || "").split(".").map((p, i) => {
    if (i === 0 && p === "company") return t("co.w_company");
    if (i === 0 && p.startsWith("vacancy:")) return t("co.w_vacancy", {slug: p.slice(8)});
    if (/^\d+$/.test(p)) return "#" + (+p + 1);
    return CO_WHERE[p] ? t(CO_WHERE[p]) : p.replace(/_/g, " ");
  }).join(" › ");
}

async function coReload(el) {
  try { const st = await api("/api/settings"); S.settings = st; setCompany(el, st); }
  catch (e) { if (e.status !== 401) toast(errText(e), "bad"); }
}
async function coAddrCheck(el) {
  const box = $("#co-addr", el);
  let r;
  try { r = await api("/api/settings/company/address-check"); } catch (e) { return; }
  if (!box.isConnected) return;
  if (!r.items || !r.items.length) { box.innerHTML = ""; return; }
  const snip = (s) => { s = String(s || ""); return s.length > 180 ? s.slice(0, 180) + "…" : s; };
  box.innerHTML = `<div class="notice warn col"><b>${t("co.addr_warn")}</b>
    ${r.address ? `<div class="small">${esc(t("co.addr_current", {a: r.address}))}</div>` : ""}
    <ul class="clean small">${r.items.map((x) => `<li><b>${esc(whereLabel(x.where))}</b>: ${esc(snip(x.text))}</li>`).join("")}</ul>
    <div><button class="btn sm" type="button" id="co-fix">${t("co.addr_fix")}</button></div></div>`;
  $("#co-fix", box).onclick = async (e) => {
    const res = await act(e.currentTarget, () => api("/api/settings/company/address-fix", {body: {}}));
    if (!res) return;
    toast(t("co.addr_fixed", {n: res.fixed || 0}), "ok");
    await coReload(el);
  };
}

function setCompany(el, st) {
  const c = st.company, iv = c.interview || {}, wh = c.working_hours || {};
  const inp = (id, v, extra = "") => `<input class="input" id="${id}" value="${esc(v)}" ${extra}>`;
  const ph = (k) => `placeholder="${esc(t(k))}"`;
  const LINK_F = [{k: "title", ph: t("co.link_title")}, {k: "url", ph: "https://…", w: "minmax(0,2fr)"}];
  const MUST_F = [{k: "id", type: "hidden"}, {k: "text", ph: t("co.must_text")}, {k: "ask", ph: t("co.must_ask"), w: "minmax(0,2fr)"}];
  const SCR_F = [{k: "id", type: "hidden"}, {k: "ask", ph: t("co.screen_ask")}];
  el.innerHTML = `<div id="co-addr"></div>` +
    cardSec(t("co.title"), t("co.sub"), `
      <div class="grid2"><label class="f">${t("co.name")}${inp("co-n", c.name, 'maxlength="120"')}</label>
        <label class="f">${t("co.industry")}${inp("co-ind", c.industry)}</label></div>
      <label class="f">${t("co.about")}<span class="hint">${t("co.about_hint")}</span><textarea class="input" id="co-a" rows="4">${esc(c.about)}</textarea></label>
      <div class="grid2"><label class="f">${t("co.address")}${inp("co-ad", c.address)}</label>
        <label class="f">${t("co.contacts")}${inp("co-c", c.contacts)}</label></div>
      <label class="f">${t("co.office_hours")}<span class="hint">${t("co.office_hours_hint")}</span>${inp("co-oh", c.office_hours)}</label>`) +
    cardSec(t("co.links"), t("co.links_hint"), rowsHtml("co-links", LINK_F, c.links, t("co.link_add"))) +
    cardSec(t("co.interview"), t("co.interview_sub"), `
      <div class="grid2"><label class="f">${t("co.iv_place")}${inp("co-ivp", iv.place, ph("co.iv_place_ph"))}</label>
        <label class="f">${t("co.iv_contact")}${inp("co-ivc", iv.contact_person)}</label></div>
      <div class="grid2"><label class="f">${t("co.iv_slots")}${inp("co-ivs", iv.slots, ph("co.iv_slots_ph"))}</label>
        <label class="f">${t("co.iv_bring")}${inp("co-ivb", iv.what_to_bring, ph("co.iv_bring_ph"))}</label></div>`) +
    cardSec(t("co.agent"), t("co.agent_sub"), `
      <div class="grid2"><label class="f">${t("co.role")}<span class="hint">${t("co.role_hint")}</span>${inp("co-role", c.agent_role)}</label>
        <label class="f">${t("co.sla")}<span class="hint">${t("co.sla_hint")}</span>${inp("co-sla", c.response_sla)}</label></div>
      <label class="f">${t("co.greeting")}<span class="hint">${t("co.greeting_hint")}</span><textarea class="input" id="co-gr" rows="2">${esc(c.greeting)}</textarea></label>
      <label class="f">${t("co.tone")}<span class="hint">${t("co.tone_hint")}</span><textarea class="input" id="co-tone" rows="2">${esc(c.tone)}</textarea></label>
      <label class="f">${t("co.policies")}<span class="hint">${t("co.policies_hint")}</span><textarea class="input" id="co-pol" rows="5">${esc((c.policies || []).join("\n"))}</textarea></label>
      <label class="row"><span class="switch"><input type="checkbox" id="co-r" ${c.notify_rejected ? "checked" : ""}><span></span></span>${t("co.notify")}</label>
      <div class="col"><b>${t("co.window")}</b><span class="small faint">${t("co.window_hint")}</span>
        <div class="grid3"><label class="f">${t("co.window_start")}<input class="input" type="time" id="co-s" value="${esc(wh.start)}"></label>
          <label class="f">${t("co.window_end")}<input class="input" type="time" id="co-e" value="${esc(wh.end)}"></label>
          <label class="f">${t("co.utc")}<input class="input" type="number" step="0.5" min="-12" max="14" id="co-u" value="${esc(c.utc_offset_hours)}"></label></div></div>`) +
    cardSec(t("co.common"), t("co.common_sub"), `
      <div class="notice small">${esc(t("co.common_hint"))}</div>
      <div class="col"><b>${t("co.must")}</b>${rowsHtml("co-must", MUST_F, c.common_must_have, t("co.must_add"))}</div>
      <div class="col"><b>${t("co.screening")}</b>${rowsHtml("co-scr", SCR_F, c.common_screening, t("co.screen_add"))}</div>`) +
    `<div class="actions"><button class="btn primary" id="co-save">${t("common.save")}</button></div>`;
  bindRows(el);
  $("#co-save").onclick = async (e) => {
    const v = (id) => $("#" + id).value;
    const u = v("co-u").trim();
    const body = {name: v("co-n").trim(), industry: v("co-ind"), about: v("co-a"), address: v("co-ad"), contacts: v("co-c"),
      office_hours: v("co-oh"), links: readRows("co-links", el),
      interview: {place: v("co-ivp"), slots: v("co-ivs"), what_to_bring: v("co-ivb"), contact_person: v("co-ivc")},
      agent_role: v("co-role"), greeting: v("co-gr"), tone: v("co-tone"), response_sla: v("co-sla"),
      policies: v("co-pol").split("\n").map((s) => s.trim()).filter(Boolean), notify_rejected: $("#co-r").checked,
      working_hours: {start: v("co-s") || null, end: v("co-e") || null}, utc_offset_hours: u === "" ? undefined : +u,
      common_must_have: readRows("co-must", el), common_screening: readRows("co-scr", el)};
    const r = await act(e.currentTarget, () => api("/api/settings/company", {body}), t("common.saved"));
    if (!r) return;
    if (r.address_fixed > 0) toast(t("co.addr_fixed", {n: r.address_fixed}), "ok");
    try { S.me = await api("/api/me"); const cn = $("#co-name"); if (cn) cn.textContent = S.me.company; } catch (err) { /* sarlavha keyin yangilanadi */ }
    await coReload(el);
  };
  coAddrCheck(el);
}

// Saralash tartibi (2.4.0): matn birinchi, anketa, onlayn testlar, eslatma qoʻngʻiroq, vakansiya filtrlari.
async function setScreening(el) {
  let R;
  try { R = await api("/api/screening"); } catch (e) { if (e.status !== 401) el.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!el.isConnected) return;
  const sw = (id, on, label, hint = "") => `<label class="row"><span class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span></span></span>${label}</label>${hint ? `<div class="hint small">${hint}</div>` : ""}`;
  const ta = (id, v, rows = 3) => `<textarea class="input" id="${id}" rows="${rows}">${esc(v)}</textarea>`;
  const TEST_F = [{k: "id", type: "hidden"}, {k: "title", ph: t("scr.test_title")}, {k: "url", ph: "https://…", w: "minmax(0,2fr)"}];
  const calls = ["all", "after_screening", "never"];
  const form = R.form
    ? `<div class="row"><span class="small">${icon("check").replace("<svg", '<svg width="14" height="14"')} <b>${esc(R.form.name)}</b> · ${Math.max(1, Math.round(R.form.size / 1024))} KB</span>
        <a class="btn sm" href="/api/screening/form">${t("scr.form_download")}</a><button class="btn sm" type="button" id="scr-fdel">${t("common.delete")}</button></div>`
    : `<div class="notice warn small">${t("scr.form_none")}</div>`;
  const vac = R.vacancies.length
    ? R.vacancies.map((v) => `<div class="col scr-vac" data-slug="${esc(v.slug)}" style="border-top:1px solid var(--line);padding-top:10px">
        <b>${esc(v.title || v.slug)}</b>
        <div class="grid2"><label class="f">${t("scr.min_iq")}<input class="input" data-k="min_iq" type="number" min="50" max="200" value="${v.min_iq ?? ""}" placeholder="${esc(t("scr.any"))}"></label>
          <label class="f">${t("scr.types")}<span class="hint">${t("scr.types_hint")}</span><input class="input" data-k="personality" value="${esc((v.personality || []).join(", "))}" placeholder="ENTJ, xNTx, E"></label></div>
        <label class="f">${t("scr.note")}<span class="hint">${t("scr.note_hint")}</span><input class="input" data-k="note" value="${esc(v.note || "")}"></label></div>`).join("")
    : `<div class="hint small">${t("scr.no_vac")}</div>`;
  el.innerHTML =
    cardSec(t("scr.title"), t("scr.sub"), `
      ${sw("scr-tf", R.text_first, t("scr.text_first"), t("scr.text_first_hint"))}
      <label class="f">${t("scr.order")}<span class="hint">${t("scr.order_hint")}</span><select class="input" id="scr-or">${["form_first", "filters_first"].map((x) => opt(x, t("scr.ord_" + x), x === R.order)).join("")}</select></label>
      <label class="f">${t("scr.incoming")}<select class="input" id="scr-in">${calls.map((x) => opt(x, t("scr.in_" + x), x === R.incoming_calls)).join("")}</select></label>
      <label class="f">${t("scr.call_text")}<span class="hint">${t("scr.call_text_hint")}</span>${ta("scr-ct", R.call_text, 2)}</label>
      ${sw("scr-ig", R.ignore_unsuitable, t("scr.ignore"), t("scr.ignore_hint"))}
      <label class="f">${t("scr.offtopic")}<span class="hint">${t("scr.offtopic_hint")}</span><input class="input" id="scr-ot" type="number" min="1" max="10" value="${R.offtopic_limit}"></label>`) +
    cardSec(t("scr.form_title"), t("scr.form_sub"), `
      ${sw("scr-fe", R.form_enabled, t("scr.form_enabled"))}
      <label class="f">${t("scr.form_mode")}<span class="hint">${t("scr.form_mode_hint")}</span><select class="input" id="scr-fmode">${["online", "file"].map((x) => opt(x, t("scr.fmode_" + x), x === (R.form_mode || "online"))).join("")}</select></label>
      ${(R.form_mode || "online") === "online" ? `
        ${R.public_url ? "" : `<div class="notice warn small">${t("scr.form_no_public")}</div>`}
        <div class="col"><b>${t("scr.form_sections")}</b><span class="hint small">${t("scr.form_sections_hint")}</span>
          ${(R.anketa_sections || []).map((s) => `<label class="row small"><input type="checkbox" data-fsec="${esc(s.id)}" ${(R.form_sections_off || []).includes(s.id) ? "" : "checked"} ${s.required ? "disabled" : ""}>${esc(s.title)}</label>`).join("")}</div>
        <div class="row"><button class="btn sm" type="button" id="scr-fprev">${icon("eye").replace("<svg", '<svg width="14" height="14"')} ${t("scr.form_preview")}</button></div>
        <div class="hint small">${t("scr.form_file_fallback")}</div>` : ""}
      ${form}
      <div class="row"><input type="file" id="scr-file" accept=".doc,.docx,.pdf,.rtf,.odt,.txt,.xls,.xlsx,.jpg,.jpeg,.png" class="hidden"><button class="btn sm" type="button" id="scr-fup">${R.form ? t("scr.form_replace") : t("scr.form_upload")}</button></div>
      <label class="f">${t("scr.form_message")}<span class="hint">${t("scr.form_message_hint")}</span>${ta("scr-fm", R.form_message)}</label>
      <div class="notice small">${t("scr.form_privacy")}</div>`) +
    cardSec(t("scr.tests_title"), t("scr.tests_sub"), `
      ${sw("scr-te", R.tests_enabled, t("scr.tests_enabled"))}
      ${rowsHtml("scr-tests", TEST_F, R.tests, t("scr.test_add"))}
      <label class="f">${t("scr.tests_message")}<span class="hint">${t("scr.tests_message_hint")}</span>${ta("scr-tm", R.tests_message)}</label>`) +
    cardSec(t("scr.filters_title"), t("scr.filters_sub"), vac) +
    cardSec(t("scr.hon_title"), t("scr.hon_sub"), `
      ${sw("scr-hc", R.honesty_check, t("scr.hon_enabled"), t("scr.hon_hint"))}
      <label class="f">${t("scr.hon_message")}<span class="hint">${t("scr.hon_message_hint")}</span>${ta("scr-hm", R.honesty_message, 2)}</label>
      ${sw("scr-dl", R.deadlines, t("scr.dl_enabled"), t("scr.dl_hint"))}
      <div class="grid2"><label class="f">${t("scr.dl_hours")}<input class="input" id="scr-dh" type="number" min="1" max="6" step="0.5" value="${R.deadline_hours}"></label>
        <label class="f">${t("scr.dl_days")}<input class="input" id="scr-dd" type="number" min="1" max="3" step="1" value="${R.deadline_max_days}"></label></div>
      <div class="grid2"><label class="f">${t("scr.dl_bonus")}<input class="input" id="scr-pb" type="number" min="0" max="10" step="0.5" value="${R.punctual_bonus}"></label>
        <label class="f">${t("scr.dl_penalty")}<input class="input" id="scr-lp" type="number" min="0" max="20" step="0.5" value="${R.late_penalty}"></label></div>`) +
    cardSec(t("scr.hr_title"), t("scr.hr_sub"), `
      <div class="grid2"><label class="f">${t("scr.hr_name")}<input class="input" id="scr-hn" value="${esc(R.head_hr_name || "")}"></label>
        <label class="f">${t("scr.hr_contact")}<span class="hint">${t("scr.hr_contact_hint")}</span><input class="input" id="scr-hk" value="${esc(R.head_hr_contact || "")}" placeholder="@username, +998…"></label></div>
      ${sw("scr-ir", R.interview_reminder, t("scr.hr_remind"), t("scr.hr_remind_hint"))}`) +
    cardSec(t("scr.rem_title"), t("scr.rem_sub"), `
      ${sw("scr-re", R.reminder_call, t("scr.rem_enabled"))}
      ${R.live_calls ? "" : `<div class="notice warn small">${t("scr.rem_no_live")}</div>`}
      <label class="f">${t("scr.rem_hours")}<input class="input" id="scr-rh" type="number" min="1" max="720" step="1" value="${R.reminder_after_hours}"></label>
      <div class="col"><b>${t("scr.rem_stages")}</b>${R.stage_choices.map((s) => `<label class="row small"><input type="checkbox" data-rs="${s}" ${R.reminder_stages.includes(s) ? "checked" : ""}>${esc(t("st." + s))}</label>`).join("")}</div>`) +
    `<div class="actions"><button class="btn primary" id="scr-save">${t("common.save")}</button></div>`;
  bindRows(el);
  $("#scr-fup", el).onclick = () => $("#scr-file", el).click();
  // 3.7.1: oldindan ko'rish dastur ichida ochiladi. Tashqi brauzerda panelga kirilmagan, shuning uchun «auth» xatosi chiqardi.
  const fprev = $("#scr-fprev", el);
  if (fprev) fprev.onclick = () => modal(t("scr.form_preview"), `<iframe class="pv-frame" src="/api/screening/anketa/preview" title="${esc(t("scr.form_preview"))}"></iframe>`, "", "wide");
  $("#scr-file", el).onchange = (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const rd = new FileReader();
    rd.onload = async () => {
      const r = await act($("#scr-fup", el), () => api("/api/screening/form", {body: {name: f.name, data: String(rd.result)}}), t("scr.form_saved"));
      if (r) setScreening(el);
    };
    rd.readAsDataURL(f);
  };
  const fdel = $("#scr-fdel", el);
  if (fdel) fdel.onclick = async (e) => {
    if (!(await confirmBox(esc(t("scr.form_del_confirm")), t("common.delete"), true))) return;
    if (await act(e.currentTarget, () => api("/api/screening/form", {method: "DELETE"}), t("common.saved"))) setScreening(el);
  };
  $("#scr-save", el).onclick = async (e) => {
    const v = (id) => $("#" + id, el).value;
    const num = (s) => { s = String(s).trim(); return s === "" ? null : +s; };
    const filters = $$(".scr-vac", el).map((b) => ({slug: b.dataset.slug, min_iq: num($("[data-k=min_iq]", b).value),
      personality: $("[data-k=personality]", b).value.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean),
      note: $("[data-k=note]", b).value}));
    const body = {text_first: $("#scr-tf", el).checked, order: v("scr-or"), incoming_calls: v("scr-in"), call_text: v("scr-ct"),
      ignore_unsuitable: $("#scr-ig", el).checked, offtopic_limit: num(v("scr-ot")),
      form_enabled: $("#scr-fe", el).checked, form_message: v("scr-fm"), form_mode: v("scr-fmode"),
      ...($$("[data-fsec]", el).length ? {form_sections_off: $$("[data-fsec]", el).filter((c) => !c.checked && !c.disabled).map((c) => c.dataset.fsec)} : {}),
      tests_enabled: $("#scr-te", el).checked, tests: readRows("scr-tests", el), tests_message: v("scr-tm"),
      reminder_call: $("#scr-re", el).checked, reminder_after_hours: num(v("scr-rh")),
      reminder_stages: $$("[data-rs]", el).filter((c) => c.checked).map((c) => c.dataset.rs), filters,
      honesty_check: $("#scr-hc", el).checked, honesty_message: v("scr-hm"), deadlines: $("#scr-dl", el).checked,
      deadline_hours: num(v("scr-dh")), deadline_max_days: num(v("scr-dd")), punctual_bonus: num(v("scr-pb")),
      late_penalty: num(v("scr-lp")), head_hr_name: v("scr-hn"), head_hr_contact: v("scr-hk"),
      interview_reminder: $("#scr-ir", el).checked};
    if (await act(e.currentTarget, () => api("/api/screening", {body}), t("common.saved"))) setScreening(el);
  };
}

function setInterface(el) {
  const theme = localStorage.getItem("hr.theme") || "light";
  el.innerHTML = cardSec(t("ui.title"), "", `
    <div class="grid2"><label class="f">${t("ui.lang")}<select class="input" id="ui-l">${["uz", "uz_cyrl", "ru", "en"].map((l) => opt(l, t("lang." + l), l === S.lang)).join("")}</select></label>
      <label class="f">${t("ui.theme")}<select class="input" id="ui-t">${["light", "dark", "auto"].map((x) => opt(x, t("ui.t_" + x), x === theme)).join("")}</select></label></div>`) +
    cardSec(t("keys.title"), t("keys.custom_sub"), `<div class="keys">${KEY_ACTIONS.map((a) => `<input class="input mono" data-k="${a}" value="${esc(keyLabel(S.hotkeys[a]))}" style="width:110px;text-align:center" readonly><span>${t("keys." + a)}</span>`).join("")}</div>
      <div class="row"><button class="btn primary" id="k-save">${t("common.save")}</button><button class="btn ghost" id="k-reset">${t("keys.reset")}</button></div>`);
  $("#ui-l").onchange = async (e) => { setLang(e.target.value); await api("/api/me", {body: {lang: S.lang}}).catch(() => {}); startShell().then(() => go("#/settings/interface")); };
  $("#ui-t").onchange = (e) => setTheme(e.target.value);
  if (S.settings?.is_admin) brandCard(el);
  const keys = {...S.hotkeys};
  $$("[data-k]").forEach((inp) => {
    inp.onfocus = () => { inp.value = t("keys.press"); };
    inp.onblur = () => { inp.value = keyLabel(keys[inp.dataset.k]); };
    inp.onkeydown = (e) => {
      if (e.key === "Tab") return;
      e.preventDefault(); e.stopPropagation();
      if (e.key === "Escape") return inp.blur();
      if (e.key.length !== 1) return;
      const k = e.key.toLowerCase();
      const shared = (a, b) => SHARED_KEYS.some(([x, y]) => (x === a && y === b) || (x === b && y === a));
      const clash = Object.entries(keys).find(([a, v]) => v === k && a !== inp.dataset.k && !shared(a, inp.dataset.k));
      if (clash) { toast(t("keys.clash", {a: t("keys." + clash[0])}), "bad"); return; }
      keys[inp.dataset.k] = k; inp.blur();
    };
  });
  $("#k-save").onclick = async (e) => {
    if (await act(e.currentTarget, () => api("/api/me", {body: {hotkeys: keys}}), t("common.saved"))) { S.hotkeys = mergeKeys(keys); startShell().then(() => go("#/settings/interface")); }
  };
  $("#k-reset").onclick = async (e) => {
    if (await act(e.currentTarget, () => api("/api/me", {body: {hotkeys: {}}}), t("common.saved"))) { S.hotkeys = {...DEFAULT_KEYS}; startShell().then(() => go("#/settings/interface")); }
  };
}

async function setUsers(el) {
  const d = await api("/api/users").catch((e) => { toast(errText(e), "bad"); return null; });
  if (!d) return;
  el.innerHTML = cardSec(t("us.title"), t("us.sub"), `<table class="t"><thead><tr><th>${t("auth.name")}</th><th>${t("auth.username")}</th><th>${t("us.role")}</th><th>${t("us.agent")}</th><th></th></tr></thead><tbody>
      ${d.users.map((u) => `<tr><td>${esc(u.name)}</td><td class="mono">${esc(u.username)}</td><td>${t("us.r_" + u.role)}</td><td>${esc(d.workspaces[u.workspace] || u.workspace || "—")}</td>
        <td style="text-align:right">${u.id === S.user.id ? "" : `<button class="btn sm ghost bad" data-del="${u.id}">${t("common.delete")}</button>`}</td></tr>`).join("")}</tbody></table>`) +
    cardSec(t("us.add"), t("us.add_sub"), `<div class="grid2"><label class="f">${t("auth.name")}<input class="input" id="u-name"></label><label class="f">${t("auth.username")}<input class="input" id="u-user"></label>
      <label class="f">${t("auth.password")}<input class="input" id="u-pw" type="password" autocomplete="new-password"></label>
      <label class="f">${t("us.role")}<select class="input" id="u-role">${opt("hr", t("us.r_hr"))}${opt("admin", t("us.r_admin"))}</select></label></div>
      <label class="f">${t("us.agent")}<select class="input" id="u-ws">${opt("", t("us.new_agent"))}${Object.entries(d.workspaces).map(([k, v]) => opt(k, v)).join("")}</select></label>
      <div class="grid2" id="u-newws"><label class="f">${t("auth.company")}<input class="input" id="u-co"></label>
        <label class="f">${t("auth.template")}<select class="input" id="u-tpl">${opt("", t("auth.template_none"))}${d.templates.map((x) => opt(x, x)).join("")}</select></label></div>
      <div class="notice small">${t("us.note")}</div>
      <div class="row"><button class="btn primary" id="u-add">${t("us.add")}</button></div>`);
  $("#u-ws").onchange = (e) => $("#u-newws").classList.toggle("hidden", !!e.target.value);
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    if (!(await confirmBox(t("us.del_q"), t("common.delete"), true))) return;
    if (await act(b, () => api("/api/users/" + b.dataset.del, {method: "DELETE"}))) pageSettings();
  });
  $("#u-add").onclick = async (e) => {
    const body = {name: $("#u-name").value.trim(), username: $("#u-user").value.trim(), password: $("#u-pw").value, role: $("#u-role").value,
      workspace: $("#u-ws").value, company: $("#u-co").value.trim(), template: $("#u-tpl").value, lang: S.lang};
    if (await act(e.currentTarget, () => api("/api/users", {body}), t("us.added"))) pageSettings();
  };
}

// 2.14.0: Tarif va litsenziya. Mijoz kalitni kiritadi; sotuvchi (shu panelning o'zida) kalit chiqaradi va to'lov havolasini yaratadi.
const BL_STATE = {open: "info", trial: "info", active: "ok", grace: "warn", expired: "bad", invalid: "bad", none: "warn"};
const blLim = (v) => (v === -1 ? t("bl.unlimited") : String(v));
// uz_cyrl uchun alohida nom saqlanmaydi: lotincha nom avtomatik kirillga o'giriladi (rollar nomidagidek).
const blPlanName = (p) => (p ? ((S.lang === "uz_cyrl" ? (p.name.uz ? toCyrillic(p.name.uz) : "") : p.name[S.lang]) || p.name.uz || p.id) : "");
function blMeter(label, used, lim) {
  const pct = lim === -1 ? 0 : lim > 0 ? Math.min(100, Math.round((used / lim) * 100)) : 100;
  const cls = lim === -1 ? "ok" : pct >= 100 ? "bad" : pct >= 80 ? "warn" : "ok";
  return `<div class="bl-meter"><div class="row between"><span>${label}</span><b>${used} / ${blLim(lim)}</b></div><div class="bar ${cls}"><i style="width:${lim === -1 ? 4 : pct}%"></i></div></div>`;
}
async function setBilling(el) {
  let D;
  try { D = await api("/api/billing"); } catch (e) { el.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!el.isConnected) return;
  const s = D.status, u = D.usage, L = s.limits;
  const plan = D.plans.find((p) => p.id === s.plan);
  const head = `<div class="row wrap gap"><span class="badge ${BL_STATE[s.state] || ""}">${t("bl.st_" + s.state)}</span>
      ${s.plan ? `<b>${esc(blPlanName(plan) || s.plan)}</b>` : ""}${s.company ? `<span class="muted">${esc(s.company)}</span>` : ""}
      ${s.expires ? `<span class="muted small">${t("bl.until", {d: esc(s.expires)})}${s.days_left != null ? " · " + t("bl.days_left", {n: s.days_left}) : ""}</span>` : ""}</div>
    <div class="hint small">${t("bl.why_" + s.state, {trial: D.trial_days, grace: D.grace_days})}</div>`;
  const meters = s.enforced ? `<div class="grid2 bl-meters">${blMeter(t("bl.roles"), u.roles, L.roles)}${blMeter(t("bl.channels"), u.channels, L.channels)}
      ${blMeter(t("bl.ai_month"), u.ai_requests, L.ai_requests)}<div class="bl-meter"><div class="row between"><span>${t("bl.phone")}</span><b>${L.phone ? t("bl.yes") : t("bl.no")}</b></div></div></div>
      <div class="hint small">${t("bl.limits_note")}</div>` : "";
  const keyBox = `<label class="f" for="bl-key">${t("bl.key")}<span class="hint">${t("bl.key_hint")}</span></label>
    <textarea class="input mono" id="bl-key" rows="3" spellcheck="false" autocomplete="off" placeholder="HRA1.…"></textarea>
    <div class="actions"><button class="btn primary" id="bl-apply">${t("bl.apply")}</button>${s.id ? `<button class="btn ghost bad" id="bl-remove">${t("bl.remove")}</button>` : ""}</div>`;
  const planRow = (p) => `<tr><td><b>${esc(blPlanName(p))}</b></td><td>${blLim(p.roles)}</td><td>${blLim(p.channels)}</td><td>${blLim(p.ai_requests)}</td>
      <td>${p.phone ? "✓" : "—"}</td><td class="num">${p.price_month ? fmtSom(p.price_month) : "—"}</td><td class="num">${p.price_year ? fmtSom(p.price_year) : "—"}</td></tr>`;
  const plansTable = `<div class="tscroll"><table class="t bl-plans"><thead><tr><th>${t("bl.plan")}</th><th>${t("bl.roles")}</th><th>${t("bl.channels")}</th><th>${t("bl.ai_month")}</th><th>${t("bl.phone")}</th><th>${t("bl.price_m")}</th><th>${t("bl.price_y")}</th></tr></thead>
      <tbody>${D.plans.map(planRow).join("")}</tbody></table></div>`;
  el.innerHTML = cardSec(`${t("bl.title")} ${guideBtn("tariffs")}`, t("bl.sub"), head + meters + keyBox)
    + cardSec(t("bl.plans"), t("bl.plans_sub"), plansTable)
    + `<details class="more card bl-seller" id="bl-seller" ${S.blSellerOpen ? "open" : ""}><summary><b>${t("bl.seller")}</b> <span class="muted small">${t("bl.seller_sub")}</span></summary><div class="card-b" id="bl-seller-b"></div></details>`;
  $("#bl-seller").ontoggle = (e) => { S.blSellerOpen = e.target.open; };
  const reload = () => setBilling(el);
  $("#bl-apply").onclick = async (e) => {
    const key = $("#bl-key").value.trim();
    if (!key) return toast(t("bl.key_empty"), "bad");
    if (await act(e.currentTarget, () => api("/api/billing/license", {body: {key}}), t("bl.applied"))) reload();
  };
  if ($("#bl-remove")) $("#bl-remove").onclick = async (e) => {
    if (!(await confirmBox(t("bl.remove_q"), t("bl.remove"), true))) return;
    if (await act(e.currentTarget, () => api("/api/billing/license", {method: "DELETE"}), t("common.saved"))) reload();
  };
  blSeller($("#bl-seller-b"), D, reload);
}
function fmtSom(n) { return Number(n).toLocaleString("ru-RU").replace(/,/g, " ") + " " + t("bl.som"); }

function blSeller(box, D, reload) {
  const sel = D.seller;
  if (!sel.enabled) {
    box.innerHTML = `<div class="hint">${t("bl.seller_intro")}</div><div class="actions"><button class="btn" id="bl-kp">${t("bl.make_key")}</button></div>`;
    $("#bl-kp", box).onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/billing/seller/keypair", {body: {}}), t("bl.key_made"))) { S.blSellerOpen = true; reload(); } };
    return;
  }
  const planOpts = D.plans.map((p) => opt(p.id, blPlanName(p))).join("");
  const num = (cls, v) => `<input class="input sm ${cls}" type="number" min="-1" value="${esc(v)}">`;
  const editRow = (p) => `<tr data-id="${esc(p.id)}"><td><input class="input sm pn-uz" value="${esc(p.name.uz)}" title="uz"><input class="input sm pn-ru" value="${esc(p.name.ru)}" title="ru"><input class="input sm pn-en" value="${esc(p.name.en)}" title="en"></td>
      <td>${num("p-roles", p.roles)}</td><td>${num("p-ch", p.channels)}</td><td>${num("p-ai", p.ai_requests)}</td>
      <td><input type="checkbox" class="p-phone" ${p.phone ? "checked" : ""}></td><td>${num("p-pm", p.price_month)}</td><td>${num("p-py", p.price_year)}</td></tr>`;
  const P = sel.payment;
  const orderRow = (o) => `<tr><td class="mono small">${esc(o.id)}</td><td>${esc(o.company)}</td><td>${esc(blPlanName(D.plans.find((p) => p.id === o.plan)) || o.plan)} · ${t("bl.per_" + o.period)}</td>
      <td class="num">${fmtSom(o.amount)}</td><td><span class="badge ${o.status === "paid" ? "ok" : o.status === "cancelled" ? "" : "warn"}">${t("bl.os_" + o.status)}</span></td>
      <td class="row gap">${Object.entries(o.links || {}).map(([k, l]) => `<button class="btn ghost sm" data-copy="${esc(l)}">${esc(k === "payme" ? "Payme" : "Click")}</button>`).join("")}
        ${o.status === "pending" ? `<button class="btn sm" data-issue="${esc(o.id)}">${t("bl.paid_issue")}</button><button class="btn ghost sm" data-cancel="${esc(o.id)}">${t("bl.cancel")}</button>` : ""}
        ${o.license_id ? `<span class="small faint">#${esc(o.license_id)}</span>` : ""}</td></tr>`;
  box.innerHTML = `<div class="col gap-lg">
    <div><b>${t("bl.pub_key")}</b> ${sel.in_build ? `<span class="badge ok">${t("bl.in_build")}</span>` : `<span class="badge warn">${t("bl.not_in_build")}</span>`}
      ${chCopy(sel.public_key)}<div class="hint small">${t("bl.pub_key_hint", {path: "recruiter/billing/vendor_keys.txt"})}</div>
      <div class="actions"><button class="btn ghost sm bad" id="bl-kp-new">${t("bl.new_key")}</button></div></div>
    <div><b>${t("bl.edit_plans")}</b><div class="tscroll"><table class="t bl-edit"><thead><tr><th>${t("bl.plan")} (uz / ru / en)</th><th>${t("bl.roles")}</th><th>${t("bl.channels")}</th><th>${t("bl.ai_month")}</th><th>${t("bl.phone")}</th><th>${t("bl.price_m")}</th><th>${t("bl.price_y")}</th></tr></thead>
      <tbody>${D.plans.map(editRow).join("")}</tbody></table></div><div class="hint small">${t("bl.edit_hint")}</div>
      <div class="actions"><button class="btn primary sm" id="bl-plans-save">${t("common.save")}</button><button class="btn ghost sm" id="bl-plans-reset">${t("bl.reset")}</button></div></div>
    <div><b>${t("bl.pay_title")}</b> ${guideBtn("tariffs")}<div class="grid2">
      <label class="f">Payme — Merchant ID<input class="input mono" id="bl-pm" value="${esc(P.payme_merchant)}" autocomplete="off"></label>
      <label class="f">${t("bl.payme_field")}<input class="input mono" id="bl-pf" value="${esc(P.payme_account_field)}"></label>
      <label class="f">Click — service_id<input class="input mono" id="bl-cs" value="${esc(P.click_service_id)}" inputmode="numeric"></label>
      <label class="f">Click — merchant_id<input class="input mono" id="bl-cm" value="${esc(P.click_merchant_id)}" inputmode="numeric"></label></div>
      <label class="f">${t("bl.return_url")}<input class="input" id="bl-ru" value="${esc(P.return_url)}" placeholder="https://"></label>
      <div class="hint small">${t("bl.pay_hint")}</div><div class="actions"><button class="btn sm" id="bl-pay-save">${t("common.save")}</button></div></div>
    <div><b>${t("bl.new_order")}</b><div class="grid3"><label class="f">${t("bl.company")}<input class="input" id="bl-oc"></label>
      <label class="f">${t("bl.plan")}<select class="input" id="bl-op">${planOpts}</select></label>
      <label class="f">${t("bl.period")}<select class="input" id="bl-oper">${opt("month", t("bl.per_month"))}${opt("year", t("bl.per_year"))}</select></label></div>
      <div class="actions"><button class="btn primary sm" id="bl-order">${t("bl.make_link")}</button></div><div id="bl-order-out"></div></div>
    <div><b>${t("bl.orders")}</b>${sel.orders.length ? `<div class="tscroll"><table class="t"><tbody>${sel.orders.map(orderRow).join("")}</tbody></table></div>` : `<div class="hint small">${t("bl.no_orders")}</div>`}</div>
    <div><b>${t("bl.issue")}</b><div class="grid3"><label class="f">${t("bl.company")}<input class="input" id="bl-ic"></label>
      <label class="f">${t("bl.plan")}<select class="input" id="bl-ip">${planOpts}</select></label>
      <label class="f">${t("bl.months")}<input class="input" id="bl-im" type="number" min="1" max="60" value="12"></label></div>
      <div class="actions"><button class="btn sm" id="bl-issue">${t("bl.issue_btn")}</button></div><div id="bl-issue-out"></div></div></div>`;
  chBindCopy(box);
  const showKey = (out, r) => { out.innerHTML = `<div class="notice ok small">${t("bl.issued", {c: esc(r.license.company), d: esc(r.license.expires)})}</div>${chCopy(r.key)}`; chBindCopy(out); };
  $("#bl-kp-new", box).onclick = async (e) => {
    if (!(await confirmBox(t("bl.new_key_q"), t("bl.new_key"), true))) return;
    if (await act(e.currentTarget, () => api("/api/billing/seller/keypair", {body: {replace: true}}), t("bl.key_made"))) reload();
  };
  $("#bl-plans-save", box).onclick = async (e) => {
    const plans = $$(".bl-edit tbody tr", box).map((tr) => ({id: tr.dataset.id,
      name: {uz: $(".pn-uz", tr).value, ru: $(".pn-ru", tr).value, en: $(".pn-en", tr).value},
      roles: +$(".p-roles", tr).value, channels: +$(".p-ch", tr).value, ai_requests: +$(".p-ai", tr).value,
      phone: $(".p-phone", tr).checked, price_month: +$(".p-pm", tr).value || 0, price_year: +$(".p-py", tr).value || 0}));
    if (await act(e.currentTarget, () => api("/api/billing/plans", {method: "PUT", body: {plans}}), t("common.saved"))) reload();
  };
  $("#bl-plans-reset", box).onclick = async (e) => { if (await act(e.currentTarget, () => api("/api/billing/plans/reset", {body: {}}), t("common.saved"))) reload(); };
  $("#bl-pay-save", box).onclick = async (e) => {
    const body = {payme_merchant: $("#bl-pm").value.trim(), payme_account_field: $("#bl-pf").value.trim() || "order_id",
      click_service_id: $("#bl-cs").value.trim(), click_merchant_id: $("#bl-cm").value.trim(), return_url: $("#bl-ru").value.trim()};
    if (await act(e.currentTarget, () => api("/api/billing/payment", {method: "PUT", body}), t("common.saved"))) reload();
  };
  $("#bl-order", box).onclick = async (e) => {
    const body = {company: $("#bl-oc").value.trim(), plan: $("#bl-op").value, period: $("#bl-oper").value, lang: S.lang.startsWith("uz") ? "uz" : S.lang};
    const r = await act(e.currentTarget, () => api("/api/billing/orders", {body}));
    if (!r) return;
    const out = $("#bl-order-out");
    out.innerHTML = `<div class="notice small">${t("bl.order_made", {id: esc(r.order.id), sum: fmtSom(r.order.amount)})}</div>` + Object.entries(r.order.links).map(([k, l]) => `<div class="small"><b>${k === "payme" ? "Payme" : "Click"}</b></div>${chCopy(l)}`).join("");
    chBindCopy(out);
  };
  $$("[data-issue]", box).forEach((b) => b.onclick = async () => {
    if (!(await confirmBox(t("bl.paid_q"), t("bl.paid_issue")))) return;
    const r = await act(b, () => api("/api/billing/issue", {body: {order_id: b.dataset.issue}}));
    if (r) { await reload(); const out = $("#bl-issue-out"); if (out) showKey(out, r); }
  });
  $$("[data-cancel]", box).forEach((b) => b.onclick = async () => {
    if (await act(b, () => api("/api/billing/orders/" + encodeURIComponent(b.dataset.cancel) + "/status", {body: {status: "cancelled"}}))) reload();
  });
  $("#bl-issue", box).onclick = async (e) => {
    const body = {company: $("#bl-ic").value.trim(), plan: $("#bl-ip").value, months: +$("#bl-im").value || 1};
    const r = await act(e.currentTarget, () => api("/api/billing/issue", {body}));
    if (r) showKey($("#bl-issue-out"), r);
  };
}

function setAccount(el) {
  el.innerHTML = cardSec(t("acc.title"), `${esc(S.user.username)} · ${t("us.r_" + S.user.role)}`, `
    <label class="f">${t("auth.name")}<input class="input" id="a-name" value="${esc(S.user.name)}"></label>
    <label class="f">${t("acc.new_pw")}<span class="hint">${t("auth.password_hint")}</span><input class="input" id="a-pw" type="password" autocomplete="new-password"></label>
    <div class="row"><button class="btn primary" id="a-save">${t("common.save")}</button><span class="grow"></span><button class="btn" id="a-out">${t("cmd.logout")}</button></div>`)
    + '<div id="ao-box"></div><div id="cl-box"></div><div id="upd-box"></div>';
  setAlwaysOn($("#ao-box"));
  setCleanup($("#cl-box"));
  setUpdate($("#upd-box"));
  $("#a-save").onclick = async (e) => {
    const body = {name: $("#a-name").value.trim()};
    if ($("#a-pw").value) body.password = $("#a-pw").value;
    if (await act(e.currentTarget, () => api("/api/me", {body}), t("common.saved"))) { S.user.name = body.name; $("#a-pw").value = ""; }
  };
  $("#a-out").onclick = logout;
}

// 24/7 ishlash: Windows bilan avtoyuklash va uyquga ketmaslik. Faqat administratorga.
async function setAlwaysOn(box) {
  if (S.user?.role !== "admin") return;
  let A;
  try { A = await api("/api/always-on"); } catch (e) { return; }
  if (!box.isConnected) return;
  if (!A.supported) { box.innerHTML = cardSec(t("ao.title"), t("ao.sub"), `<div class="hint small">${t("ao.not_windows")}</div>`); return; }
  box.innerHTML = cardSec(t("ao.title"), t("ao.sub"), `
    <label class="row"><span class="switch"><input type="checkbox" id="ao-auto" ${A.autostart ? "checked" : ""}><span></span></span>${t("ao.autostart")}</label>
    <div class="hint small">${t("ao.autostart_hint")}</div>
    <label class="row"><span class="switch"><input type="checkbox" id="ao-awake" ${A.keep_awake ? "checked" : ""}><span></span></span>${t("ao.awake")}</label>
    <div class="hint small">${t("ao.awake_hint")}</div>
    ${A.tray ? "" : `<div class="notice small">${t("ao.tray_off")}</div>`}`);
  const bind = (id, key) => { $(id, box).onchange = async (e) => {
    const on = e.target.checked;
    if (!await act(null, () => api("/api/always-on", {body: {[key]: on}}), t("common.saved"))) e.target.checked = !on;
  }; };
  bind("#ao-auto", "autostart");
  bind("#ao-awake", "keep_awake");
}

// Keraksiz chatlarni tozalash: sozlama va ro'yxat. Hech narsa tasdiqsiz o'chmaydi. Faqat administratorga.
async function setCleanup(box) {
  if (S.user?.role !== "admin") return;
  let C;
  try { C = await api("/api/cleanup"); } catch (e) { return; }
  if (!box.isConnected) return;
  const rows = C.items.map((x) => `<label class="row small"><input type="checkbox" data-cl="${x.id}" checked>#${x.id} ${esc(x.name)} · ${esc(t("st." + x.stage))} · ${t("cl.msgs", {n: x.messages})} · ${esc(fmtTime(x.last_at))}</label>`).join("");
  const list = C.items.length
    ? `<div class="hint small">${t("cl.list", {n: C.items.length})}</div>${rows}<div class="row"><button class="btn bad" id="cl-run">${t("cl.run")}</button></div>`
    : `<div class="hint small">${t("cl.empty", {n: C.days})}</div>`;
  box.innerHTML = cardSec(t("cl.title"), t("cl.sub"), `
    <label class="row"><span class="switch"><input type="checkbox" id="cl-on" ${C.enabled ? "checked" : ""}><span></span></span>${t("cl.enable")}</label>
    <div class="hint small">${t("cl.enable_hint")}</div>
    <label class="f">${t("cl.days")}<input class="input" id="cl-days" type="number" min="1" max="365" value="${C.days}"></label>
    <div class="notice small">${t("cl.what")}</div>
    ${list}`);
  $("#cl-on", box).onchange = async (e) => {
    const on = e.target.checked;
    if (!await act(null, () => api("/api/cleanup/settings", {body: {enabled: on}}), t("common.saved"))) e.target.checked = !on;
  };
  $("#cl-days", box).onchange = async (e) => {
    const days = parseInt(e.target.value, 10);
    if (!(days >= 1 && days <= 365)) { e.target.value = C.days; return; }
    if (await act(null, () => api("/api/cleanup/settings", {body: {days}}), t("common.saved"))) setCleanup(box);
  };
  const run = $("#cl-run", box);
  if (run) run.onclick = async (e) => {
    const ids = $$("[data-cl]", box).filter((c) => c.checked).map((c) => parseInt(c.dataset.cl, 10));
    if (!ids.length) return;
    if (!(await confirmBox(t("cl.confirm", {n: ids.length}), t("common.delete"), true))) return;
    const r = await act(e.currentTarget, () => api("/api/cleanup/run", {body: {ids}}));
    if (!r) return;
    toast(t("cl.done", {n: r.cleared.length}) + (r.failed.length ? " · " + t("cl.failed", {n: r.failed.length}) : ""), r.failed.length ? "bad" : "ok");
    setCleanup(box);
  };
}

// Ilova haqida: versiya va avtomatik yangilanish (GitHub Releases). Tugmalar faqat administratorga.
async function setUpdate(box) {
  let U;
  try { U = await api("/api/update"); } catch (e) { if (box.isConnected && e.status !== 401) box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  const admin = S.user?.role === "admin";
  const st = t("upd.st_" + U.status);
  const status = U.status === "error" ? `<span style="color:var(--bad)">✗ ${esc(errText({detail: U.error || "error"}))}</span>`
    : U.available ? `<span style="color:var(--ok)">${esc(t("upd.st_available"))}</span>` : esc(st.startsWith("upd.") ? U.status : st);
  box.innerHTML = cardSec(t("upd.title"), t("upd.sub"), `
    <div class="grid2"><div><div class="faint small">${t("upd.current")}</div><b>${esc(U.version)}</b></div>
      <div><div class="faint small">${t("upd.latest")}</div><b>${esc(U.latest || "—")}</b></div></div>
    <div class="small">${t("upd.status")}: ${status}${U.last_check ? ` <span class="faint">· ${t("upd.checked")} ${esc(fmtTime(U.last_check))}</span>` : ""}</div>
    ${admin ? `<label class="row"><span class="switch"><input type="checkbox" id="upd-auto" ${U.auto_update ? "checked" : ""}><span></span></span>${t("upd.auto")}</label>
    <div class="hint small">${t("upd.auto_hint")}</div>
    <div class="row"><button class="btn" id="upd-check">${t("upd.check")}</button>
      ${U.available ? `<button class="btn primary" id="upd-install">${t("upd.install")}</button>` : ""}</div>` : ""}`);
  if (!admin) return;
  $("#upd-auto", box).onchange = async (e) => {
    const on = e.target.checked;
    if (!await act(null, () => api("/api/update/settings", {body: {auto_update: on}}), t("common.saved"))) e.target.checked = !on;
  };
  $("#upd-check", box).onclick = async (e) => {
    const r = await act(e.currentTarget, () => api("/api/update/check", {body: {}}));
    if (!r) return;
    if (r.status === "up_to_date") toast(t("upd.st_up_to_date"), "ok");
    setUpdate(box);
  };
  const inst = $("#upd-install", box);
  if (inst) inst.onclick = async (e) => {
    if (!await confirmBox(esc(t("upd.confirm", {v: U.latest})), t("upd.install"))) return;
    const r = await act(e.currentTarget, () => api("/api/update/install", {body: {}}));
    if (!r) { setUpdate(box); return; }
    toast(t("upd.installing"), "ok");
    waitForRestart(box, U.latest, U.version);
  };
}

// «Hozir oʻrnatish»dan keyin server ataylab toʻxtaydi: «aloqa yoʻq» xatosi oʻrniga kutish holati koʻrsatiladi,
// yangi versiya ko'tarilgach sahifa qayta yuklanadi (oyna yopilib qayta ochilmagan holatlar uchun ham).
function waitForRestart(box, latest, current) {
  const started = Date.now();
  const paint = (key) => {
    if (!box.isConnected) return;
    box.innerHTML = cardSec(t("upd.title"), t("upd.sub"),
      `<div class="notice">${esc(t(key, {v: latest || ""}))}</div>`);
  };
  paint("upd.wait");
  let down = false;
  const tick = async () => {
    let ver = null;
    try {
      const r = await fetch("/api/update", {credentials: "same-origin", cache: "no-store"});
      if (r.ok) ver = (await r.json()).version;
      else if (r.status === 401) ver = "?";
    } catch (_) { down = true; }
    if (ver && ver !== current) { location.reload(); return; }
    if (!down && ver === current && Date.now() - started > 90 * 1000) { paint("upd.wait_long"); return; }
    if (Date.now() - started > 4 * 60 * 1000) { paint("upd.wait_long"); return; }
    setTimeout(tick, 3000);
  };
  setTimeout(tick, 3000);
}

// ------------------------------------------------------------------ aloqa kanallari (2.11.0)
// Nomzodlar istalgan kanaldan yozadi: Telegram bot, WhatsApp, Instagram, Messenger, YouTube izohlari, e-pochta, sayt chati.
// Hammasi bitta agentga tushadi. Yo'riqnoma, narx va havolalar serverdan keladi (channels/guides.py, 4 tilda).
const CH_FIELDS = {
  tgbot: [["token", "secret"]],
  whatsapp: [["phone_number_id"], ["waba_id"], ["access_token", "secret"], ["app_secret", "secret"]],
  instagram: [["ig_user_id"], ["access_token", "secret"], ["app_secret", "secret"]],
  messenger: [["page_id"], ["page_token", "secret"], ["app_secret", "secret"]],
  youtube: [["client_id"], ["client_secret", "secret"], ["mode", "select", ["approve", "auto"]], ["reply_cap", "num", 0, 200, 30],
    ["poll_minutes", "num", 5, 1440, 10], ["keywords"], ["reply_text", "area"]],
  email: [["address"], ["username"], ["password", "secret"], ["imap_host"], ["imap_port", "num", 1, 65535, 993],
    ["smtp_host"], ["smtp_port", "num", 1, 65535, 465], ["from_name"], ["window_hours", "num", 1, 720, 72]],
  webchat: [["origins", "area"], ["title"], ["greeting", "area"], ["color", "color"], ["lang", "select", ["", "uz", "ru", "en"]],
    ["window_hours", "num", 1, 168, 24]],
};
const CH_LANGS = {uz: "O'zbekcha", ru: "Русский", en: "English"};
const chLabel = (f) => { const k = "ib.f_" + f; const v = t(k); return v === k ? f : v; };

// Kanal xatosi: «kod: tafsilot» → tushunarli matn; maydon nomlari o'z tilida, yuborish xatosining sababi ham ko'rinadi.
function chErrText(raw) {
  const d = String(raw || "").replace(/^ch_/, "");
  if (!d) return "";
  const i = d.indexOf(":");
  const code = (i < 0 ? d : d.slice(0, i)).trim(), det = i < 0 ? "" : d.slice(i + 1).trim();
  const k = "err.ch_" + code, known = t(k);
  if (known === k) return d.length > 220 ? d.slice(0, 220) + "…" : d;
  if (!det) return known;
  if (["missing_fields", "bad_field"].includes(code)) return `${known}: ${det.split(",").map((f) => chLabel(f.trim())).join(", ")}`;
  if (["bad_origin", "send_failed", "check_failed", "network", "no_permission", "not_found", "rate_limited"].includes(code))
    return `${known} (${det.length > 140 ? det.slice(0, 140) + "…" : det})`;
  return known;
}
async function chAct(btn, fn, okMsg) {
  const old = btn ? btn.innerHTML : null;
  if (btn) { btn.disabled = true; btn.innerHTML = `<i class="spin"></i>${old}`; }
  try { const r = await fn(); if (okMsg) toast(okMsg, "ok"); return r; }
  catch (e) { if (e.status !== 401) toast(String(e.detail || "").startsWith("ch_") ? chErrText(e.detail) : errText(e), "bad"); return undefined; }
  finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
}
const chCopy = (text) => `<div class="ib-copy"><code class="cn-copy">${esc(text)}</code><button class="btn ghost sm" data-copy="${esc(text)}">${t("ib.copy")}</button></div>`;
function chBindCopy(root) {
  $$("[data-copy]", root).forEach((b) => b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); toast(t("ib.copied"), "ok"); } catch (e) { toast(t("ib.copy_fail"), "bad"); }
  });
}
const chLinks = (links) => links.length ? `<div class="small">${links.map((l) => `<a href="${esc(l)}" target="_blank" rel="noopener noreferrer">${esc(linkLabel(l))}</a>`).join(" · ")}</div>` : "";
function chGuide(g, open) {
  return `<details class="more ib-guide" ${open ? "open" : ""}><summary>${t("ib.guide")}</summary>
    <ol class="small cn-steps">${g.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
    ${g.note ? `<div class="notice warn small">${esc(g.note)}</div>` : ""}
    ${chLinks(g.links)}
    <div class="small"><b>${t("ib.price")}:</b> ${esc(g.price)} <span class="faint">· ${t("cn.checked", {d: g.checked})}</span></div></details>`;
}

async function pageInbox() {
  const c = $("#content");
  if (!isAdmin()) { c.innerHTML = `<div class="notice">${t("ib.need_admin")}</div>`; return; }
  if (!S.ib) c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  try { S.ib = await api("/api/inbox?lang=" + S.lang); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "inbox") return;
  const D = S.ib, G = D.guides;
  c.innerHTML = `<div class="col gap-lg ib">
    <div class="notice small">${t("ib.explain")}</div>
    <div class="vacs roles-grid">${D.channels.map(chCard).join("")}</div>
    ${D.youtube ? `<div class="card" id="ib-yt"><div class="card-h"><h2 class="grow">${t("ib.yt_title")}</h2>
      <button class="btn sm" id="ib-yt-poll">${ic15("refresh")} ${t("ib.yt_poll")}</button></div><div class="card-b col gap" id="ib-yt-b"><div class="empty">${t("common.loading")}</div></div></div>` : ""}
    ${tunnelCard(D)}
    <div class="card"><div class="card-h"><div class="grow"><h2>${t("ib.unavailable")}</h2></div></div><div class="card-b col gap">
      ${G.unavailable.map((u) => `<div class="small"><b>${esc(u.name)}</b> — ${esc(u.why)}</div>`).join("")}</div></div>
    <div class="card"><div class="card-h"><div class="grow"><h2>${t("ib.address")}</h2><div class="sub">${t("ib.rotate_hint")}</div></div>
      <button class="btn sm" id="ib-rotate">${ic15("refresh")} ${t("ib.rotate")}</button></div></div>
  </div>`;
  $$(".ib-ch", c).forEach((el) => chCardBind(el, el.dataset.kind));
  tunnelBind();
  $("#ib-rotate").onclick = async (e) => {
    if (await confirmBox(t("ib.rotate_q"), t("ib.rotate"), true) &&
        await chAct(e.currentTarget, () => api("/api/inbox/rotate-token", {body: {}}), t("ib.rotated"))) pageInbox();
  };
  if (D.youtube) { ytComments(); $("#ib-yt-poll").onclick = async (e) => {
    const r = await chAct(e.currentTarget, () => api("/api/inbox/youtube/poll", {body: {}}));
    if (r) { toast(t("ib.yt_polled", {n: r.new}), "ok"); ytComments(); }
  }; }
  if (!S.ibMsg) {
    S.ibMsg = true;
    window.addEventListener("message", (e) => {
      if (e.origin === location.origin && e.data === "hr-connector-done" && S.page === "inbox") pageInbox().catch(() => {});
    });
  }
}

const chTitle = (kind) => t("ib.k_" + kind);

function chBadge(ch) {
  if (ch.enabled && ch.status === "error") return `<span class="badge bad">${t("ib.st_error")}</span>`;
  if (ch.enabled && ch.running) return `<span class="badge ok">${t("ib.st_on")}</span>`;
  if (ch.enabled) return `<span class="badge warn">${t("ib.st_wait")}</span>`;
  if (ch.missing.length) return `<span class="badge">${t("ib.st_setup")}</span>`;
  return `<span class="badge info">${t("ib.st_ready")}</span>`;
}
function chCard(ch) {
  const D = S.ib, c = ch.config || {}, g = D.guides.channels[ch.kind];
  const who = c.bot_username ? "@" + c.bot_username : c.ig_username ? "@" + c.ig_username : c.page_name || c.channel_title || c.address || "";
  const onlyOauth = ch.kind === "youtube" && ch.missing.length && ch.missing.every((f) => f === "oauth");
  const anySecret = Object.values(ch.secret || {}).some((s) => s.set);
  return `<div class="card ib-ch" data-kind="${esc(ch.kind)}"><div class="card-b col gap">
    <div class="row between"><div class="row wrap"><b>${chTitle(ch.kind)}</b>${guideBtn(ch.kind)}${chBadge(ch)}</div>
      <label class="switch" title="${t("ib.enabled")}"><input type="checkbox" data-en ${ch.enabled ? "checked" : ""}><span></span></label></div>
    <div class="small">${t("ib.d_" + ch.kind)}</div>
    ${who ? `<div class="small"><span class="faint">${t("ib.account")}:</span> ${esc(who)}</div>` : ""}
    <div class="small faint">${esc(g.price)}</div>
    ${ch.enabled && ch.last_error ? `<div class="small bad-t">${esc(chErrText(ch.last_error))}</div>` : ""}
    ${ch.needs_public && !D.urls.public ? `<div class="notice warn small">${t("ib.need_tunnel")}</div>` : ""}
    <div class="row wrap">
      <button class="btn ${ch.missing.length && !onlyOauth ? "primary" : ""} sm" data-do="setup">${t(ch.missing.length ? "ib.setup" : "ib.settings")}</button>
      ${ch.kind === "youtube" && (onlyOauth || c.channel_id) ? `<button class="btn ${onlyOauth ? "primary" : ""} sm" data-do="oauth">${t(c.channel_id ? "ib.yt_relogin" : "ib.yt_login")}</button>` : ""}
      ${ch.missing.length ? "" : `<button class="btn sm" data-do="test">${t("ib.test")}</button>`}
      ${anySecret || ch.enabled || c.channel_id ? `<button class="btn ghost sm" data-do="disconnect">${t("ib.disconnect")}</button>` : ""}</div>
  </div></div>`;
}
async function ytLogin(btn) {
  const w = window.open("about:blank", "hr_connector", "width=560,height=720");
  const r = await chAct(btn, () => api("/api/inbox/youtube/oauth", {body: {}}));
  if (!r) { if (w) w.close(); return; }
  if (w) { w.location.href = r.url; toast(t("cn.oauth_opened")); } else { location.href = r.url; }
}
function chCardBind(el, kind) {
  $("[data-en]", el).onchange = async (e) => {
    const on = e.target.checked;
    const r = await chAct(null, () => api(`/api/inbox/${kind}/enable`, {body: {enabled: on}}), t(on ? "ib.turned_on" : "ib.turned_off"));
    if (!r) e.target.checked = !on;
    pageInbox();
  };
  $$("[data-do]", el).forEach((b) => b.onclick = async (e) => {
    const btn = e.currentTarget, what = b.dataset.do;
    if (what === "setup") chSetup(kind);
    else if (what === "oauth") ytLogin(btn);
    else if (what === "test") {
      const r = await chAct(btn, () => api(`/api/inbox/${kind}/test`, {body: {}}));
      if (r) { const info = Object.values(r.info || {}).filter((v) => typeof v === "string" && v).slice(0, 3).join(" · ");
        toast(t("ib.test_ok") + (info ? ` · ${info}` : ""), "ok"); }
    } else if (what === "disconnect") {
      if (await confirmBox(t("ib.disconnect_q", {name: chTitle(kind)}), t("ib.disconnect"), true) &&
          await chAct(btn, () => api(`/api/inbox/${kind}/disconnect`, {body: {}}), t("ib.disconnected"))) pageInbox();
    }
  });
}

function chSetup(kind) {
  const D = S.ib, ch = D.channels.find((x) => x.kind === kind), g = D.guides.channels[kind], c = ch.config || {};
  const hint = (name) => { const k = "ib.h_" + name, v = t(k); return v === k ? "" : `<span class="hint">${v}</span>`; };
  const fld = ([name, type, a, b, def]) => {
    const lab = chLabel(name) + hint(name);
    if (type === "secret") {
      const s = ch.secret[name] || {};
      return `<label class="f">${lab}<input class="input" type="password" autocomplete="new-password" spellcheck="false" data-f="${name}" data-secret
        placeholder="${s.set ? esc(t("ib.saved", {l: s.last4 ? "…" + s.last4 : ""})) : ""}"></label>`;
    }
    const v = name === "window_hours" ? ch.window_hours : c[name];
    if (type === "area") return `<label class="f">${lab}<textarea class="input" rows="3" data-f="${name}">${esc(Array.isArray(v) ? v.join("\n") : v ?? "")}</textarea></label>`;
    if (type === "select") {
      const cur = v ?? a[0];
      return `<label class="f">${lab}<select class="input" data-f="${name}">${a.map((o) => opt(o, name === "lang" && o ? CH_LANGS[o] : t(`ib.o_${name}_${o || "auto"}`), cur === o)).join("")}</select></label>`;
    }
    if (type === "num") return `<label class="f">${lab}<input class="input" type="number" min="${a}" max="${b}" data-f="${name}" data-num value="${esc(v ?? "")}" placeholder="${def}"></label>`;
    return `<label class="f">${lab}<input class="input" data-f="${name}" spellcheck="false" value="${esc(v ?? "")}" ${type === "color" ? 'placeholder="#0f766e" maxlength="7"' : ""}></label>`;
  };
  let place = "";
  if (["whatsapp", "instagram", "messenger"].includes(kind)) {
    place = `<div class="col gap"><b class="small">${t("ib.meta_hook")}</b>
      ${D.urls.public ? "" : `<div class="notice warn small">${t("ib.need_tunnel")}</div>`}
      <div class="small faint">${t("ib.hook_url")}</div>${chCopy(D.urls.hooks[kind])}
      <div class="small faint">${t("ib.verify_token")}</div>${chCopy(c.verify_token || "")}
      <div class="small faint">${t("ib.meta_fields_" + kind)}</div></div>`;
  } else if (kind === "webchat") {
    place = `<div class="col gap"><b class="small">${t("ib.widget_code")}</b>
      ${D.urls.public ? "" : `<div class="notice warn small">${t("ib.need_tunnel")}</div>`}
      ${chCopy(D.urls.widget)}<div class="small faint">${t("ib.widget_hint")}</div></div>`;
  } else if (kind === "youtube") {
    place = `<div class="col gap"><b class="small">${t("ib.yt_redirect")}</b>${chCopy(D.urls.youtube_redirect)}
      <div class="small faint">${t("ib.yt_redirect_hint")}</div>
      <div class="row wrap">${c.channel_title ? `<span class="badge ok">${esc(c.channel_title)}</span>` : `<span class="badge warn">${t("ib.yt_not_logged")}</span>`}
        <button class="btn sm" id="ch-oauth">${t(c.channel_id ? "ib.yt_relogin" : "ib.yt_login")}</button></div></div>`;
  }
  const m = modal(chTitle(kind), `<div class="col gap-lg">
      <div class="small">${t("ib.d_" + kind)}</div>
      ${chGuide(g, ch.missing.length > 0)}
      <div class="grid2">${CH_FIELDS[kind].map(fld).join("")}</div>
      ${Object.keys(ch.secret || {}).length ? `<div class="small faint">${t("ib.secret_hint")}</div>` : ""}
      ${place}</div>`,
    `<button class="btn" data-close>${t("common.cancel")}</button>
     ${ch.enabled ? "" : `<button class="btn" id="ch-save">${t("ib.save_only")}</button>`}
     <button class="btn primary" id="ch-save-on">${t(ch.enabled ? "common.save" : "ib.save_on")}</button>`, "wide");
  chBindCopy(m);
  if ($("#ch-oauth", m)) $("#ch-oauth", m).onclick = (e) => ytLogin(e.currentTarget);
  const save = async (btn, enable) => {
    const fields = {};
    $$("[data-f]", m).forEach((el) => {
      const v = el.value.trim();
      if (el.hasAttribute("data-secret")) { if (v) fields[el.dataset.f] = v; }
      else if (el.hasAttribute("data-num")) { if (v !== "") fields[el.dataset.f] = Number(v); }
      else fields[el.dataset.f] = v;
    });
    const r = await chAct(btn, () => api(`/api/inbox/${kind}`, {method: "PUT", body: {fields}}));
    if (!r) return;
    if (enable && !r.enabled) {
      if (r.missing.length) { toast(chErrText("missing_fields: " + r.missing.join(", ")), "bad"); await pageInbox(); chSetup(kind); return; }
      if (!(await chAct(btn, () => api(`/api/inbox/${kind}/enable`, {body: {enabled: true}})))) { await pageInbox(); chSetup(kind); return; }
    }
    toast(t(enable && !ch.enabled ? "ib.saved_on" : "ib.saved_ok"), "ok");
    closeModal();
    pageInbox();
  };
  if ($("#ch-save", m)) $("#ch-save", m).onclick = (e) => save(e.currentTarget, false);
  $("#ch-save-on", m).onclick = (e) => save(e.currentTarget, !ch.enabled);
}

function tunnelCard(D) {
  const T = D.tunnel, g = D.guides.tunnel;
  const st = T.running ? (T.public_base ? ["ok", "ib.tn_on"] : ["warn", "ib.tn_starting"])
    : T.mode === "manual" && T.public_url ? ["info", "ib.tn_manual_on"] : ["", "ib.tn_off"];
  const needs = D.channels.some((ch) => ch.needs_public && ch.enabled);
  return `<div class="card" id="ib-tn"><div class="card-h"><div class="grow"><h2>${t("ib.tn_title")} ${guideBtn("tunnel")}</h2><div class="sub">${t("ib.tn_sub")}</div></div>
      <span class="badge ${st[0]}">${t(st[1])}</span></div>
    <div class="card-b col gap">
      ${needs && !D.urls.public ? `<div class="notice warn small">${t("ib.tn_needed")}</div>` : ""}
      ${D.urls.public ? `<div class="small faint">${t("ib.tn_addr")}</div>${chCopy(D.urls.base)}` : ""}
      ${T.error ? `<div class="small bad-t">${esc(chErrText(T.error))}</div>` : ""}
      ${!T.installed && T.mode !== "manual" ? `<div class="notice warn small">${t("ib.tn_install")}</div>` : ""}
      <div class="grid2">
        <label class="f">${t("ib.tn_mode")}<select class="input" id="tn-mode">${["quick", "token", "manual"].map((m) => opt(m, t("ib.tn_m_" + m), T.mode === m)).join("")}</select>
          <span class="hint" id="tn-mode-h">${t("ib.tn_mh_" + T.mode)}</span></label>
        <label class="f tn-tok">${t("ib.tn_token")}<input class="input" type="password" autocomplete="new-password" spellcheck="false" id="tn-token"
          placeholder="${T.token_set ? esc(t("ib.saved", {l: ""})) : ""}"></label>
        <label class="f tn-url">${t("ib.tn_url")}<input class="input" id="tn-url" spellcheck="false" placeholder="https://hr.example.com" value="${esc(T.public_url || "")}"></label>
      </div>
      <div class="row wrap">
        <button class="btn sm" id="tn-save">${t("common.save")}</button>
        <button class="btn primary sm tn-run" id="tn-start">${ic15("play")} ${t(T.running ? "ib.tn_restart" : "ib.tn_start")}</button>
        ${T.running ? `<button class="btn sm" id="tn-stop">${ic15("stop")} ${t("ib.tn_stop")}</button>` : ""}</div>
      ${chGuide(g, false)}
      ${T.log && T.log.length ? `<details class="more"><summary>${t("ib.tn_log")}</summary><pre class="cn-args">${esc(T.log.join("\n"))}</pre></details>` : ""}
    </div></div>`;
}
function tunnelBind() {
  const mode = $("#tn-mode");
  if (!mode) return;
  const sync = () => {
    const m = mode.value;
    $(".tn-tok").classList.toggle("hidden", m !== "token");
    $(".tn-url").classList.toggle("hidden", m === "quick");
    $(".tn-run").classList.toggle("hidden", m === "manual");
    $("#tn-mode-h").textContent = t("ib.tn_mh_" + m);
  };
  mode.onchange = sync; sync();
  const body = () => ({mode: mode.value, public_url: $("#tn-url").value.trim(), token: $("#tn-token").value.trim() || null});
  $("#tn-save").onclick = async (e) => { if (await chAct(e.currentTarget, () => api("/api/tunnel", {method: "PUT", body: body()}), t("ib.saved_ok"))) pageInbox(); };
  $("#tn-start").onclick = async (e) => {
    const btn = e.currentTarget;
    if (!(await chAct(btn, () => api("/api/tunnel", {method: "PUT", body: body()})))) return;
    if (await chAct(btn, () => api("/api/tunnel/start", {body: {}}), t("ib.tn_started"))) pageInbox();
  };
  if ($("#tn-stop")) $("#tn-stop").onclick = async (e) => { if (await chAct(e.currentTarget, () => api("/api/tunnel/stop", {body: {}}), t("ib.tn_stopped"))) pageInbox(); };
}

async function ytComments() {
  const box = $("#ib-yt-b");
  if (!box) return;
  let r;
  try { r = await api("/api/inbox/youtube/comments"); } catch (e) { box.innerHTML = `<div class="notice bad small">${esc(chErrText(e.detail) || errText(e))}</div>`; return; }
  const pend = r.items.filter((x) => x.status === "pending"), rest = r.items.filter((x) => x.status !== "pending");
  const item = (x, btns) => `<div class="ib-cm" data-cid="${esc(x.id)}"><div class="row between wrap"><b class="small">${esc(x.author || "—")}</b>
      <span class="faint small">${esc(fmtTime(x.at))}${x.video_id ? ` · <a href="https://www.youtube.com/watch?v=${encodeURIComponent(x.video_id)}" target="_blank" rel="noopener noreferrer">${t("ib.yt_video")}</a>` : ""}</span></div>
    <div class="small">${esc(x.text)}</div>
    ${btns ? `<div class="row"><button class="btn primary sm" data-yt="reply">${t("ib.yt_reply")}</button><button class="btn ghost sm" data-yt="dismiss">${t("ib.yt_dismiss")}</button></div>`
      : `<span class="badge ${x.status === "replied" ? "ok" : ""}">${t("ib.yt_st_" + x.status)}${x.reason ? " · " + t("ib.yt_r_" + x.reason) : ""}</span>`}</div>`;
  box.innerHTML = `<div class="small faint">${t("ib.yt_quota", {u: r.units, n: r.replies})}</div>
    <div class="small"><span class="faint">${t("ib.yt_reply_text")}:</span> ${esc(r.reply_text)}</div>
    ${pend.length ? pend.map((x) => item(x, true)).join("") : `<div class="empty">${t("ib.yt_none")}</div>`}
    ${rest.length ? `<details class="more"><summary>${t("ib.yt_history", {n: rest.length})}</summary><div class="col gap">${rest.slice(0, 30).map((x) => item(x, false)).join("")}</div></details>` : ""}`;
  $$("[data-yt]", box).forEach((b) => b.onclick = async (e) => {
    const cid = b.closest(".ib-cm").dataset.cid, how = b.dataset.yt;
    if (how === "reply" && !(await confirmBox(t("ib.yt_reply_q"), t("ib.yt_reply")))) return;
    if (await chAct(e.currentTarget, () => api(`/api/inbox/youtube/comments/${encodeURIComponent(cid)}/${how}`, {body: {}}), t(how === "reply" ? "ib.yt_replied" : "ib.yt_dismissed"))) ytComments();
  });
}

// ------------------------------------------------------------------ telefon qo'ng'iroqlari (2.12.0)
// Haqiqiy telefon raqami: ElevenLabs ovozli agenti kiruvchi qo'ng'iroqlarga javob beradi va (rozilik bo'lsa) o'zi qo'ng'iroq qiladi.
// Raqamni ulash yo'riqnomasi, narxlar va manbalar serverdan keladi (phone/guides.py, 4 tilda).
function phErrText(raw) {
  const d = String(raw || "").replace(/^ph_/, "");
  if (!d) return "";
  const i = d.indexOf(":");
  const code = (i < 0 ? d : d.slice(0, i)).trim(), det = i < 0 ? "" : d.slice(i + 1).trim();
  const k = "err.ph_" + code, known = t(k);
  if (known === k) return d.length > 220 ? d.slice(0, 220) + "…" : d;
  if (!det) return known;
  if (["bad_field", "missing_fields"].includes(code)) return `${known}: ${det.split(",").map((f) => phLabel(f.trim())).join(", ")}`;
  if (code === "off_hours") return `${known} (${det})`;
  if (code === "no_permission") return t("err.ph_no_permission_n", {p: esc(det.slice(0, 60))});
  if (["call_failed", "failed", "invalid", "network", "not_found", "conflict", "rate_limited", "server", "bad_number"].includes(code))
    return `${known} (${det.length > 140 ? det.slice(0, 140) + "…" : det})`;
  return known;
}
// 3.10.1: kalit to'g'ri, lekin ElevenLabs'da ba'zi ruxsatlar yoqilmagan — qaysilari ekanini aniq aytamiz
const phPermNote = (D) => (D.key && D.key.set && (D.missing_perms || []).length)
  ? `<div class="notice warn small">${t("ph.perm_missing", {p: D.missing_perms.map((p) => `<b>${esc(p)}</b>`).join(", ")})}</div>` : "";
const phLabel = (f) => { const k = "ph.f_" + f, v = t(k); return v === k ? f : v; };
async function phAct(btn, fn, okMsg) {
  const old = btn ? btn.innerHTML : null;
  if (btn) { btn.disabled = true; btn.innerHTML = `<i class="spin"></i>${old}`; }
  try { const r = await fn(); if (okMsg) toast(okMsg, "ok"); return r; }
  catch (e) { if (e.status !== 401) toast(String(e.detail || "").startsWith("ph_") ? phErrText(e.detail) : errText(e), "bad"); return undefined; }
  finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
}
const phLinks = (links) => links.length ? `<div class="small">${links.map((l) => `<a href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.title)}</a>`).join(" · ")}</div>` : "";
const phSteps = (steps) => `<ol class="small cn-steps">${steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>`;
const phSrc = (G) => `<span class="faint">· ${t("cn.checked", {d: G.checked})}</span>`;
const phDur = (s) => { s = Number(s) || 0; return s >= 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : `0:${String(s).padStart(2, "0")}`; };

async function pageCalls() {
  const c = $("#content");
  if (!isAdmin()) { c.innerHTML = `<div class="notice">${t("ph.need_admin")}</div>`; return; }
  if (!S.ph) c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let roles = [];
  try {
    [S.ph, roles] = await Promise.all([api("/api/phone?lang=" + S.lang), api("/api/roles").then((r) => r.roles).catch(() => [])]);
  } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "calls") return;
  const D = S.ph, on = D.key.set;
  c.innerHTML = `<div class="col gap-lg ph">
    <div class="notice small">${t("ph.explain")}</div>
    ${phStatusCard(D)}
    ${phKeyCard(D)}
    ${on ? phSettingsCard(D, roles) + phNumberCard(D) + phCallCard(D) : ""}
    ${on ? `<div class="card"><div class="card-h"><h2 class="grow">${t("ph.history")}</h2>
      <select class="input sm" id="ph-dir"><option value="">${t("common.all")}</option>${["inbound", "outbound"].map((d) => opt(d, t("ph.dir_" + d))).join("")}</select></div>
      <div class="card-b" id="ph-hist"><div class="empty">${t("common.loading")}</div></div></div>
      <div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.consents")}</h2><div class="sub">${t("ph.consents_sub")}</div></div></div>
      <div class="card-b col gap" id="ph-cons"><div class="empty">${t("common.loading")}</div></div></div>
      ${phWebhookCard(D)}` : ""}
    ${phLegalCard(D.guides)}
  </div>`;
  phBind(c, D);
  if (on) { phHistory(); phConsents(); }
}

function phStatusCard(D) {
  const n = D.number || {}, steps = [
    [D.key.set, t("ph.s_key")],
    [!!D.agent_id, t("ph.s_agent")],
    [!!n.number, t("ph.s_number")],
    [D.attached, t("ph.s_live")],
  ];
  const acc = D.account || {};
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.status")}</h2>
      ${D.synced_at ? `<div class="sub">${t("ph.synced", {t: fmtTime(D.synced_at)})}</div>` : ""}</div>
      ${D.key.set ? `<button class="btn sm" id="ph-sync">${ic15("refresh")} ${t("ph.sync")}</button>` : ""}</div>
    <div class="card-b col gap">
      ${D.paused ? `<div class="notice warn small">${t("ph.paused")}</div>` : ""}
      <div class="ph-steps">${steps.map(([ok, label], i) => `<div class="ph-step ${ok ? "ok" : ""}"><span class="ph-dot">${ok ? "✓" : i + 1}</span>${esc(label)}</div>`).join("")}</div>
      ${acc.tier ? `<div class="small"><span class="faint">${t("ph.plan")}:</span> <b>${esc(acc.tier)}</b>${acc.character_limit ? ` · ${t("ph.credits", {u: Number(acc.character_count || 0).toLocaleString(), n: Number(acc.character_limit).toLocaleString()})}` : ""}</div>` : ""}
      ${D.last_error ? `<div class="small bad-t">${esc(phErrText(D.last_error))}${D.last_error_at ? ` <span class="faint">· ${esc(fmtTime(D.last_error_at))}</span>` : ""}</div>` : ""}
      ${n.number && D.attached ? `<div class="small">${t("ph.live_line", {n: esc(n.number)})}</div>` : ""}
      ${D.first_message ? `<div class="small"><span class="faint">${t("ph.first_msg")}:</span> «${esc(D.first_message)}»</div>` : ""}
    </div></div>`;
}

function phKeyCard(D) {
  const G = D.guides, k = G.key;
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.key")}</h2><div class="sub">${D.key.set ? t("ph.key_saved", {l: esc(D.key.last4 || "")}) : t("ph.key_sub")}</div></div>
      ${D.key.set ? `<span class="badge ok">${t("ph.key_ok")}</span>` : ""}</div>
    <div class="card-b col gap">
      ${phPermNote(D)}
      <div class="keyrow"><input class="input grow" id="ph-key" type="password" autocomplete="off" spellcheck="false" placeholder="${D.key.set ? "••••••••••••••••" : "sk_…"}">
        <button class="btn primary" id="ph-key-save">${t("ph.key_save")}</button>
        ${D.key.set ? `<button class="btn ghost" id="ph-key-forget">${t("ph.key_forget")}</button>` : ""}</div>
      <details class="more ib-guide" ${D.key.set ? "" : "open"}><summary>${t("ph.key_guide")}</summary>
        ${phSteps(k.steps)}${phLinks(k.links)}
        <div class="small"><b>${t("ib.price")}:</b> ${esc(k.price)} ${phSrc(G)}</div>
        <table class="t pv-t ph-plans"><thead><tr><th>${t("ph.plan")}</th><th>${t("ph.month")}</th><th>${t("ph.minutes")}</th></tr></thead>
          <tbody>${G.plans.map((p) => `<tr><td>${esc(p.plan)}</td><td>${esc(p.price)}</td><td>${esc(p.minutes)}</td></tr>`).join("")}</tbody></table></details>
    </div></div>`;
}

function phSettingsCard(D, roles) {
  const s = D.settings, en = roles.filter((r) => r.enabled || r.slug === s.role);
  const tg = (k) => `<label class="row"><span class="switch"><input type="checkbox" data-set="${k}" ${s[k] ? "checked" : ""}><span></span></span>${t("ph.f_" + k)}</label>`;
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.settings")}</h2><div class="sub">${t("ph.settings_sub")}</div></div></div>
    <div class="card-b col gap">
      <div class="grid2">
        <label class="f">${t("ph.f_role")}<span class="hint">${t("ph.h_role")}</span><select class="input" id="ph-role">${opt("", t("ph.role_auto", {r: D.role || "—"}), !s.role)}${en.map((r) => opt(r.slug, r.title, r.slug === s.role)).join("")}</select></label>
        <label class="f">${t("ph.f_lang")}<span class="hint">${t("ph.h_lang")}</span><select class="input" id="ph-lang">${opt("", t("ph.lang_auto"), !s.lang)}${["uz", "uz_cyrl", "ru", "en"].map((l) => opt(l, t("lang." + l), l === s.lang)).join("")}</select></label>
      </div>
      <div class="f">${t("ph.f_voice")}<span class="hint">${t("ph.h_voice")}</span>
        <div class="row wrap"><b id="ph-vname">${esc(s.voice_name || (s.voice_id ? s.voice_id : t("ph.voice_default")))}</b>
          <button class="btn sm" id="ph-voice">${t("ph.voice_pick")}</button>
          ${s.voice_id ? `<button class="btn ghost sm" id="ph-vplay">▶ ${t("ph.voice_listen")}</button>` : ""}</div></div>
      <label class="f">${t("ph.f_tts_model")}<span class="hint">${t("ph.h_tts_model")}</span><select class="input" id="ph-tts">${D.tts_models.map((m) => opt(m, m, m === s.tts_model)).join("")}</select></label>
      <label class="f">${t("ph.f_greeting_extra")}<span class="hint">${t("ph.h_greeting_extra")}</span><textarea class="input" id="ph-greet" rows="2" maxlength="300">${esc(s.greeting_extra || "")}</textarea></label>
      <div class="grid2">${["inbound", "outbound", "notify", "eleven_voice"].map(tg).join("")}</div>
      <div class="grid2">
        <label class="f">${t("ph.f_daily_limit")}<span class="hint">${t("ph.h_daily_limit")}</span><input class="input" id="ph-limit" type="number" min="1" max="200" value="${esc(s.daily_limit)}"></label>
        <label class="f">${t("ph.f_keep_days")}<span class="hint">${t("ph.h_keep_days")}</span><input class="input" id="ph-keep" type="number" min="7" max="365" value="${esc(s.keep_days)}"></label>
      </div>
      <div class="row"><button class="btn primary" id="ph-save">${t("common.save")}</button></div>
    </div></div>`;
}

function phNumberCard(D) {
  const n = D.number || {}, G = D.guides;
  if (n.number) {
    return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.number")}</h2><div class="sub">${t("ph.prov_" + n.provider)}${n.sip_address ? ` · ${esc(n.sip_address)}` : ""}</div></div>
        <span class="badge ${D.attached ? "ok" : "warn"}">${t(D.attached ? "ph.attached" : "ph.detached")}</span></div>
      <div class="card-b col gap">
        <div class="ph-num">${esc(n.number)}${n.label && n.label !== n.number ? ` <span class="faint small">${esc(n.label)}</span>` : ""}</div>
        ${n.provider === "sip_trunk" ? `<div class="small"><span class="faint">${t("ph.inbound_uri")}:</span></div>${chCopy(`${n.number}@${G.sip_host}:5060;transport=tcp`)}` : ""}
        <div class="row wrap"><button class="btn sm" id="ph-num-edit">${t("ph.number_change")}</button><button class="btn ghost sm" id="ph-num-off">${t("ph.number_off")}</button></div>
      </div></div>`;
  }
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.number")}</h2><div class="sub">${t("ph.number_sub")}</div></div>
      <button class="btn primary sm" id="ph-num-add">${t("ph.number_add")}</button></div>
    <div class="card-b col gap">
      <div class="small faint">${t("ph.options_intro")} ${phSrc(G)}</div>
      ${G.options.map((o) => `<details class="more ib-guide"><summary><b>${esc(o.name)}</b>${PH_GUIDE.has(o.id) ? guideBtn("phone-" + o.id) : ""} — ${esc(o.best)}</summary>
        <div class="small"><b>${t("ib.price")}:</b> ${esc(o.price)}</div>${phSteps(o.steps)}${phLinks(o.links)}</details>`).join("")}
    </div></div>`;
}

function phCallCard(D) {
  const s = D.settings, n = D.number || {};
  const why = !s.outbound ? t("ph.call_off") : !n.number ? t("ph.call_no_number") : D.paused ? t("ph.paused") : "";
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.call")}</h2><div class="sub">${t("ph.call_sub", {n: D.today, m: s.daily_limit})}</div></div></div>
    <div class="card-b col gap">
      ${why ? `<div class="notice small">${why}</div>` : `
      <div class="grid2">
        <label class="f">${t("ph.f_to")}<input class="input" id="ph-to" inputmode="tel" placeholder="+998 90 123 45 67" maxlength="40"></label>
        <label class="f">${t("ph.f_name")}<input class="input" id="ph-name" maxlength="80"></label></div>
      <label class="f">${t("ph.f_purpose")}<span class="hint">${t("ph.h_purpose")}</span><textarea class="input" id="ph-purpose" rows="2" maxlength="300"></textarea></label>
      <div class="small faint">${t("ph.call_rules")}</div>
      <div class="row"><button class="btn primary" id="ph-call">${ic15("phone")} ${t("ph.call_btn")}</button></div>`}
    </div></div>`;
}

function phWebhookCard(D) {
  const G = D.guides;
  return `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.webhook")} ${guideBtn("phone-webhook")}</h2><div class="sub">${t("ph.webhook_sub")}</div></div>
      <span class="badge ${D.webhook ? "ok" : ""}">${t(D.webhook ? "ph.webhook_on" : "ph.webhook_off")}</span></div>
    <div class="card-b col gap">
      ${phSteps(G.webhook)}
      ${chCopy(D.hook_url)}
      <div class="keyrow"><input class="input grow" id="ph-wh" type="password" autocomplete="off" spellcheck="false" placeholder="${D.webhook ? "••••••••••••••••" : t("ph.webhook_ph")}">
        <button class="btn" id="ph-wh-save">${t("common.save")}</button>
        ${D.webhook ? `<button class="btn ghost" id="ph-wh-off">${t("ph.webhook_remove")}</button>` : ""}</div>
    </div></div>`;
}

const phLegalCard = (G) => `<div class="card"><div class="card-h"><div class="grow"><h2>${t("ph.legal")} ${guideBtn("phone-legal")}</h2></div></div>
  <div class="card-b"><ul class="small ph-legal">${G.legal.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div></div>`;

function phSettingsFields() {
  const f = {role: $("#ph-role").value, lang: $("#ph-lang").value, tts_model: $("#ph-tts").value, greeting_extra: $("#ph-greet").value,
    daily_limit: Number($("#ph-limit").value), keep_days: Number($("#ph-keep").value)};
  $$("[data-set]").forEach((x) => { f[x.dataset.set] = x.checked; });
  return f;
}

function phBind(c, D) {
  chBindCopy(c);
  const reload = () => pageCalls();
  $("#ph-sync")?.addEventListener("click", async (e) => {
    const r = await phAct(e.currentTarget, () => api("/api/phone/sync", {body: {}}));
    if (r) { toast(r.processed ? t("ph.synced_n", {n: r.processed}) : t("ph.synced_ok"), "ok"); reload(); }
  });
  $("#ph-key-save").onclick = async (e) => {
    const key = $("#ph-key").value.trim();
    if (!key) { $("#ph-key").focus(); return; }
    if (await phAct(e.currentTarget, () => api("/api/phone/key", {method: "PUT", body: {key}}), t("ph.key_checked"))) reload();
  };
  $("#ph-key-forget")?.addEventListener("click", async (e) => {
    if (await confirmBox(t("ph.key_forget_q"), t("ph.key_forget"), true) &&
        await phAct(e.currentTarget, () => api("/api/phone/key", {method: "DELETE"}), t("ph.key_forgot"))) reload();
  });
  if (!D.key.set) return;
  let voice = {voice_id: D.settings.voice_id, voice_name: D.settings.voice_name};
  $("#ph-voice").onclick = () => phVoicePicker((v) => { voice = v; $("#ph-vname").textContent = v.voice_name; });
  $("#ph-vplay")?.addEventListener("click", (e) => phPreview(e.currentTarget, voice.voice_id));
  $("#ph-save").onclick = async (e) => {
    const r = await phAct(e.currentTarget, () => api("/api/phone/settings", {method: "PUT", body: {fields: {...phSettingsFields(), ...voice}}}));
    if (!r) return;
    if (r.warning) toast(t("ph.saved_warn", {e: phErrText(r.warning)}), "bad"); else toast(t("common.saved"), "ok");
    reload();
  };
  $("#ph-num-add")?.addEventListener("click", () => phNumberForm(D));
  $("#ph-num-edit")?.addEventListener("click", () => phNumberForm(D));
  $("#ph-num-off")?.addEventListener("click", async (e) => {
    if (await confirmBox(t("ph.number_off_q"), t("ph.number_off"), true) &&
        await phAct(e.currentTarget, () => api("/api/phone/number", {method: "DELETE"}), t("ph.number_offed"))) reload();
  });
  $("#ph-call")?.addEventListener("click", async (e) => {
    const to = $("#ph-to").value.trim();
    if (!to) { $("#ph-to").focus(); return; }
    if (!(await confirmBox(t("ph.call_q", {to}), t("ph.call_btn")))) return;
    const r = await phAct(e.currentTarget, () => api("/api/phone/call", {body: {to, name: $("#ph-name").value.trim(), purpose: $("#ph-purpose").value.trim()}}), t("ph.call_started"));
    if (r) { $("#ph-to").value = ""; phHistory(); }
  });
  $("#ph-dir").onchange = () => phHistory();
  $("#ph-wh-save").onclick = async (e) => {
    const secret = $("#ph-wh").value.trim();
    if (!secret) { $("#ph-wh").focus(); return; }
    if (await phAct(e.currentTarget, () => api("/api/phone/webhook", {method: "PUT", body: {secret}}), t("common.saved"))) reload();
  };
  $("#ph-wh-off")?.addEventListener("click", async (e) => {
    if (await phAct(e.currentTarget, () => api("/api/phone/webhook", {method: "PUT", body: {secret: ""}}), t("ph.webhook_removed"))) reload();
  });
}

// Ovozni eshitib ko'rish: ElevenLabs o'sha ovozda tanlangan tilda qisqa salomlashuv aytadi (kalit egasining kreditidan, bir necha o'n belgi).
async function phPreview(btn, voiceId) {
  if (!voiceId) return;
  const old = btn.innerHTML;
  btn.disabled = true; btn.innerHTML = `<i class="spin"></i>${old}`;
  try {
    const r = await fetch("/api/phone/voice-preview", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({voice_id: voiceId, lang: $("#ph-lang")?.value || ""})});
    if (!r.ok) { let d = ""; try { d = (await r.json()).detail; } catch (_) {} throw new ApiError(r.status, d || "failed"); }
    const url = URL.createObjectURL(await r.blob()), a = new Audio(url);
    a.onended = () => URL.revokeObjectURL(url);
    await a.play();
  } catch (e) { if (e.status !== 401) toast(String(e.detail || "").startsWith("ph_") ? phErrText(e.detail) : errText(e), "bad"); }
  finally { if (btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
}

function phVoicePicker(onPick) {
  modal(t("ph.voice_pick"), `<div class="col gap">
    <div class="row"><input class="input grow" id="pv-q" placeholder="${t("ph.voice_search")}" maxlength="60"><button class="btn" id="pv-go">${t("ph.voice_find")}</button></div>
    <div class="small faint">${t("ph.voice_hint")}</div>
    <div class="col gap ph-voices" id="pv-list"><div class="empty">${t("common.loading")}</div></div></div>`, "", "wide");
  let player = null;
  const load = async () => {
    const box = $("#pv-list");
    box.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
    let r;
    try { r = await api("/api/phone/voices?search=" + encodeURIComponent($("#pv-q").value.trim())); }
    catch (e) { box.innerHTML = `<div class="notice bad small">${esc(String(e.detail || "").startsWith("ph_") ? phErrText(e.detail) : errText(e))}</div>`; return; }
    if (!box.isConnected) return;
    box.innerHTML = r.voices.length ? r.voices.map((v) => `<div class="ph-voice" data-id="${esc(v.voice_id)}" data-name="${esc(v.name)}">
      <div class="grow"><b>${esc(v.name)}</b><div class="small faint">${esc([v.gender, v.accent, v.category].filter(Boolean).join(" · "))}${v.languages.length ? ` · ${esc(v.languages.join(", "))}` : ""}</div></div>
      ${v.preview_url ? `<button class="btn ghost sm" data-sample="${esc(v.preview_url)}">▶ ${t("ph.voice_sample")}</button>` : ""}
      <button class="btn ghost sm" data-mine>▶ ${t("ph.voice_listen")}</button>
      <button class="btn primary sm" data-pick>${t("ph.voice_choose")}</button></div>`).join("") : `<div class="empty">${t("ph.voice_none")}</div>`;
    $$(".ph-voice", box).forEach((row) => {
      const v = {voice_id: row.dataset.id, voice_name: row.dataset.name};
      $("[data-sample]", row)?.addEventListener("click", (e) => {
        if (player) player.pause();
        const u = e.currentTarget.dataset.sample;
        if (!/^https:\/\//.test(u)) return;
        player = new Audio(u); player.play().catch(() => toast(t("ph.voice_play_fail"), "bad"));
      });
      $("[data-mine]", row).onclick = (e) => phPreview(e.currentTarget, v.voice_id);
      $("[data-pick]", row).onclick = () => { if (player) player.pause(); onPick(v); closeModal(); toast(t("ph.voice_picked", {v: v.voice_name}), "ok"); };
    });
  };
  $("#pv-go").onclick = load;
  $("#pv-q").onkeydown = (e) => { if (e.key === "Enter") load(); };
  load();
}

const PH_NUM_FIELDS = {
  twilio: [["number"], ["label"], ["twilio_sid"], ["twilio_token", "secret"]],
  sip_trunk: [["number"], ["label"], ["sip_address"], ["sip_transport", "select", ["tcp", "tls", "udp", "auto"]],
    ["sip_encryption", "select", ["disabled", "allowed", "required"]], ["sip_username"], ["sip_password", "secret"]],
};
function phNumberForm(D) {
  const n = D.number || {}, G = D.guides;
  let prov = n.provider || "twilio";
  const hint = (f) => { const k = "ph.h_" + f, v = t(k); return v === k ? "" : `<span class="hint">${v}</span>`; };
  const field = ([f, type, choices]) => {
    const cur = n[f] || (f === "sip_transport" ? "tcp" : f === "sip_encryption" ? "disabled" : "");
    if (type === "select") return `<label class="f">${phLabel(f)}${hint(f)}<select class="input" data-nf="${f}">${choices.map((c) => opt(c, t("ph.o_" + c), c === cur)).join("")}</select></label>`;
    const secret = type === "secret", keep = secret && n.provider === prov && n.number;
    return `<label class="f">${phLabel(f)}${hint(f)}<input class="input" data-nf="${f}" ${secret ? 'type="password" autocomplete="off"' : ""} spellcheck="false"
      value="${secret ? "" : esc(cur)}" placeholder="${keep ? t("ph.keep_secret") : f === "number" ? "+998 71 200 00 00" : ""}" maxlength="${f === "sip_address" ? 260 : 120}"></label>`;
  };
  const draw = () => {
    const opts = G.options.filter((o) => prov === "twilio" ? o.id === "twilio" : o.id !== "twilio");
    $("#pn-body").innerHTML = `<div class="grid2">${PH_NUM_FIELDS[prov].map(field).join("")}</div>
      ${prov === "sip_trunk" ? `<div class="small"><span class="faint">${t("ph.inbound_uri_hint")}</span></div>${chCopy(`+998XXXXXXXXX@${G.sip_host}:5060;transport=tcp`)}` : ""}
      ${opts.map((o) => `<details class="more ib-guide" ${opts.length === 1 ? "open" : ""}><summary><b>${esc(o.name)}</b>${PH_GUIDE.has(o.id) ? guideBtn("phone-" + o.id) : ""} — ${esc(o.best)}</summary>
        <div class="small"><b>${t("ib.price")}:</b> ${esc(o.price)} ${phSrc(G)}</div>${phSteps(o.steps)}${phLinks(o.links)}</details>`).join("")}`;
    chBindCopy($("#pn-body"));
  };
  modal(t("ph.number_add"), `<div class="col gap">
    <div class="seg" id="pn-prov">${["twilio", "sip_trunk"].map((p) => `<button data-p="${p}" class="${p === prov ? "on" : ""}">${t("ph.prov_" + p)}</button>`).join("")}</div>
    <div class="col gap" id="pn-body"></div></div>`,
    `<button class="btn ghost" data-close>${t("common.cancel")}</button><button class="btn primary" id="pn-save">${t("ph.number_connect")}</button>`, "wide");
  $$("#pn-prov button").forEach((b) => b.onclick = () => { prov = b.dataset.p; $$("#pn-prov button").forEach((x) => x.classList.toggle("on", x === b)); draw(); });
  $$("[data-close]").forEach((b) => b.onclick = closeModal);
  draw();
  $("#pn-save").onclick = async (e) => {
    const fields = {provider: prov};
    $$("[data-nf]", $("#pn-body")).forEach((x) => { const v = x.value.trim(); if (v) fields[x.dataset.nf] = v; });
    if (await phAct(e.currentTarget, () => api("/api/phone/number", {body: {fields}}), t("ph.number_connected"))) { closeModal(); pageCalls(); }
  };
}

async function phHistory() {
  const box = $("#ph-hist");
  if (!box) return;
  let r;
  try { r = await api("/api/phone/calls?limit=50&direction=" + ($("#ph-dir")?.value || "")); }
  catch (e) { box.innerHTML = `<div class="notice bad small">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  const badge = (x) => {
    const cls = x.status === "failed" || ["failed", "busy", "no_answer"].includes(x.result) ? "bad" : x.status === "done" ? "ok" : "warn";
    const k = x.result ? "ph.r_" + x.result : "ph.st_" + (x.status || "initiated"), tr = t(k);
    const label = tr === k ? (x.result || x.status) : tr;
    return `<span class="badge ${cls}">${esc(label)}</span>`;
  };
  box.innerHTML = r.calls.length ? `<table class="t pv-t ph-calls"><thead><tr><th>${t("ph.when")}</th><th></th><th>${t("ph.f_to")}</th><th>${t("ph.length")}</th><th>${t("ph.result")}</th><th>${t("ph.topic")}</th></tr></thead><tbody>
    ${r.calls.map((x) => `<tr data-call="${x.id}" class="clickable"><td>${esc(fmtTime(x.started_at || x.created_at))}</td><td>${x.direction === "outbound" ? "↗" : "↙"}</td>
      <td>${esc(x.number || "—")}</td><td>${phDur(x.duration)}</td><td>${badge(x)}</td><td>${esc(x.title || x.purpose || "")}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">${t("ph.history_none")}</div>`;
  $$("[data-call]", box).forEach((tr) => tr.onclick = () => phCallView(tr.dataset.call));
}

async function phCallView(id) {
  let r;
  try { r = await api("/api/phone/calls/" + encodeURIComponent(id)); } catch (e) { toast(String(e.detail || "").startsWith("ph_") ? phErrText(e.detail) : errText(e), "bad"); return; }
  const x = r.call || r;
  const turns = Array.isArray(x.transcript) ? x.transcript : [];
  modal(x.title || t("ph.call_title"), `<div class="col gap">
    <div class="small faint">${esc(fmtTime(x.started_at || x.created_at))} · ${t("ph.dir_" + (x.direction === "outbound" ? "outbound" : "inbound"))} · ${esc(x.number || "—")} · ${phDur(x.duration)}</div>
    ${x.purpose ? `<div class="small"><span class="faint">${t("ph.f_purpose")}:</span> ${esc(x.purpose)}</div>` : ""}
    ${x.summary ? `<div class="notice small">${esc(x.summary)}</div>` : ""}
    ${turns.length ? `<div class="col ph-tr">${turns.map((m) => `<div class="ph-turn ${m.role === "agent" ? "a" : "u"}"><span class="faint">${phDur(m.t)} · ${t(m.role === "agent" ? "ph.agent" : "ph.caller")}</span><div>${esc(m.text)}</div></div>`).join("")}</div>`
      : `<div class="empty">${t("ph.no_transcript")}</div>`}</div>`, "", "wide");
}

async function phConsents() {
  const box = $("#ph-cons");
  if (!box) return;
  let r;
  try { r = await api("/api/phone/consents"); } catch (e) { box.innerHTML = `<div class="notice bad small">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  const list = r.consents || [];
  box.innerHTML = `<div class="row wrap ph-cadd"><input class="input" id="pc-phone" inputmode="tel" placeholder="+998 90 123 45 67" maxlength="40">
      <select class="input" id="pc-allowed">${opt("1", t("ph.c_yes"), true)}${opt("0", t("ph.c_no"))}</select>
      <input class="input grow" id="pc-note" placeholder="${t("ph.c_note")}" maxlength="200"><button class="btn" id="pc-add">${t("ph.c_add")}</button></div>
    ${list.length ? `<table class="t pv-t"><tbody>${list.map((x) => `<tr><td>${esc(x.phone)}</td><td><span class="badge ${x.allowed ? "ok" : "bad"}">${t(x.allowed ? "ph.c_yes" : "ph.c_no")}</span></td>
      <td>${esc(x.note || "")}</td><td class="faint">${esc(fmtTime(x.at))}</td><td><button class="btn ghost sm" data-del="${esc(x.phone)}">${t("common.delete")}</button></td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">${t("ph.c_none")}</div>`}`;
  $("#pc-add").onclick = async (e) => {
    const phone = $("#pc-phone").value.trim();
    if (!phone) { $("#pc-phone").focus(); return; }
    if (await phAct(e.currentTarget, () => api("/api/phone/consents", {method: "PUT", body: {phone, allowed: $("#pc-allowed").value === "1", note: $("#pc-note").value.trim()}}), t("common.saved"))) phConsents();
  };
  $$("[data-del]", box).forEach((b) => b.onclick = async (e) => {
    if (await phAct(e.currentTarget, () => api("/api/phone/consents/" + encodeURIComponent(b.dataset.del), {method: "DELETE"}), t("ph.c_deleted"))) phConsents();
  });
}

// Sozlamalar → Ovoz: ElevenLabs kaliti shu yerda ham saqlanadi (bitta kalit — telefon, ovozli xabarlar va ovozlar uchun).
async function setEleven(box) {
  if (!isAdmin()) { box.innerHTML = ""; return; }
  let D;
  try { D = await api("/api/phone"); } catch (e) { if (box.isConnected && e.status !== 401) box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (!box.isConnected) return;
  const s = D.settings;
  box.innerHTML = cardSec(t("ph.el_title") + guideBtn("elevenlabs"), D.key.set ? t("ph.key_saved", {l: esc(D.key.last4 || "")}) : t("ph.el_sub"), `<div class="col gap">
    <div class="keyrow"><input class="input grow" id="el-key" type="password" autocomplete="off" spellcheck="false" placeholder="${D.key.set ? "••••••••••••••••" : "sk_…"}">
      <button class="btn primary" id="el-save">${t("ph.key_save")}</button>
      <a class="btn" href="https://elevenlabs.io/app/settings/api-keys" target="_blank" rel="noopener noreferrer">${t("ai.get_key")}</a></div>
    ${D.key.set ? `<label class="row"><span class="switch"><input type="checkbox" id="el-vm" ${s.eleven_voice !== false ? "checked" : ""}><span></span></span>${t("ph.f_eleven_voice")}</label>
      <div class="small faint">${t("ph.el_vm_hint", {v: esc(s.voice_name || t("ph.voice_default"))})}</div>` : ""}
    ${phPermNote(D)}
    <div class="small"><a href="#/calls">${t("ph.el_more")}</a></div></div>`);
  $("#el-save", box).onclick = async (e) => {
    const key = $("#el-key", box).value.trim();
    if (!key) { $("#el-key", box).focus(); return; }
    if (await phAct(e.currentTarget, () => api("/api/phone/key", {method: "PUT", body: {key}}), t("ph.key_checked"))) setEleven(box);
  };
  $("#el-vm", box)?.addEventListener("change", async (e) => {
    const on = e.target.checked;
    const r = await phAct(null, () => api("/api/phone/settings", {method: "PUT", body: {fields: {eleven_voice: on}}}), t("common.saved"));
    if (!r) e.target.checked = !on;
  });
}

// ------------------------------------------------------------------ qo'llanmalar (2.13.0)
// Matn serverdan keladi (recruiter/help, 4 tilda). Ovoz va video mijozning o'z kaliti bilan yaratiladi va keshlanadi.
const PH_GUIDE = new Set(["twilio", "zadarma", "telnyx"]);
const guideBtn = (slug) => `<a class="guide-q" href="#/help/${esc(slug)}" title="${esc(t("hl.open_guide"))}" aria-label="${esc(t("hl.open_guide"))}">?</a>`;
const hlEst = (e) => !e ? "" : e.engine === "eleven"
  ? t("hl.est_eleven", {c: e.chars, s: Math.round(e.seconds)})
  : t("hl.est_gemini", {s: Math.round(e.seconds), u: usd(e.usd)});

async function pageHelp() {
  const c = $("#content");
  if (S.param) return helpDetail(c, S.param);
  if (!S.hl || S.hl.lang !== S.lang) c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  try { S.hl = Object.assign(await api("/api/help?lang=" + S.lang), {lang: S.lang}); }
  catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "help" || S.param) return;
  const D = S.hl;
  c.innerHTML = `<div class="col gap-lg hl">
    <div class="hl-head"><div class="grow"><div class="notice small">${t("hl.explain")}</div></div>
      <input class="input hl-search" id="hl-q" type="search" placeholder="${esc(t("hl.search"))}" autocomplete="off"></div>
    <div id="hl-groups"></div></div>`;
  const draw = () => {
    const q = $("#hl-q").value.trim().toLowerCase();
    const hit = (g) => !q || (g.title + " " + g.summary).toLowerCase().includes(q);
    const html = D.groups.map((gr) => {
      const items = D.guides.filter((g) => g.group === gr.id && hit(g));
      return items.length ? `<div class="card"><div class="card-h"><h2>${esc(gr.title)}</h2></div><div class="card-b hl-list">
        ${items.map((g) => `<a class="hl-item" href="#/help/${esc(g.slug)}"><span class="hl-ic">${ic15(IC[g.icon] ? g.icon : "file")}</span>
          <span class="grow"><b>${esc(g.title)}</b><span class="small muted">${esc(g.summary)}</span></span>
          <span class="faint small nowrap">${t("hl.steps", {n: g.steps})}</span></a>`).join("")}</div></div>` : "";
    }).join("");
    $("#hl-groups").innerHTML = html || `<div class="card"><div class="empty">${t("hl.nothing")}</div></div>`;
  };
  $("#hl-q").oninput = draw;
  draw();
}

async function helpDetail(c, slug) {
  c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let D;
  try { D = await api(`/api/help/${encodeURIComponent(slug)}?lang=${S.lang}`); }
  catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div><p><a href="#/help">${t("hl.back")}</a></p>`; return; }
  if (S.page !== "help" || S.param !== slug) return;
  const g = D.guide;
  $("#page-title").textContent = g.title;
  c.innerHTML = `<div class="col gap-lg hl hl-detail">
    <div class="row gap"><a class="btn ghost sm" href="#/help">${ic15("back")} ${t("hl.back")}</a><span class="grow"></span>
      ${g.route ? `<a class="btn sm" href="${esc(g.route)}">${ic15("bolt")} ${t("hl.open_panel")}</a>` : ""}</div>
    <div class="card"><div class="card-b col gap">
      <div class="muted">${esc(g.summary)}</div>
      <ol class="hl-steps">${g.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
      ${g.note ? `<div class="notice warn small">${esc(g.note)}</div>` : ""}
      ${g.links.length ? `<div class="small"><b>${t("hl.links")}:</b> ${g.links.map((l) => `<a href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.title)}</a>`).join(" · ")}</div>` : ""}
      ${g.price ? `<div class="small"><b>${t("ib.price")}:</b> ${esc(g.price)}</div>` : ""}
      <div class="small faint">${t("cn.checked", {d: g.checked})}</div></div></div>
    <div class="card" id="hl-media"></div></div>`;
  helpMedia($("#hl-media"), slug, D);
}

function helpMedia(box, slug, D) {
  const m = D.media, est = hlEst(D.estimate);
  const player = m ? `${m.video ? `<video class="hl-video" controls preload="metadata" src="${esc(m.video)}"></video>` : ""}
      <audio class="hl-audio" controls preload="none" src="${esc(m.audio)}"></audio>
      ${m.current ? "" : `<div class="notice warn small">${t("hl.stale")}</div>`}` : "";
  let actions = "";
  if (D.can_build && D.estimate) {
    actions = `<div class="row gap wrap">
      ${!m || !m.current ? `<button class="btn primary" id="hl-audio">${ic15("speaker")} ${t("hl.make_audio")}</button>` : ""}
      ${!m || !m.current || !m.video ? `<button class="btn" id="hl-video">${ic15("film")} ${t("hl.make_video")}</button>` : ""}</div>
      ${!m || !m.current ? `<div class="small faint">${est}</div>` : ""}
      ${!m || !m.current || !m.video ? `<div class="small faint">${t("hl.video_note")}</div>` : ""}`;
  } else if (!m || !m.current) {
    actions = `<div class="small muted">${D.can_build ? t("hl.no_voice") : t("hl.ask_admin")}</div>`;
  }
  box.innerHTML = `<div class="card-h"><div class="grow"><h2>${t("hl.media_title")}</h2><div class="sub">${t("hl.media_sub")}</div></div></div>
    <div class="card-b col gap">${player}${actions}</div>`;
  const make = (kind) => async (e) => {
    const r = await act(e.currentTarget, () => api(`/api/help/${encodeURIComponent(slug)}/${kind}?lang=${S.lang}`, {body: {}}),
      kind === "video" ? t("hl.video_ready") : t("hl.audio_ready"));
    if (r && box.isConnected) helpMedia(box, slug, Object.assign({}, D, {media: r.media}));
  };
  const a = $("#hl-audio", box), v = $("#hl-video", box);
  if (a) a.onclick = make("audio");
  if (v) v.onclick = make("video");
}

// ------------------------------------------------------------------ 3.0.0: «Ustoz» — birinchi sozlash (5 qadam)
const US_STEPS = ["company", "roles", "ai", "channel", "test"];
async function pageUstoz() {
  const c = $("#content");
  if (!isAdmin()) { c.innerHTML = `<div class="notice">${t("ust.need_admin")}</div>`; return; }
  if (!S.us) c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let st, roles, prov, set;
  try {
    [st, roles, prov, set] = await Promise.all([api("/api/ustoz"), api("/api/roles").then((r) => r.roles),
      api("/api/settings/providers"), api("/api/settings")]);
  } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "ustoz") return;
  S.us = st;
  const open = US_STEPS.includes(S.param) ? S.param : (st.next || "test");
  const body = {company: usCompany, roles: usRoles, ai: usAi, channel: usChannel, test: usTest};
  c.innerHTML = `<div class="col gap-lg us">
    <div class="card"><div class="card-h"><div class="grow"><h2>${st.complete ? t("ust.done_title") : t("ust.title")}</h2>
        <div class="sub">${st.complete ? t("ust.done_sub") : t("ust.sub")}</div></div>${guideBtn("ustoz")}</div>
      <div class="card-b col gap">
        <div class="ph-steps us-steps">${US_STEPS.map((k, i) => `<a class="ph-step ${st.steps[k] ? "ok" : ""} ${k === open ? "cur" : ""}" href="#/ustoz/${k}"><span class="ph-dot">${st.steps[k] ? "✓" : i + 1}</span>${t("ust.s_" + k)}</a>`).join("")}</div>
        <div class="row wrap"><span class="small muted grow">${t("ust.progress", {n: st.done_count, m: st.total})}</span>
          ${st.complete ? `<a class="btn sm primary" href="#/home">${t("ust.to_home")}</a>` : `<button class="btn sm ghost" id="us-later">${t("ust.later")}</button>`}</div>
      </div></div>
    ${US_STEPS.map((k, i) => `<details class="card us-step ${st.steps[k] ? "ok" : ""}" data-s="${k}" ${k === open ? "open" : ""}>
      <summary class="card-h"><span class="ph-dot">${st.steps[k] ? "✓" : i + 1}</span><div class="grow"><h2>${t("ust.s_" + k)}</h2><div class="sub">${t("ust.h_" + k)}</div></div></summary>
      <div class="card-b col gap">${body[k](st, {roles, prov, set})}</div></details>`).join("")}
  </div>`;
  usBind(c, st, {roles, prov, set});
}
const usNext = () => { S.param = null; go("#/ustoz"); };
function usCompany(st, d) {
  const co = d.set.company || {};
  const f = (id, k, v, ph) => `<label class="f">${t("ust.f_" + k)}<input class="input" id="${id}" value="${esc(v || "")}" placeholder="${esc(t(ph))}" maxlength="200"></label>`;
  return `<div class="grid2">${f("us-co-n", "name", co.name, "ust.ph_name")}${f("us-co-i", "industry", co.industry, "ust.ph_industry")}</div>
    ${f("us-co-a", "address", co.address, "ust.ph_address")}
    <div class="row wrap"><span class="small faint grow">${t("ust.co_more")} <a href="#/settings/company">${t("nav.settings")}</a></span>
      <button class="btn primary" id="us-co-save">${t("common.save")}</button></div>`;
}
function usRoles(st, d) {
  const rows = d.roles.map((r) => `<label class="us-role"><span class="switch"><input type="checkbox" data-role="${esc(r.slug)}" ${r.enabled ? "checked" : ""}><span></span></span>
    <span class="grow"><b>${esc(roleTitle(r))}</b>${r.hr ? ` <span class="badge">HR</span>` : ""}${r.goal && S.lang.startsWith("uz") ? `<span class="small muted us-desc">${esc(S.lang === "uz_cyrl" ? toCyrillic(r.goal) : r.goal)}</span>` : ""}</span></label>`).join("");
  return `<div class="us-roles">${rows}</div>
    <div class="row wrap"><span class="small faint grow">${t("ust.roles_more")} <a href="#/roles">${t("nav.roles")}</a></span>
      <button class="btn primary" id="us-roles-ok">${t("ust.continue")}</button></div>`;
}
function usAi(st, d) {
  const list = d.prov.providers.filter((p) => p.id !== "custom");
  const has = list.filter((p) => p.has_key);
  const pick = (has[0] || list.find((p) => p.id === "gemini") || list[0] || {}).id;
  const head = st.steps.ai
    ? `<div class="notice ok small">${t("ust.ai_ok")}${has.length ? ": " + has.map((p) => esc(p.name)).join(", ") : ""}</div>`
    : (has.length ? `<div class="notice warn small">${t("ust.ai_saved_off")} <a href="#/settings/ai">${t("ust.ai_open")}</a></div>` : "");
  return `${head}
    <label class="f">${t("ust.f_provider")}<span class="hint">${t("ust.h_provider")}</span>
      <select class="input" id="us-pv">${list.map((p) => opt(p.id, p.name + (p.has_key ? " ✓" : ""), p.id === pick)).join("")}</select></label>
    <div class="row wrap"><a class="btn sm" id="us-pv-link" target="_blank" rel="noopener noreferrer" href="#">${ic15("plane")} ${t("ust.get_key")}</a>
      <span class="small faint grow" id="us-pv-note"></span></div>
    <div class="keyrow"><input class="input grow" id="us-key" type="password" autocomplete="off" spellcheck="false" placeholder="${esc(t("ust.ph_key"))}">
      <button class="btn primary" id="us-key-save">${t("ust.check_save")}</button></div>
    <div id="us-key-res"></div>
    <div class="small faint">${t("pv.privacy")} <a href="#/settings/ai">${t("ust.ai_open")}</a></div>`;
}
function usChannel(st) {
  const tg = {on: ["ok", t("status.tg_on")], connecting: ["warn", t("status.tg_connecting")], error: ["bad", t("status.tg_error")], off: ["", t("status.tg_off")]}[st.telegram] || ["", t("status.tg_off")];
  return `<div class="row wrap"><span class="status-line"><i class="dot ${tg[0]}"></i><span>${tg[1]}</span></span>
      ${st.channels.length ? `<span class="small">${t("ust.ch_on")}: ${st.channels.map((k) => `<span class="badge ok">${esc(ctChan(k))}</span>`).join(" ")}</span>` : ""}</div>
    <div class="small muted">${t("ust.ch_text")}</div>
    <div class="row wrap"><a class="btn ${st.steps.channel ? "" : "primary"}" href="#/settings/telegram">${t("ust.ch_tg")}</a>
      <a class="btn" href="#/inbox">${t("ust.ch_other")}</a><a class="btn ghost" href="#/calls">${t("ust.ch_phone")}</a></div>`;
}
function usTest(st, d) {
  const en = d.roles.filter((r) => r.enabled);
  if (!en.length) return `<div class="notice warn small">${t("err.us_no_roles")}</div>`;
  const first = en[0];
  return `${st.steps.ai ? "" : `<div class="notice warn small">${t("err.us_no_ai")}</div>`}
    <label class="f">${t("ust.f_role")}<select class="input" id="us-t-role">${en.map((r) => opt(r.slug, roleTitle(r), r.slug === first.slug)).join("")}</select></label>
    <label class="f">${t("ust.f_msg")}<textarea class="input" id="us-t-text" rows="2" maxlength="1000">${esc(t(first.hr ? "ust.msg_hr" : "ust.msg_other"))}</textarea></label>
    <div class="row"><span class="small faint grow">${t("ust.test_note")}</span><button class="btn primary" id="us-t-send" ${st.steps.ai ? "" : "disabled"}>${ic15("send")} ${t("ust.send")}</button></div>
    <div id="us-t-out"></div>`;
}
function usBind(c, st, d) {
  const later = $("#us-later", c);
  if (later) later.onclick = async (e) => {
    if (await act(e.currentTarget, () => api("/api/ustoz", {body: {dismissed: true}}))) { toast(t("ust.later_toast"), "ok"); go("#/home"); }
  };
  $("#us-co-save", c).onclick = async (e) => {
    const v = (id) => $("#" + id, c).value.trim();
    if (!v("us-co-n")) { toast(t("ust.need_name"), "bad"); $("#us-co-n", c).focus(); return; }
    const r = await act(e.currentTarget, () => api("/api/settings/company", {body: {name: v("us-co-n"), industry: v("us-co-i"), address: v("us-co-a")}}), t("common.saved"));
    if (r) { if (S.me) S.me.company = v("us-co-n"); const cn = $("#co-name"); if (cn) cn.textContent = v("us-co-n"); usNext(); }
  };
  $$("[data-role]", c).forEach((cb) => cb.onchange = async (e) => {
    const want = e.target.checked;
    if (!await act(null, () => api(`/api/roles/${encodeURIComponent(e.target.dataset.role)}/enabled`, {body: {enabled: want}}), want ? t("roles.enabled_toast") : t("roles.disabled_toast"))) e.target.checked = !want;
    else refreshNav();
  });
  $("#us-roles-ok", c).onclick = async (e) => {
    if (await act(e.currentTarget, () => api("/api/ustoz", {body: {roles_ok: true}}))) usNext();
  };
  const pv = $("#us-pv", c), link = $("#us-pv-link", c), note = $("#us-pv-note", c);
  const syncPv = () => {
    const p = d.prov.providers.find((x) => x.id === pv.value) || {};
    link.href = p.key_url || "#"; link.classList.toggle("hidden", !p.key_url);
    const nk = "pv.note_" + p.id;
    note.textContent = p.has_key ? t("ust.key_saved", {k: p.masked || ""}) : (t(nk) === nk ? (p.note || "") : t(nk));
  };
  pv.onchange = syncPv; syncPv();
  $("#us-key-save", c).onclick = async (e) => {
    const key = $("#us-key", c).value.trim(), pid = pv.value, out = $("#us-key-res", c), btn = e.currentTarget;
    const p = d.prov.providers.find((x) => x.id === pid) || {};
    if (!key && !p.has_key) { toast(t("ust.need_key"), "bad"); $("#us-key", c).focus(); return; }
    out.innerHTML = `<div class="check wait"><div class="hd"><span class="ic">…</span><div class="grow"><div class="ttl">${t("ai.checking")}</div></div></div></div>`;
    const r = await act(btn, () => api(`/api/settings/providers/${pid}/test`, {body: key ? {api_key: key} : {}}));
    if (!r) { out.innerHTML = ""; return; }
    if (!r.ok) {
      const k = "pv.e_" + r.code, why = t(k) === k ? t("pv.e_unknown") : t(k);
      out.innerHTML = `<div class="check bad" role="alert"><div class="hd"><span class="ic">!</span><div class="grow"><div class="ttl">${t("ai.bad_title")}</div><div class="why">${esc(why)}</div>${r.detail ? `<div class="g">${t("pv.says")}: ${esc(r.detail)}</div>` : ""}</div></div></div>`;
      return;
    }
    if (key && !(await act(btn, () => api(`/api/settings/providers/${pid}`, {body: {api_key: key}})))) { out.innerHTML = ""; return; }
    toast(t("ust.key_ok"), "ok");
    refreshStatus();
    usNext();
  };
  const role = $("#us-t-role", c), text = $("#us-t-text", c);
  if (role) role.onchange = () => {
    const r = d.roles.find((x) => x.slug === role.value);
    text.value = t(r && r.hr ? "ust.msg_hr" : "ust.msg_other");
  };
  const send = $("#us-t-send", c);
  if (send) send.onclick = async (e) => {
    const out = $("#us-t-out", c), msg = text.value.trim();
    if (!msg) { toast(t("err.us_empty"), "bad"); return; }
    out.innerHTML = `<div class="small muted">${t("chat.thinking")}</div>`;
    const r = await act(e.currentTarget, () => api("/api/ustoz/test", {body: {slug: role.value, text: msg}}));
    if (!r) { out.innerHTML = ""; return; }
    out.innerHTML = `<div class="chat us-chat"><div class="msg candidate">${esc(msg)}</div><div class="msg agent"><div class="k">AI · ${esc(r.role)}</div>${esc(r.reply)}</div></div>
      <div class="notice ok small">${r.state.complete ? t("ust.all_done") : t("ust.test_ok")}</div>`;
    S.us = r.state;
    $$(".us-steps .ph-step", c).forEach((a, i) => { const k = US_STEPS[i]; a.classList.toggle("ok", !!r.state.steps[k]); $(".ph-dot", a).textContent = r.state.steps[k] ? "✓" : i + 1; });
  };
}
// birinchi kirishda (admin, sozlash tugamagan, «Keyinroq» bosilmagan) — bir marta «Ustoz» ochiladi
function usAutoOpen(us) {
  if (!us || us.complete || us.dismissed || !isAdmin()) return false;
  try { if (sessionStorage.getItem("hr.us_auto")) return false; sessionStorage.setItem("hr.us_auto", "1"); } catch (e) { return false; }
  go("#/ustoz");
  return true;
}

// ------------------------------------------------------------------ 3.0.0: Kontaktlar — barcha kanallar bir joyda
function ctChan(k) {
  const a = t("ib.k_" + k);
  if (a !== "ib.k_" + k) return a;
  const b = t("ct.ch_" + k);
  return b !== "ct.ch_" + k ? b : k;
}
async function pageContacts() {
  S.ctf = S.ctf || {q: "", channel: ""};
  const c = $("#content");
  c.innerHTML = `<div class="split ct"><div class="list"><div class="list-f">
      <div class="row"><input class="input grow" id="ct-q" type="search" placeholder="${esc(t("ct.search"))}" value="${esc(S.ctf.q)}">${guideBtn("contacts")}</div>
      <div class="row"><select class="input" id="ct-ch"><option value="">${t("ct.all_channels")}</option></select><span class="small faint grow" id="ct-n"></span></div></div>
      <div class="items" id="ct-items"><div class="empty">${t("common.loading")}</div></div></div>
    <div class="detail" id="ct-detail"><div class="empty">${t("ct.pick")}</div></div></div>`;
  let timer = null;
  $("#ct-q").oninput = (e) => { clearTimeout(timer); timer = setTimeout(() => { S.ctf.q = e.target.value; ctList(); }, 250); };
  $("#ct-ch").onchange = (e) => { S.ctf.channel = e.target.value; ctList(); };
  if (!S.roleTitles) api("/api/roles").then((r) => { S.roleTitles = Object.fromEntries(r.roles.map((x) => [x.slug, roleTitle(x)])); }).catch(() => {});
  await ctList();
  if (S.param) ctDetail(S.param);
}
async function ctList() {
  const box = $("#ct-items");
  if (!box) return;
  let d;
  try { d = await api(`/api/contacts?q=${encodeURIComponent(S.ctf.q)}&channel=${encodeURIComponent(S.ctf.channel)}`); }
  catch (e) { box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "contacts") return;
  const sel = $("#ct-ch");
  sel.innerHTML = `<option value="">${t("ct.all_channels")}</option>${d.channels.map((k) => opt(k, ctChan(k), k === S.ctf.channel)).join("")}`;
  $("#ct-n").textContent = t("ct.count", {n: d.total, m: d.all});
  box.innerHTML = d.contacts.length ? d.contacts.map((x, i) => `<div class="ci ${x.key === S.param ? "on" : ""}" data-key="${esc(x.key)}">${avatar({id: i, name: x.name || x.username || x.phones[0] || "?"})}
      <div style="min-width:0"><div class="nm">${esc(x.name || (x.username ? "@" + x.username : "") || x.phones[0] || t("ct.no_name"))}</div>
        <div class="sub">${[x.username && x.name ? "@" + x.username : "", x.phones[0] || ""].filter(Boolean).map(esc).join(" · ")}</div>
        <div class="ct-badges">${x.channels.map((k) => `<span class="badge">${esc(ctChan(k))}</span>`).join("")}${x.sources > 1 ? `<span class="badge ok">${t("ct.merged", {n: x.sources})}</span>` : ""}</div></div>
      <div class="small faint">${esc(fmtTime(x.last_at))}</div></div>`).join("")
    : `<div class="empty">${S.ctf.q || S.ctf.channel ? t("ct.none_found") : t("ct.empty")}</div>`;
  $$(".ci", box).forEach((el) => el.onclick = () => {
    $$(".ci", box).forEach((x) => x.classList.toggle("on", x === el));
    history.replaceState(null, "", "#/contacts/" + el.dataset.key); S.param = el.dataset.key;
    ctDetail(el.dataset.key);
  });
}
async function ctDetail(key) {
  const box = $("#ct-detail");
  if (!box) return;
  box.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let d;
  try { d = await api(`/api/contacts/${encodeURIComponent(key)}`); } catch (e) { box.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.param !== key) return;
  const ct = d.contact, rt = S.roleTitles || {};
  const src = (it) => it.type === "candidate" ? `${t("ct.src_hr")}${it.vacancy ? " · " + esc(it.vacancy) : ""}`
    : it.type === "role_chat" ? esc(rt[it.role] || it.role || t("ct.src_role")) : t("ct.src_call");
  const btn = (it) => it.type === "candidate" ? `<a class="btn sm" href="#/candidates/${it.id}">${t("ct.open_cand")}</a>`
    : it.type === "role_chat" ? `<button class="btn sm" data-rchat="${it.id}">${t("ct.open_chat")}</button>`
    : `<a class="btn sm ghost" href="#/calls">${t("nav.calls")}</a>`;
  const ev = (e) => e.kind === "call"
    ? `<div class="ct-call">${icon("phone").replace("<svg", '<svg width="14" height="14"')} ${t(e.dir === "in" ? "ct.call_in" : "ct.call_out")}${e.text ? " · " + esc(e.text) : ""}${e.source ? ` <span class="faint">(${esc(e.source)})</span>` : ""}<span class="t">${esc(fmtFull(e.at))}</span></div>`
    : `<div class="msg ${e.dir === "in" ? "candidate" : "agent"}"><div class="k">${esc(ctChan(e.channel))}${e.source ? " · " + esc(e.source === "hr" ? t("ct.src_hr") : (rt[e.source] || e.source)) : ""}</div>${esc(e.text)}<div class="t">${esc(fmtFull(e.at))}</div></div>`;
  box.innerHTML = `<div class="d-head">${avatar({id: 0, name: ct.name || ct.username || "?"}, "lg")}<div class="grow" style="min-width:0">
      <h2 style="margin:0">${esc(ct.name || (ct.username ? "@" + ct.username : "") || ct.phones[0] || t("ct.no_name"))}</h2>
      <div class="facts">${ct.username ? `<span>@${esc(ct.username)}</span>` : ""}${ct.phones.map((p) => `<span>${esc(p)}</span>`).join("")}${ct.channels.map((k) => `<span>${esc(ctChan(k))}</span>`).join("")}</div></div></div>
    <div class="d-body"><div class="ct-src">${ct.items.map((it) => `<div class="ct-row"><span class="badge">${esc(ctChan(it.channel))}</span><span class="grow">${src(it)}</span><span class="small faint">${esc(fmtTime(it.at))}</span>${btn(it)}</div>`).join("")}</div>
      <h3 style="margin:18px 0 8px">${t("ct.timeline")}</h3>
      ${d.timeline.length ? `<div class="chat">${d.timeline.map(ev).join("")}</div>` : `<div class="empty small">${t("ct.no_msgs")}</div>`}</div>`;
  $$("[data-rchat]", box).forEach((b) => b.onclick = () => { S.rchat = +b.dataset.rchat; S.rcf = {role: "", status: ""}; go("#/roles/chats"); });
}

boot();

// ------------------------------------------------------------------ 3.9.0: Tabriklar (bayramlar va shaxsiy sanalar)
const GR_LANGS = ["uz", "uz_cyrl", "ru", "en"];
const GR_TONES = ["samimiy", "rasmiy", "dostona"];
const grStatus = (s) => `<span class="badge ${({sent: "ok", approved: "ok", failed: "bad", draft: "warn", o_done: "ok", o_approved: "ok", o_calling: "ok", o_failed: "bad", o_new: "warn"})[s] || ""}">${t("gr.st_" + s)}</span>`;
const grDay = (iso) => { const d = parseDate(iso + "T00:00:00"); return d ? d.toLocaleDateString(document.documentElement.lang || "uz", {day: "numeric", month: "long", weekday: "short"}) : iso; };
async function pageGreet() {
  S.grTab = S.grTab || "queue";
  const c = $("#content");
  c.innerHTML = `<div class="empty">${t("common.loading")}</div>`;
  let d;
  try { d = await api("/api/greet"); } catch (e) { c.innerHTML = `<div class="notice bad">${esc(errText(e))}</div>`; return; }
  if (S.page !== "greet") return;
  S.gr = d;
  const notes = [];
  if (!d.enabled) notes.push(`<div class="notice warn row between"><span>${t("gr.role_off")}</span>${S.locked ? "" : `<button class="btn sm primary" id="gr-on">${t("gr.turn_on")}</button>`}</div>`);
  if (!d.telegram) notes.push(`<div class="notice warn">${t("gr.no_tg")}</div>`);
  if (d.paused) notes.push(`<div class="notice warn">${t("gr.paused")}</div>`);
  const tabs = ["queue", "orders", "contacts", "holidays", "settings"];
  c.innerHTML = `<div class="col gap-lg">
    <div class="row between"><div><h1 style="margin:0">${t("nav.greet")}</h1><div class="small faint">${t("gr.lead")}</div></div></div>
    ${notes.join("")}
    <div class="seg" id="gr-tabs">${tabs.map((k) => `<button data-v="${k}" class="${S.grTab === k ? "on" : ""}">${t("gr.tab_" + k)}${k === "contacts" ? ` (${d.contacts.length})` : k === "orders" && d.orders.items.some((o) => o.status === "new") ? ` (${d.orders.items.filter((o) => o.status === "new").length})` : ""}</button>`).join("")}</div>
    <div id="gr-body"></div></div>`;
  $("#gr-on")?.addEventListener("click", (e) => act(e.currentTarget, async () => { await api("/api/roles/tabrikchi/enabled", {body: {enabled: true}}); pageGreet(); refreshNav(); }, t("gr.turned_on")));
  $$("#gr-tabs button").forEach((b) => b.onclick = () => { S.grTab = b.dataset.v; pageGreet(); });
  ({queue: grQueue, orders: grOrders, contacts: grContacts, holidays: grHolidays, settings: grSettings})[S.grTab]($("#gr-body"), d);
}
function grQueue(box, d) {
  const pending = d.sends.filter((s) => s.status === "draft").length;
  const byDay = {};
  for (const s of d.sends.slice().reverse()) (byDay[s.day] = byDay[s.day] || []).push(s);
  const days = Object.keys(byDay).sort((a, b) => (a >= d.today) === (b >= d.today) ? (a >= d.today ? a.localeCompare(b) : b.localeCompare(a)) : (a >= d.today ? -1 : 1));
  const up = d.upcoming.slice(0, 12);
  box.innerHTML = `<div class="col gap-lg">
    <div class="row"><button class="btn sm" id="gr-prep">${icon("refresh")}${t("gr.prepare")}</button>
      ${pending ? `<button class="btn sm primary" id="gr-all">${icon("check")}${t("gr.approve_all", {n: pending})}</button>` : ""}
      <span class="small faint grow">${t(d.settings.mode === "auto" ? "gr.mode_auto_hint" : "gr.mode_approve_hint", {h: esc(d.settings.hour)})}</span></div>
    ${days.length ? days.map((day) => `<div class="card"><div class="card-h"><h2>${esc(grDay(day))}</h2>${day < d.today ? `<span class="badge">${t("gr.past")}</span>` : ""}</div>
      <div class="card-b col">${byDay[day].map(grSendHtml).join("")}</div></div>`).join("") : `<div class="empty">${t(d.contacts.length ? "gr.queue_empty" : "gr.no_contacts")}</div>`}
    <div class="card"><div class="card-h"><h2>${t("gr.upcoming")}</h2></div><div class="card-b">
      ${up.length ? `<table class="t"><tbody>${up.map((u) => `<tr><td>${esc(grDay(u.day))}</td><td><b>${esc(u.title)}</b></td><td class="small faint" title="${esc(u.names.join(", "))}">${t("gr.people", {n: u.count})}</td></tr>`).join("")}</tbody></table>` : `<div class="small faint">${t("gr.upcoming_none")}</div>`}
    </div></div></div>`;
  $("#gr-prep").onclick = (e) => act(e.currentTarget, async () => { const r = await api("/api/greet/prepare", {body: {}}); toast(t("gr.prepared", {n: r.made}), "ok"); pageGreet(); });
  $("#gr-all")?.addEventListener("click", (e) => act(e.currentTarget, async () => { await api("/api/greet/approve_all", {body: {}}); pageGreet(); }, t("gr.approved")));
  $$("[data-gs]", box).forEach((b) => b.onclick = () => grSendAct(b));
}
function grSendHtml(s) {
  const today = S.gr.today, open = s.status !== "sent" && s.status !== "skipped" && s.day >= today;
  const btn = (a, label, cls = "") => `<button class="btn sm ${cls}" data-gs="${a}" data-id="${s.id}">${label}</button>`;
  return `<div class="gr-send" style="border-top:1px solid var(--line-2);padding-top:10px">
    <div class="row between"><div><b>${esc(s.contact_name)}</b> <span class="small faint">${esc(s.titles.join(" + "))}</span></div>
      <div class="row">${s.source === "ai" ? `<span class="badge">AI</span>` : s.source === "template" ? `<span class="badge">${t("gr.src_template")}</span>` : ""}${grStatus(s.status)}</div></div>
    <div style="white-space:pre-wrap;margin:8px 0">${esc(s.text)}</div>
    ${s.error ? `<div class="small" style="color:var(--bad)">${esc(s.error)}</div>` : ""}
    ${s.status === "sent" ? `<div class="small faint">${t("gr.sent_at", {t: esc(fmtTime(s.sent_at))})}</div>` : ""}
    ${open ? `<div class="row">${s.status === "draft" ? btn("approve", t("gr.approve"), "primary") : ""}
      ${s.day === today && s.status !== "draft" ? btn("send", t(s.status === "failed" ? "gr.retry" : "gr.send_now")) : ""}
      ${btn("edit", t("gr.edit"), "ghost")}${btn("regen", t("gr.regen"), "ghost")}${btn("skip", t("gr.skip"), "ghost")}</div>` : ""}</div>`;
}
async function grSendAct(b) {
  const id = +b.dataset.id, a = b.dataset.gs, s = S.gr.sends.find((x) => x.id === id);
  if (a === "edit") {
    const m = modal(t("gr.edit_title", {name: esc(s.contact_name)}), `<textarea class="input" id="gr-txt" rows="8">${esc(s.text)}</textarea>`,
      `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="gr-save">${t("common.save")}</button>`);
    $("#gr-save", m).onclick = (e) => act(e.currentTarget, async () => { await api(`/api/greet/sends/${id}`, {method: "PUT", body: {text: $("#gr-txt", m).value}}); closeModal(); pageGreet(); }, t("common.saved"));
    return;
  }
  if (a === "send" && !(await confirmBox(t("gr.send_confirm", {name: esc(s.contact_name)}), t("gr.send_now")))) return;
  await act(b, async () => { await api(`/api/greet/sends/${id}/${a}`, {body: {}}); pageGreet(); }, a === "send" ? t("gr.sent") : null);
}
function grContacts(box, d) {
  box.innerHTML = `<div class="col gap-lg">
    <div class="row"><button class="btn sm primary" id="gr-add">${icon("plus")}${t("gr.add")}</button><button class="btn sm" id="gr-imp">${icon("file")}${t("gr.import")}</button>
      <span class="small faint grow">${t("gr.contacts_hint")}</span></div>
    ${d.contacts.length ? `<div class="card"><div class="card-b"><table class="t"><thead><tr><th>${t("gr.f_name")}</th><th>Telegram</th><th>${t("gr.f_lang")}</th><th>${t("gr.f_relation")}</th><th>${t("gr.f_birthday")}</th><th></th></tr></thead><tbody>
      ${d.contacts.map((x) => `<tr data-cid="${x.id}" style="cursor:pointer;${x.enabled ? "" : "opacity:.5"}"><td><b>${esc(x.name)}</b>${x.address ? `<div class="small faint">${esc(x.address)}</div>` : ""}</td>
        <td class="small">${esc(x.telegram || "—")}</td><td>${esc(t("gr.lang_" + x.lang))}</td><td class="small">${esc(x.relation || "—")}</td><td class="small">${esc(x.birthday || "—")}</td>
        <td>${x.enabled ? "" : `<span class="badge">${t("gr.off")}</span>`}</td></tr>`).join("")}</tbody></table></div></div>` : `<div class="empty">${t("gr.no_contacts")}</div>`}</div>`;
  $("#gr-add").onclick = () => grContactModal(null);
  $("#gr-imp").onclick = grImportModal;
  $$("[data-cid]", box).forEach((r) => r.onclick = () => grContactModal(d.contacts.find((x) => x.id === +r.dataset.cid)));
}
function grContactModal(x) {
  x = x || {lang: "uz", tone: "samimiy", gender: "", enabled: true, skip: []};
  const fld = (id, label, v, ph = "") => `<label class="f">${label}<input class="input" id="${id}" value="${esc(v || "")}" placeholder="${esc(ph)}"></label>`;
  const m = modal(x.id ? esc(x.name) : t("gr.add"), `<div class="grid2">
      ${fld("gc-name", t("gr.f_name"), x.name)}${fld("gc-addr", t("gr.f_address"), x.address, t("gr.ph_address"))}
      ${fld("gc-tg", "Telegram", x.telegram, t("gr.ph_tg"))}${fld("gc-rel", t("gr.f_relation"), x.relation, t("gr.ph_relation"))}
      <label class="f">${t("gr.f_lang")}<select class="input" id="gc-lang">${GR_LANGS.map((l) => opt(l, t("gr.lang_" + l), l === x.lang)).join("")}</select></label>
      <label class="f">${t("gr.f_tone")}<select class="input" id="gc-tone">${GR_TONES.map((l) => opt(l, t("gr.tone_" + l), l === x.tone)).join("")}</select></label>
      <label class="f">${t("gr.f_gender")}<select class="input" id="gc-gen">${["", "f", "m"].map((g) => opt(g, t("gr.gen_" + (g || "none")), g === x.gender)).join("")}</select></label>
      ${fld("gc-bd", t("gr.f_birthday"), x.birthday, t("gr.ph_date"))}
      ${fld("gc-ws", t("gr.f_work_since"), x.work_since, "2020-09-01")}
      <label class="row" style="align-self:end"><span class="switch"><input type="checkbox" id="gc-on" ${x.enabled ? "checked" : ""}><span></span></span>${t("gr.f_enabled")}</label></div>
    <label class="f">${t("gr.f_note")}<textarea class="input" id="gc-note" rows="3" placeholder="${esc(t("gr.ph_note"))}">${esc(x.note || "")}</textarea></label>`,
    `${x.id ? `<button class="btn bad ghost" id="gc-del">${t("common.delete")}</button>` : ""}<span class="grow"></span><button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="gc-save">${t("common.save")}</button>`);
  $("#gc-save", m).onclick = (e) => act(e.currentTarget, async () => {
    const v = (id) => $("#" + id, m).value.trim();
    const body = {name: v("gc-name"), address: v("gc-addr"), telegram: v("gc-tg"), relation: v("gc-rel"), lang: v("gc-lang"), tone: v("gc-tone"),
      gender: v("gc-gen"), birthday: v("gc-bd"), work_since: v("gc-ws"), note: v("gc-note"), enabled: $("#gc-on", m).checked};
    await api(x.id ? `/api/greet/contacts/${x.id}` : "/api/greet/contacts", {method: x.id ? "PUT" : "POST", body});
    closeModal(); pageGreet();
  }, t("common.saved"));
  $("#gc-del", m)?.addEventListener("click", async () => {
    if (!(await confirmBox(t("gr.del_confirm", {name: esc(x.name)}), t("common.delete"), true))) return;
    await act(null, async () => { await api(`/api/greet/contacts/${x.id}`, {method: "DELETE"}); pageGreet(); });
  });
}
function grImportModal() {
  const m = modal(t("gr.import"), `<p class="small faint" style="margin-top:0">${t("gr.import_hint")}</p>
    <textarea class="input mono" id="gi-txt" rows="10" placeholder="Akmal Karimov; @akmal_k; uz; 14.05; hamkasb"></textarea>`,
    `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="gi-go">${t("gr.import")}</button>`);
  $("#gi-go", m).onclick = (e) => act(e.currentTarget, async () => {
    const r = await api("/api/greet/import", {body: {text: $("#gi-txt", m).value}});
    closeModal();
    toast(t("gr.imported", {n: r.added}) + (r.errors.length ? " · " + t("gr.import_errors", {n: r.errors.length, lines: r.errors.map((x) => x.line).join(", ")}) : ""), r.errors.length ? "bad" : "ok");
    pageGreet();
  });
}
function grHolidays(box, d) {
  const aud = (a) => a === "all" ? "" : `<span class="badge">${t("gr.aud_" + a)}</span>`;
  box.innerHTML = `<div class="col gap-lg"><div class="card"><div class="card-b"><table class="t"><tbody>
    ${d.holidays.map((h) => `<tr><td><b>${esc(h.title)}</b> ${aud(h.audience)}${h.approx ? ` <span class="badge warn" title="${esc(t("gr.approx_hint"))}">${t("gr.approx")}</span>` : ""}</td>
      <td>${h.kind === "lunar" ? `<input class="input" type="date" style="max-width:170px" data-lunar="${esc(h.key)}:${h.year}" value="${esc(h.date)}">` : esc(grDay(h.date))}</td>
      <td>${h.kind === "custom" ? `<button class="btn sm ghost" data-delc="${esc(h.key)}">${icon("x")}</button>` : ""}</td>
      <td><span class="switch"><input type="checkbox" data-hol="${esc(h.key)}" ${h.enabled ? "checked" : ""}><span></span></span></td></tr>`).join("")}
    </tbody></table><div class="small faint" style="margin-top:8px">${t("gr.personal_hint")}</div></div></div>
    <div class="card"><div class="card-h"><h2>${t("gr.custom_add")}</h2></div><div class="card-b row">
      <input class="input grow" id="gh-name" placeholder="${esc(t("gr.ph_custom"))}"><input class="input" id="gh-date" style="max-width:120px" placeholder="DD.MM">
      <select class="input" id="gh-aud" style="max-width:160px">${["all", "f", "m"].map((a) => opt(a, t("gr.aud_" + a), a === "all")).join("")}</select>
      <button class="btn sm primary" id="gh-add">${icon("plus")}${t("gr.add_short")}</button></div></div></div>`;
  $$("[data-hol]", box).forEach((el) => el.onchange = () => act(null, () => api("/api/greet/settings", {body: {holidays: {[el.dataset.hol]: el.checked}}}), t("common.saved")));
  $$("[data-lunar]", box).forEach((el) => el.onchange = () => act(null, async () => { await api("/api/greet/settings", {body: {dates: {[el.dataset.lunar]: el.value}}}); pageGreet(); }, t("common.saved")));
  $$("[data-delc]", box).forEach((el) => el.onclick = () => act(el, async () => { await api(`/api/greet/custom/${el.dataset.delc}`, {method: "DELETE"}); pageGreet(); }));
  $("#gh-add").onclick = (e) => act(e.currentTarget, async () => {
    await api("/api/greet/custom", {body: {name: $("#gh-name").value, date: $("#gh-date").value, audience: $("#gh-aud").value}}); pageGreet();
  }, t("common.saved"));
}
function grSettings(box, d) {
  const st = d.settings;
  box.innerHTML = `<div class="card"><div class="card-b col">
    <label class="f">${t("gr.mode")}<div class="seg" id="gs-mode">${["approve", "auto"].map((m) => `<button data-m="${m}" class="${st.mode === m ? "on" : ""}">${t("gr.mode_" + m)}</button>`).join("")}</div></label>
    <div class="small faint">${t("gr.mode_note")}</div>
    <div class="grid2">
      <label class="f">${t("gr.hour")}<input class="input" type="time" id="gs-hour" value="${esc(st.hour)}"></label>
      <label class="f">${t("gr.prepare_days")}<input class="input" type="number" min="0" max="7" id="gs-days" value="${st.prepare_days}"></label>
      <label class="f">${t("gr.from_name")}<input class="input" id="gs-from" value="${esc(st.from_name)}" placeholder="${esc(t("gr.ph_from"))}"></label>
      <label class="f">${t("gr.daily_limit")}<input class="input" type="number" min="1" max="200" id="gs-limit" value="${st.daily_limit}"></label></div>
    <label class="row"><span class="switch"><input type="checkbox" id="gs-ai" ${st.use_ai ? "checked" : ""}><span></span></span>${t("gr.use_ai")}</label>
    <div class="small faint">${t("gr.use_ai_hint")}</div>
    <div class="row"><button class="btn primary" id="gs-save">${t("common.save")}</button></div></div></div>`;
  let mode = st.mode;
  $$("#gs-mode button", box).forEach((b) => b.onclick = () => { mode = b.dataset.m; $$("#gs-mode button", box).forEach((x) => x.classList.toggle("on", x === b)); });
  $("#gs-save").onclick = (e) => act(e.currentTarget, async () => {
    await api("/api/greet/settings", {body: {mode, hour: $("#gs-hour").value, prepare_days: +$("#gs-days").value || 0, from_name: $("#gs-from").value,
      daily_limit: +$("#gs-limit").value || 50, use_ai: $("#gs-ai").checked}});
  }, t("common.saved"));
}

/* 3.9.0: Telegram bot orqali tabrik buyurtmalari → telefon qo'ng'irog'i */
function grOrders(box, d) {
  const o = d.orders, st = o.settings;
  const notes = [];
  if (!o.enabled || !o.bound) notes.push(`<div class="notice warn row between"><span>${t("gr.o_bind_hint")}</span>${S.locked ? "" : `<button class="btn sm primary" id="go-bind">${t("gr.o_bind")}</button>`}</div>`);
  if (!o.bot) notes.push(`<div class="notice warn">${t("gr.o_no_bot")}</div>`);
  if (!o.phone) notes.push(`<div class="notice warn">${t("gr.o_no_phone")}</div>`);
  const btn = (a, id, label, cls = "") => `<button class="btn sm ${cls}" data-go="${a}" data-id="${id}">${label}</button>`;
  const row = (x) => `<div style="border-top:1px solid var(--line-2);padding-top:10px">
    <div class="row between"><div><b>№${x.id} · ${esc(x.recipient)}</b> <span class="small faint">${esc(x.phone)} · ${esc(x.occasion_title)} · ${esc(x.when)}</span></div>${grStatus("o_" + x.status)}</div>
    <div class="small faint">${t("gr.o_from")}: ${esc(x.sender)} · ${t("gr.o_customer")}: ${esc(x.customer || "—")}</div>
    <div style="white-space:pre-wrap;margin:8px 0">${esc(x.text)}</div>
    ${x.error ? `<div class="small" style="color:var(--bad)">${esc(x.error)}</div>` : ""}
    <div class="row">${x.status === "new" ? btn("approve", x.id, t("gr.approve"), "primary") : ""}
      ${x.status === "failed" ? btn("approve", x.id, t("gr.o_reapprove")) : ""}
      ${x.status === "approved" ? btn("call", x.id, t("gr.o_call_now")) : ""}
      ${["new", "approved", "failed"].includes(x.status) ? btn("edit", x.id, t("gr.edit"), "ghost") + btn("reject", x.id, t("gr.o_reject"), "ghost") : ""}</div></div>`;
  const active = o.items.filter((x) => ["new", "approved", "calling", "failed"].includes(x.status));
  const done = o.items.filter((x) => !active.includes(x));
  box.innerHTML = `<div class="col gap-lg">${notes.join("")}
    <div class="small faint">${t("gr.o_lead")}</div>
    <div class="card"><div class="card-h"><h2>${t("gr.o_active")}</h2></div><div class="card-b col">${active.length ? active.map(row).join("") : `<div class="small faint">${t("gr.o_none")}</div>`}</div></div>
    ${done.length ? `<div class="card"><div class="card-h"><h2>${t("gr.o_history")}</h2></div><div class="card-b col">${done.slice(0, 30).map(row).join("")}</div></div>` : ""}
    <div class="card"><div class="card-h"><h2>${t("gr.tab_settings")}</h2></div><div class="card-b col">
      <label class="f">${t("gr.mode")}<div class="seg" id="go-mode">${["approve", "auto"].map((m) => `<button data-m="${m}" class="${st.mode === m ? "on" : ""}">${t("gr.o_mode_" + m)}</button>`).join("")}</div></label>
      <div class="grid2">
        <label class="f">${t("gr.o_start")}<input class="input" type="time" id="go-start" value="${esc(st.call_start)}"></label>
        <label class="f">${t("gr.o_end")}<input class="input" type="time" id="go-end" value="${esc(st.call_end)}"></label>
        <label class="f">${t("gr.o_daily")}<input class="input" type="number" min="1" max="200" id="go-daily" value="${st.daily_limit}"></label>
        <label class="f">${t("gr.o_per")}<input class="input" type="number" min="1" max="20" id="go-per" value="${st.per_customer}"></label></div>
      <label class="row"><span class="switch"><input type="checkbox" id="go-ai" ${st.use_ai ? "checked" : ""}><span></span></span>${t("gr.o_use_ai")}</label>
      <div class="row"><button class="btn primary" id="go-save">${t("common.save")}</button></div></div></div></div>`;
  let mode = st.mode;
  $$("#go-mode button", box).forEach((b) => b.onclick = () => { mode = b.dataset.m; $$("#go-mode button", box).forEach((x) => x.classList.toggle("on", x === b)); });
  $("#go-save").onclick = (e) => act(e.currentTarget, async () => {
    await api("/api/greet/orders/settings", {body: {mode, call_start: $("#go-start").value, call_end: $("#go-end").value,
      daily_limit: +$("#go-daily").value || 20, per_customer: +$("#go-per").value || 3, use_ai: $("#go-ai").checked}});
  }, t("common.saved"));
  $("#go-bind")?.addEventListener("click", (e) => act(e.currentTarget, async () => {
    if (!o.enabled) await api(`/api/roles/${o.slug}/enabled`, {body: {enabled: true}});
    await api("/api/roles-routing", {body: {channels: {...o.channels, tgbot: o.slug}}});
    pageGreet();
  }, t("gr.o_bound")));
  $$("[data-go]", box).forEach((b) => b.onclick = () => grOrderAct(b));
}
async function grOrderAct(b) {
  const id = +b.dataset.id, a = b.dataset.go, x = S.gr.orders.items.find((y) => y.id === id);
  if (a === "edit") {
    const due = x.due_at ? new Date(x.due_at) : null;
    const local = due ? new Date(due.getTime() - due.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "";
    const m = modal(t("gr.edit_title", {name: esc(x.recipient)}), `<div class="col"><label class="f">${t("gr.o_when")}<input class="input" type="datetime-local" id="go-due" value="${esc(local)}"></label>
      <textarea class="input" id="go-txt" rows="8">${esc(x.text)}</textarea></div>`,
      `<button class="btn" data-close>${t("common.cancel")}</button><button class="btn primary" id="go-esave">${t("common.save")}</button>`);
    $("#go-esave", m).onclick = (e) => act(e.currentTarget, async () => {
      await api(`/api/greet/orders/${id}`, {method: "PUT", body: {text: $("#go-txt", m).value, due: $("#go-due", m).value}}); closeModal(); pageGreet();
    }, t("common.saved"));
    return;
  }
  if (a === "approve" && !(await confirmBox(t("gr.o_approve_confirm", {name: esc(x.recipient), phone: esc(x.phone), when: esc(x.when)}), t("gr.approve")))) return;
  if (a === "call" && !(await confirmBox(t("gr.o_call_confirm", {name: esc(x.recipient), phone: esc(x.phone)}), t("gr.o_call_now")))) return;
  if (a === "reject" && !(await confirmBox(t("gr.o_reject_confirm", {id}), t("gr.o_reject")))) return;
  await act(b, async () => { await api(`/api/greet/orders/${id}/${a}`, {body: {}}); pageGreet(); }, null);
}
