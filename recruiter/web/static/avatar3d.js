// 3.5.0 — agentning 3D ko'rinishi (three.js, oflayn). Odamga o'xshagan avatar yo'q:
// 8 xil AI-agent personaji × 7 uslub × ranglar, yuz, bezaklar va harakat sozlanadi.
// Gapirganda og'iz ovoz balandligiga qarab ochiladi, kayfiyat ko'z va rangda ko'rinadi.
// O'z modelingiz (.glb) ham yuklanadi: morf (og'iz/pirpirash) va animatsiyalari ishlatiladi.
import * as THREE from "./vendor/three-bundle.min.js";

export {THREE};

export const CATALOG = {
  models: ["yadro", "robot", "kapsula", "kristall", "jele", "mushuk", "gologramma", "sayyora"],
  styles: ["yaltiroq", "mat", "metall", "shisha", "multfilm", "neon", "loy"],
  eyes: ["doira", "oval", "yoy", "piksel", "visor", "bitta"],
  mouths: ["ekv", "chiziq", "tabassum", "yoq"],
  extras: ["antenna", "quloqchin", "halo", "shlyapa", "kozoynak", "toj"],
  backgrounds: ["shaffof", "gradient", "tor", "yulduzlar"],
  sliders: {size: 60, round: 60, shine: 65, motion: 55, speed: 50, eye: 55},
  maxExtras: 3,
};

// [tana, urg'u, nur]
export const PALETTES = [
  ["#5b8cff", "#ff7ab6", "#7df9ff"], ["#ff8a3d", "#2bd9c4", "#fff27a"], ["#8b5cf6", "#22d3ee", "#f0abfc"],
  ["#10b981", "#facc15", "#bbf7d0"], ["#ef4444", "#1f2937", "#ffd166"], ["#f1f5f9", "#0ea5e9", "#38bdf8"],
  ["#1f2937", "#f43f5e", "#ff4d8d"], ["#f472b6", "#a78bfa", "#fde68a"], ["#0f766e", "#f97316", "#5eead4"],
  ["#eab308", "#7c3aed", "#fef08a"], ["#64748b", "#38bdf8", "#a5f3fc"], ["#c084fc", "#34d399", "#e9d5ff"],
];

export const PRESETS = [
  {id: "nova", model: "yadro", style: "shisha", p: 2, eyes: "doira", mouth: "ekv", extras: ["halo"], bg: "yulduzlar"},
  {id: "bolt", model: "robot", style: "yaltiroq", p: 1, eyes: "piksel", mouth: "ekv", extras: ["antenna"], bg: "tor"},
  {id: "pixel", model: "robot", style: "multfilm", p: 0, eyes: "visor", mouth: "chiziq", extras: ["quloqchin"], bg: "gradient"},
  {id: "orbit", model: "kapsula", style: "metall", p: 10, eyes: "oval", mouth: "tabassum", extras: [], bg: "gradient"},
  {id: "prizma", model: "kristall", style: "shisha", p: 11, eyes: "yoy", mouth: "yoq", extras: ["toj"], bg: "yulduzlar"},
  {id: "mochi", model: "jele", style: "loy", p: 7, eyes: "doira", mouth: "tabassum", extras: [], bg: "gradient"},
  {id: "neko", model: "mushuk", style: "multfilm", p: 1, eyes: "yoy", mouth: "tabassum", extras: ["kozoynak"], bg: "gradient"},
  {id: "spektr", model: "gologramma", style: "neon", p: 0, eyes: "visor", mouth: "ekv", extras: [], bg: "tor"},
  {id: "luna", model: "sayyora", style: "yaltiroq", p: 2, eyes: "oval", mouth: "tabassum", extras: [], bg: "yulduzlar"},
  {id: "titan", model: "robot", style: "metall", p: 4, eyes: "bitta", mouth: "chiziq", extras: ["shlyapa"], bg: "gradient"},
  {id: "neon", model: "yadro", style: "neon", p: 6, eyes: "piksel", mouth: "ekv", extras: ["antenna"], bg: "tor"},
  {id: "mint", model: "kapsula", style: "mat", p: 3, eyes: "doira", mouth: "tabassum", extras: ["quloqchin"], bg: "gradient"},
];

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const HEX = /^#[0-9a-f]{6}$/i;

function hslHex(h, s, l) {
  return "#" + new THREE.Color().setHSL(((h % 360) + 360) % 360 / 360, s / 100, l / 100, THREE.SRGBColorSpace).getHexString(THREE.SRGBColorSpace);
}

export function defaultLook(hue = 220) {
  return {model: "yadro", style: "yaltiroq", eyes: "doira", mouth: "ekv", extras: [], bg: "gradient",
    body: hslHex(hue, 72, 60), accent: hslHex(hue + 150, 78, 66), glow: hslHex(hue + 190, 95, 78),
    ...CATALOG.sliders, custom_v: 0};
}

export function presetLook(preset, base) {
  const [body, accent, glow] = PALETTES[preset.p % PALETTES.length];
  return {...base, model: preset.model, style: preset.style, eyes: preset.eyes, mouth: preset.mouth,
    extras: [...preset.extras], bg: preset.bg, body, accent, glow};
}

export function randomLook(base, rnd = Math.random) {
  const pick = (a) => a[Math.floor(rnd() * a.length) % a.length];
  const [body, accent, glow] = pick(PALETTES);
  const extras = CATALOG.extras.filter(() => rnd() < 0.22).slice(0, 2);
  return {...base, model: pick(CATALOG.models), style: pick(CATALOG.styles), eyes: pick(CATALOG.eyes),
    mouth: pick(CATALOG.mouths), extras, body, accent, glow, round: Math.round(rnd() * 100), eye: 35 + Math.round(rnd() * 50)};
}

export function normLook(look, hue) {
  const d = defaultLook(hue);
  if (!look || typeof look !== "object" || !Object.keys(look).length) return d;
  const pick = (v, list, dflt) => (list.includes(v) ? v : dflt);
  const out = {...d};
  out.model = look.model === "custom" ? "custom" : pick(look.model, CATALOG.models, d.model);
  out.style = pick(look.style, CATALOG.styles, d.style);
  out.eyes = pick(look.eyes, CATALOG.eyes, d.eyes);
  out.mouth = pick(look.mouth, CATALOG.mouths, d.mouth);
  out.bg = pick(look.bg, CATALOG.backgrounds, d.bg);
  out.extras = [...new Set((look.extras || []).filter((x) => CATALOG.extras.includes(x)))].slice(0, CATALOG.maxExtras);
  for (const k of ["body", "accent", "glow"]) out[k] = HEX.test(look[k] || "") ? look[k].toLowerCase() : d[k];
  for (const [k, v] of Object.entries(CATALOG.sliders)) { const n = Number(look[k]); out[k] = Number.isFinite(n) ? clamp(Math.round(n), 0, 100) : v; }
  out.custom_v = Number(look.custom_v) || 0;
  return out;
}

// kayfiyat → yuz ifodasi (-1..1)
export function moodTone(moods) {
  const m = (k) => (+(moods?.[k] || 0)) / 100;
  return {
    smile: clamp(0.25 + m("quvnoq") * 0.7 + m("hazilkash") * 0.5 + m("mehribon") * 0.4 + m("samimiy") * 0.3
      - m("xafa") * 0.8 - m("gamgin") * 0.9 - m("jahldor") * 0.6 - m("jiddiy") * 0.3 - m("rasmiy") * 0.2, -1, 1),
    anger: clamp(m("jahldor") * 1.1 + m("jiddiy") * 0.25, 0, 1),
    sad: clamp(m("xafa") * 0.9 + m("gamgin"), 0, 1),
    excite: clamp(m("hayajonli") * 0.9 + m("quvnoq") * 0.3 + m("juratli") * 0.2, 0, 1),
    calm: clamp(m("xotirjam") + m("rasmiy") * 0.4, 0, 1),
  };
}

// ------------------------------------------------------------------ materiallar
let toonRamp = null;
function ramp() {
  if (!toonRamp) {
    toonRamp = new THREE.DataTexture(new Uint8Array([60, 140, 210, 255]), 4, 1, THREE.RedFormat);
    toonRamp.minFilter = toonRamp.magFilter = THREE.NearestFilter;
    toonRamp.generateMipmaps = false;
    toonRamp.needsUpdate = true;
  }
  return toonRamp;
}

function surface(style, color, {flat = false} = {}) {
  const c = new THREE.Color(color);
  let m;
  switch (style) {
    case "mat": m = new THREE.MeshStandardMaterial({color: c, roughness: 0.9, metalness: 0}); break;
    case "metall": m = new THREE.MeshStandardMaterial({color: c, roughness: 0.24, metalness: 1, envMapIntensity: 1.25}); break;
    case "shisha": m = new THREE.MeshPhysicalMaterial({color: c, roughness: 0.05, metalness: 0, transmission: 0.9, thickness: 0.9,
      ior: 1.45, attenuationColor: c, attenuationDistance: 2.2, clearcoat: 1, clearcoatRoughness: 0.05}); break;
    case "multfilm": m = new THREE.MeshToonMaterial({color: c, gradientMap: ramp()}); break;
    case "neon": m = new THREE.MeshStandardMaterial({color: c.clone().multiplyScalar(0.16), emissive: c, emissiveIntensity: 0.42,
      roughness: 0.35, metalness: 0.3}); break;
    case "loy": m = new THREE.MeshPhysicalMaterial({color: c, roughness: 0.86, metalness: 0, sheen: 1, sheenRoughness: 0.55,
      sheenColor: c.clone().lerp(new THREE.Color("#ffffff"), 0.55)}); break;
    default: m = new THREE.MeshPhysicalMaterial({color: c, roughness: 0.26, metalness: 0.05, clearcoat: 1, clearcoatRoughness: 0.08});
  }
  if (flat) m.flatShading = true;
  return m;
}

function materials(look) {
  const glow = new THREE.MeshBasicMaterial({color: look.glow, toneMapped: false});
  const dark = new THREE.MeshPhysicalMaterial({color: new THREE.Color(look.body).multiplyScalar(0.12).lerp(new THREE.Color("#05070d"), 0.6),
    roughness: 0.12, metalness: 0.2, clearcoat: 1, clearcoatRoughness: 0.04});
  return {
    look, glow, dark,
    body: surface(look.style, look.body, {flat: look.model === "kristall"}),
    accent: surface(look.style === "shisha" ? "yaltiroq" : look.style, look.accent),
    soft: new THREE.MeshBasicMaterial({color: look.glow, transparent: true, opacity: 0.12, blending: THREE.AdditiveBlending,
      depthWrite: false, toneMapped: false}),
    gold: new THREE.MeshStandardMaterial({color: "#ffc94d", metalness: 1, roughness: 0.25}),
  };
}

function mesh(geo, mat, look, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geo, mat);
  m.position.set(x, y, z);
  if (look?.style === "neon" && mat !== undefined && !mat.isMeshBasicMaterial) {
    const edges = new THREE.EdgesGeometry(geo, 28);
    if (edges.attributes.position.count > 0) m.add(new THREE.LineSegments(edges, new THREE.LineBasicMaterial({color: look.glow, toneMapped: false})));
  }
  return m;
}

// ------------------------------------------------------------------ modellar
// Har biri: root (butun personaj), head (bosh — imo-ishora shu bilan), face joyi, top/side (bezaklar uchun), update.
const MODELS = {
  yadro(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    head.add(mesh(new THREE.SphereGeometry(1, 64, 48), M.body, look));
    const aura = new THREE.Mesh(new THREE.SphereGeometry(1.12, 48, 32), M.soft.clone());
    aura.material.side = THREE.BackSide;
    head.add(aura);
    const rings = [];
    for (const [rx, ry, r] of [[Math.PI / 2.35, 0.15, 1.45], [Math.PI / 1.85, -0.6, 1.62]]) {
      const ring = new THREE.Group();
      ring.rotation.set(rx, ry, 0);
      ring.add(mesh(new THREE.TorusGeometry(r, 0.03, 12, 140), M.accent, look));
      const sat = new THREE.Mesh(new THREE.SphereGeometry(0.075, 20, 14), M.glow);
      sat.position.x = r;
      ring.add(sat);
      root.add(ring);
      rings.push(ring);
    }
    return {root, head, face: {y: 0.06, z: 0.96, s: 1.25}, top: 1.0, side: 1.0,
      update(t, dt, k) { rings[0].rotation.z += dt * 0.7 * k.spin; rings[1].rotation.z -= dt * 0.45 * k.spin; aura.scale.setScalar(1 + k.pulse * 0.06); }};
  },

  robot(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    const r = 0.08 + (look.round / 100) * 0.42;
    head.add(mesh(new THREE.RoundedBoxGeometry(1.9, 1.55, 1.45, 6, r), M.body, look));
    head.add(mesh(new THREE.RoundedBoxGeometry(1.5, 1.05, 0.14, 5, Math.min(0.26, r)), M.dark, null, 0, 0, 0.68));
    for (const s of [-1, 1]) {
      const ear = mesh(new THREE.CylinderGeometry(0.24, 0.24, 0.2, 36), M.accent, look, s * 1.0, 0.05, 0);
      ear.rotation.z = Math.PI / 2;
      head.add(ear);
      const led = new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.22, 24), M.glow);
      led.rotation.z = Math.PI / 2;
      led.position.set(s * 1.03, 0.05, 0);
      head.add(led);
    }
    root.add(mesh(new THREE.CylinderGeometry(0.22, 0.3, 0.32, 28), M.accent, look, 0, -0.92, 0));
    const torso = mesh(new THREE.RoundedBoxGeometry(1.8, 0.85, 1.15, 5, 0.32), M.body, look, 0, -1.48, 0);
    root.add(torso);
    const chest = new THREE.Mesh(new THREE.SphereGeometry(0.09, 20, 14), M.glow);
    chest.position.set(0, -1.32, 0.58);
    root.add(chest);
    return {root, head, face: {y: 0, z: 0.76, s: 1.12}, top: 0.78, side: 0.98,
      update(t, dt, k) { chest.scale.setScalar(1 + k.pulse * 0.6 + Math.sin(t * 3) * 0.08); }};
  },

  kapsula(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    head.add(mesh(new THREE.CapsuleGeometry(0.8, 0.95, 20, 56), M.body, look, 0, -0.15, 0));
    head.add(mesh(new THREE.SphereGeometry(0.815, 56, 36, Math.PI / 2 - 0.95, 1.9, Math.PI / 2 - 0.62, 1.2), M.dark, null, 0, 0.33, 0));
    const hands = [-1, 1].map((s) => { const h = mesh(new THREE.SphereGeometry(0.2, 28, 20), M.accent, look, s * 1.12, -0.45, 0.1); root.add(h); return h; });
    const jet = new THREE.Mesh(new THREE.TorusGeometry(0.42, 0.035, 10, 64), M.glow);
    jet.rotation.x = Math.PI / 2;
    jet.position.y = -1.36;
    root.add(jet);
    const beam = new THREE.Mesh(new THREE.ConeGeometry(0.4, 0.55, 40, 1, true), M.soft.clone());
    beam.material.opacity = 0.22;
    beam.rotation.x = Math.PI;
    beam.position.y = -1.62;
    root.add(beam);
    return {root, head, face: {y: 0.33, z: 0.83, s: 0.98}, top: 1.12, side: 0.82,
      update(t, dt, k) {
        hands.forEach((h, i) => { h.position.y = -0.45 + Math.sin(t * 1.6 + i * 1.9) * 0.07 * k.motion + k.talk * 0.12 * Math.sin(t * 9 + i); });
        beam.material.opacity = 0.16 + Math.sin(t * 9) * 0.05 + k.pulse * 0.2;
      }};
  },

  kristall(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    const gem = mesh(new THREE.OctahedronGeometry(1.05, 0), M.body, look);
    gem.scale.set(1, 1.35, 1);
    gem.rotation.y = Math.PI / 4;
    head.add(gem);
    const core = new THREE.Mesh(new THREE.IcosahedronGeometry(0.4, 1), M.glow);
    head.add(core);
    const shards = [];
    for (let i = 0; i < 4; i++) {
      const s = mesh(new THREE.TetrahedronGeometry(0.15, 0), M.accent, look);
      s.userData.a = (i / 4) * Math.PI * 2;
      root.add(s);
      shards.push(s);
    }
    let a0 = 0;
    return {root, head, face: {y: 0.1, z: 0.8, s: 1.0}, top: 1.42, side: 0.78,
      update(t, dt, k) {
        a0 += dt * 0.8 * k.spin;
        shards.forEach((s) => { const a = s.userData.a + a0; s.position.set(Math.cos(a) * 1.45, Math.sin(a * 2) * 0.25 - 0.1, Math.sin(a) * 1.45); s.rotation.x += dt * 2; s.rotation.y += dt * 1.5; });
        core.scale.setScalar(1 + k.pulse * 0.35 + Math.sin(t * 2.4) * 0.05);
        core.rotation.y += dt * 0.6;
      }};
  },

  jele(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    const geo = new THREE.SphereGeometry(1, 72, 54);
    const base = geo.attributes.position.array.slice();
    head.add(mesh(geo, M.body, null));
    const pos = geo.attributes.position;
    return {root, head, face: {y: 0.1, z: 1.0, s: 1.25}, top: 1.0, side: 1.0,
      update(t, dt, k) {
        const w = 0.25 + k.motion * 0.75, v = k.talk;
        for (let i = 0; i < pos.count; i++) {
          const x = base[i * 3], y = base[i * 3 + 1], z = base[i * 3 + 2];
          const d = 1 + w * (0.045 * Math.sin(3 * x + t * 2.1) + 0.035 * Math.sin(4 * y + t * 2.7) + 0.03 * Math.sin(5 * z + t * 1.7))
            + v * 0.05 * Math.sin(9 * y + t * 16);
          pos.setXYZ(i, x * d, y * d * (y < -0.7 ? 0.96 : 1), z * d);
        }
        pos.needsUpdate = true;
        geo.computeVertexNormals();
        const sq = Math.sin(t * 2.2) * 0.04 * w;
        head.scale.set(1 - sq * 0.5, 1 + sq, 1 - sq * 0.5);
      }};
  },

  mushuk(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    const skull = mesh(new THREE.SphereGeometry(1, 64, 48), M.body, look);
    skull.scale.set(1.08, 0.92, 0.95);
    head.add(skull);
    const ears = [];
    for (const s of [-1, 1]) {
      const ear = new THREE.Group();
      ear.position.set(s * 0.6, 0.72, 0);
      ear.rotation.z = -s * 0.38;
      ear.add(mesh(new THREE.ConeGeometry(0.34, 0.62, 36), M.body, look, 0, 0.22, 0));
      ear.add(mesh(new THREE.ConeGeometry(0.2, 0.4, 32), M.accent, look, 0, 0.17, 0.11));
      head.add(ear);
      ears.push(ear);
      for (let i = 0; i < 3; i++) {
        const wh = new THREE.Mesh(new THREE.CylinderGeometry(0.009, 0.009, 0.55, 6), M.glow);
        wh.rotation.z = Math.PI / 2 + s * (i - 1) * 0.18;
        wh.position.set(s * 0.78, -0.16 + (1 - i) * 0.07, 0.62);
        head.add(wh);
      }
    }
    const nose = mesh(new THREE.SphereGeometry(0.075, 20, 14), M.accent, look, 0, -0.08, 0.9);
    nose.scale.set(1.3, 0.85, 0.7);
    head.add(nose);
    root.add(mesh(new THREE.CapsuleGeometry(0.6, 0.35, 12, 36), M.body, look, 0, -1.45, -0.05));
    return {root, head, face: {y: 0.12, z: 0.88, s: 1.08}, top: 0.92, side: 1.05,
      update(t, dt, k) { ears.forEach((e, i) => { e.rotation.x = Math.sin(t * 1.3 + i) * 0.05 * k.motion + (k.listen ? -0.2 : 0); }); }};
  },

  gologramma(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    const wireMat = new THREE.MeshBasicMaterial({color: look.glow, wireframe: true, transparent: true, opacity: 0.35,
      blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false});
    const wire = new THREE.Mesh(new THREE.IcosahedronGeometry(1, 3), wireMat);
    head.add(wire);
    const shell = new THREE.Mesh(new THREE.SphereGeometry(0.97, 48, 32), new THREE.MeshBasicMaterial({color: look.body,
      transparent: true, opacity: 0.16, blending: THREE.AdditiveBlending, depthWrite: false}));
    head.add(shell);
    const scan = new THREE.Mesh(new THREE.TorusGeometry(1, 0.012, 8, 96), M.glow);
    scan.rotation.x = Math.PI / 2;
    head.add(scan);
    root.add(mesh(new THREE.CylinderGeometry(0.62, 0.8, 0.2, 48), M.accent, look, 0, -1.62, 0));
    const lip = new THREE.Mesh(new THREE.TorusGeometry(0.56, 0.025, 8, 64), M.glow);
    lip.rotation.x = Math.PI / 2;
    lip.position.y = -1.51;
    root.add(lip);
    const beam = new THREE.Mesh(new THREE.ConeGeometry(1.0, 1.15, 48, 1, true), M.soft.clone());
    beam.material.opacity = 0.07;
    beam.rotation.x = Math.PI;
    beam.position.y = -0.95;
    root.add(beam);
    return {root, head, face: {y: 0.06, z: 0.98, s: 1.2}, top: 1.0, side: 1.0,
      update(t, dt, k) {
        const y = Math.sin(t * 1.1) * 0.92;
        scan.position.y = y;
        scan.scale.setScalar(Math.sqrt(Math.max(0.02, 1 - y * y)));
        wireMat.opacity = 0.28 + Math.sin(t * 13) * 0.04 + k.pulse * 0.3;
        wire.rotation.y += dt * 0.25 * k.spin;
      }};
  },

  sayyora(look, M) {
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    head.add(mesh(new THREE.SphereGeometry(0.95, 64, 48), M.body, look));
    for (const y of [0.32, -0.36]) {
      const band = mesh(new THREE.TorusGeometry(Math.sqrt(0.95 * 0.95 - y * y) + 0.004, 0.022, 8, 96), M.accent, look);
      band.rotation.x = Math.PI / 2;
      band.position.y = y;
      head.add(band);
    }
    const ringMat = M.accent.clone();
    ringMat.side = THREE.DoubleSide;
    ringMat.transparent = true;
    ringMat.opacity = 0.85;
    const ring = new THREE.Mesh(new THREE.RingGeometry(1.25, 1.85, 128), ringMat);
    ring.rotation.set(Math.PI / 2 - 0.38, 0.22, 0);
    root.add(ring);
    const moon = mesh(new THREE.SphereGeometry(0.16, 24, 16), M.accent, look);
    root.add(moon);
    let a = 0;
    return {root, head, face: {y: 0.05, z: 0.93, s: 1.15}, top: 0.95, side: 0.95,
      update(t, dt, k) { a += dt * 0.6 * k.spin; moon.position.set(Math.cos(a) * 1.7, 0.55 + Math.sin(a) * 0.35, Math.sin(a) * 1.0); ring.rotation.z += dt * 0.1 * k.spin; }};
  },

  custom() {    // fayl yuklangach shu boshga qo'shiladi
    const root = new THREE.Group(), head = new THREE.Group();
    root.add(head);
    return {root, head, face: null, top: 1.1, side: 1.0, update() {}};
  },
};

// ------------------------------------------------------------------ yuz
function buildFace(look, M) {
  const g = new THREE.Group(), es = 0.7 + (look.eye / 100) * 0.7;
  const sph = new THREE.SphereGeometry(1, 28, 20);
  const eyes = [];
  const eye = (x, kind) => {
    const e = new THREE.Group();
    e.position.set(x, 0.1, 0);
    let m;
    if (kind === "oval") { m = new THREE.Mesh(sph, M.glow); m.scale.set(0.085, 0.15, 0.045); }
    else if (kind === "yoy") { m = new THREE.Mesh(new THREE.TorusGeometry(0.1, 0.028, 10, 28, Math.PI), M.glow); m.position.y = -0.04; }
    else if (kind === "piksel") { m = new THREE.Mesh(new THREE.BoxGeometry(0.15, 0.15, 0.05), M.glow); }
    else if (kind === "visor") { m = new THREE.Mesh(new THREE.CapsuleGeometry(0.075, 0.5, 8, 20), M.glow); m.rotation.z = Math.PI / 2; m.scale.z = 0.45; }
    else if (kind === "bitta") {
      m = new THREE.Group();
      const iris = new THREE.Mesh(sph, M.glow); iris.scale.set(0.17, 0.17, 0.06); m.add(iris);
      const rim = new THREE.Mesh(new THREE.TorusGeometry(0.23, 0.035, 12, 48), M.accent); m.add(rim);
    } else { m = new THREE.Mesh(sph, M.glow); m.scale.set(0.11, 0.11, 0.045); }
    if (kind === "doira" || kind === "oval") {
      const hl = new THREE.Mesh(sph, new THREE.MeshBasicMaterial({color: "#ffffff", toneMapped: false}));
      hl.scale.set(0.028, 0.028, 0.02);
      hl.position.set(0.035, 0.04, 0.04);
      m.add?.(hl);
      if (m.isMesh) { hl.scale.divide(m.scale); hl.position.divide(m.scale); }
    }
    e.add(m);
    e.scale.setScalar(es);
    e.userData.s = es;
    g.add(e);
    eyes.push(e);
  };
  if (look.eyes === "visor" || look.eyes === "bitta") eye(0, look.eyes);
  else { eye(-0.2, look.eyes); eye(0.2, look.eyes); }

  let mouth = null;
  const mg = new THREE.Group();
  mg.position.y = -0.2;
  g.add(mg);
  if (look.mouth === "ekv") {
    mouth = [];
    for (let i = 0; i < 5; i++) { const b = new THREE.Mesh(new THREE.BoxGeometry(0.045, 0.1, 0.03), M.glow); b.position.x = (i - 2) * 0.065; mg.add(b); mouth.push(b); }
  } else if (look.mouth === "chiziq") {
    mouth = new THREE.Mesh(new THREE.CapsuleGeometry(0.022, 0.2, 6, 16), M.glow); mouth.rotation.z = Math.PI / 2; mg.add(mouth);
  } else if (look.mouth === "tabassum") {
    mouth = new THREE.Mesh(new THREE.TorusGeometry(0.12, 0.024, 10, 32, Math.PI), M.glow); mg.add(mouth);
  }
  return {group: g, eyes, mouth, mouthKind: look.mouth, mg};
}

// ------------------------------------------------------------------ bezaklar
function addExtras(look, M, m, face) {
  const parts = [];
  let topY = m.top;
  const on = (x) => look.extras.includes(x);
  if (on("shlyapa")) {
    const h = new THREE.Group();
    h.position.y = topY - 0.04;
    h.rotation.z = 0.12;
    h.add(mesh(new THREE.CylinderGeometry(0.64, 0.64, 0.05, 48), M.dark, null));
    h.add(mesh(new THREE.CylinderGeometry(0.4, 0.43, 0.52, 48), M.dark, null, 0, 0.28, 0));
    h.add(mesh(new THREE.CylinderGeometry(0.435, 0.435, 0.09, 48), M.accent, look, 0, 0.08, 0));
    m.head.add(h);
    topY += 0.55;
  }
  if (on("toj")) {
    const c = new THREE.Group();
    c.position.y = topY - 0.02;
    c.add(mesh(new THREE.CylinderGeometry(0.4, 0.44, 0.16, 48, 1, true), M.gold, null));
    for (let i = 0; i < 5; i++) {
      const a = (i / 5) * Math.PI * 2;
      const sp = new THREE.Mesh(new THREE.ConeGeometry(0.075, 0.24, 16), M.gold);
      sp.position.set(Math.sin(a) * 0.41, 0.19, Math.cos(a) * 0.41);
      c.add(sp);
      const gem = new THREE.Mesh(new THREE.SphereGeometry(0.035, 12, 8), M.glow);
      gem.position.set(Math.sin(a) * 0.44, 0.02, Math.cos(a) * 0.44);
      c.add(gem);
    }
    m.head.add(c);
    topY += 0.32;
  }
  if (on("antenna")) {
    const an = new THREE.Group();
    an.position.y = topY - 0.02;
    an.add(mesh(new THREE.CylinderGeometry(0.022, 0.03, 0.46, 12), M.accent, look, 0, 0.23, 0));
    const tip = new THREE.Mesh(new THREE.SphereGeometry(0.085, 20, 14), M.glow);
    tip.position.y = 0.5;
    an.add(tip);
    m.head.add(an);
    parts.push((t, k) => { an.rotation.z = Math.sin(t * 3.2) * 0.12 * (0.4 + k.motion) + k.talk * Math.sin(t * 17) * 0.08; tip.scale.setScalar(1 + k.pulse * 0.5); });
    topY += 0.55;
  }
  if (on("halo")) {
    const ha = new THREE.Mesh(new THREE.TorusGeometry(0.46, 0.035, 12, 64), M.glow);
    ha.rotation.x = Math.PI / 2;
    const y0 = topY + 0.3;
    ha.position.y = y0;
    m.head.add(ha);
    parts.push((t) => { ha.position.y = y0 + Math.sin(t * 1.6) * 0.04; ha.rotation.z = t * 0.5; });
  }
  if (on("quloqchin")) {
    const s = m.side + 0.09;
    const band = mesh(new THREE.TorusGeometry(s, 0.055, 12, 64, Math.PI), M.accent, look);
    band.scale.y = Math.max(0.8, (m.top + 0.08) / s);
    m.head.add(band);
    for (const x of [-1, 1]) {
      const cup = mesh(new THREE.CylinderGeometry(0.25, 0.25, 0.2, 36), M.dark, null, x * s, 0, 0);
      cup.rotation.z = Math.PI / 2;
      m.head.add(cup);
      const led = new THREE.Mesh(new THREE.TorusGeometry(0.16, 0.022, 8, 36), M.glow);
      led.rotation.y = Math.PI / 2;
      led.position.set(x * (s + 0.105), 0, 0);
      m.head.add(led);
    }
  }
  if (on("kozoynak") && face) {
    const gl = new THREE.Group();
    gl.position.z = 0.07;
    const frame = M.dark;
    if (face.eyes.length === 2) {
      for (const e of face.eyes) { const r = new THREE.Mesh(new THREE.TorusGeometry(0.16, 0.022, 10, 40), frame); r.position.copy(e.position); gl.add(r); }
      const br = new THREE.Mesh(new THREE.CylinderGeometry(0.014, 0.014, 0.1, 8), frame);
      br.rotation.z = Math.PI / 2;
      br.position.y = 0.12;
      gl.add(br);
    } else {
      const r = new THREE.Mesh(new THREE.TorusGeometry(face.eyes[0] && look.eyes === "visor" ? 0.16 : 0.27, 0.025, 10, 48), frame);
      if (look.eyes === "visor") r.scale.x = 2.4;
      r.position.y = 0.1;
      gl.add(r);
    }
    face.group.add(gl);
  }
  return parts;
}

// ------------------------------------------------------------------ personaj
export class Avatar {
  constructor(look, {hue, moods} = {}) {
    this.look = normLook(look, hue);
    this.M = materials(this.look);
    this.model = (MODELS[this.look.model] || MODELS.yadro)(this.look, this.M);
    this.root = new THREE.Group();
    this.root.add(this.model.root);
    this.face = this.model.face ? buildFace(this.look, this.M) : null;
    if (this.face) {
      const f = this.model.face;
      this.face.group.position.set(0, f.y, f.z);
      this.face.group.scale.setScalar(f.s);
      this.model.head.add(this.face.group);
    }
    this.extras = addExtras(this.look, this.M, this.model, this.face);
    // ovoz halqasi (gapirganda/tinglaganda yonadi)
    this.ring = new THREE.Mesh(new THREE.RingGeometry(1.42, 1.5, 96), new THREE.MeshBasicMaterial({color: this.look.glow,
      transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false}));
    this.ring.position.z = -0.9;
    this.root.add(this.ring);
    // o'ylash nuqtalari
    this.dots = new THREE.Group();
    this.dots.position.y = this.model.top + 0.35;
    for (let i = 0; i < 3; i++) { const d = new THREE.Mesh(new THREE.SphereGeometry(0.055, 14, 10), this.M.glow); this.dots.add(d); }
    this.dots.visible = false;
    this.model.head.add(this.dots);
    this.model.root.scale.setScalar(0.74 + (this.look.size / 100) * 0.36);
    this.glowBase = new THREE.Color(this.look.glow);
    this.state = "idle"; this.level = 0; this.mouth = 0; this.t = 0;
    this.blinkAt = 1.4; this.blink = 1;
    this.drag = {yaw: 0, pitch: 0}; this.gaze = {x: 0, y: 0};
    this.setMoods(moods);
    this.custom = null;
  }
  setMoods(moods) { this.tone = moodTone(moods); }
  setState(s) { this.state = s || "idle"; }
  setLevel(v) { this.level = clamp(+v || 0, 0, 1); }

  update(dt) {
    dt = Math.min(0.1, Math.max(0, dt));
    this.t += dt;
    const L = this.look, tn = this.tone, st = this.state;
    const speed = (0.45 + (L.speed / 100) * 1.55) * (1 - tn.sad * 0.35) * (1 + tn.excite * 0.3);
    const t = this.t * speed, motion = (L.motion / 100) * (1 - tn.calm * 0.3);
    const talk = st === "speak", listen = st === "listen", think = st === "think";
    const target = talk ? Math.min(1, this.level * 3.2) : 0;
    this.mouth += (target - this.mouth) * (target > this.mouth ? 0.55 : 0.22);
    const pulse = talk ? this.mouth : listen ? Math.min(1, this.level * 2.5) : 0;
    const k = {spin: think ? 3 : 1 + pulse, pulse, talk: this.mouth, listen, motion};

    const root = this.model.root, head = this.model.head;
    root.position.y = Math.sin(t * 1.3) * 0.08 * motion * (1 + tn.excite * 0.6) - tn.sad * 0.05;
    this.root.rotation.y = Math.sin(t * 0.55) * 0.22 * motion + this.drag.yaw + this.gaze.x * 0.18;
    this.root.rotation.x = this.drag.pitch - this.gaze.y * 0.1;
    head.rotation.x = tn.sad * 0.14 + (listen ? -0.07 : 0) + (think ? -0.1 : 0) + this.mouth * 0.1 * Math.sin(this.t * 7) + Math.sin(t * 1.1) * 0.03 * motion;
    head.rotation.z = (listen ? 0.09 : 0) + (think ? -0.07 : 0) + Math.sin(t * 0.8) * 0.02 * motion;

    // ko'zlar: pirpirash, kayfiyat, nigoh
    if (this.t > this.blinkAt) { this.blink = 0.08; if (this.t > this.blinkAt + 0.13) { this.blink = 1; this.blinkAt = this.t + 2.2 + Math.random() * 3.2; } }
    if (this.face) {
      const f = this.face, happy = Math.max(0, tn.smile - 0.4) / 0.6, round = ["doira", "oval", "piksel"].includes(L.eyes);
      f.group.position.x = think ? 0.07 : this.gaze.x * 0.06;
      f.group.position.y = this.model.face.y + (think ? 0.06 : this.gaze.y * 0.04);
      f.eyes.forEach((e, i) => {
        const side = f.eyes.length === 2 ? (i === 0 ? -1 : 1) : 0;
        const big = 1 + tn.excite * 0.12 + (listen ? 0.08 : 0);
        let sy = this.blink * (round ? 1 - happy * 0.3 - tn.anger * 0.15 : 1) * (think ? 0.85 : 1);
        e.scale.set(e.userData.s * big, e.userData.s * big * sy, e.userData.s);
        e.rotation.z = side * (-tn.anger * 0.34 + tn.sad * 0.26);
        e.position.y = 0.1 + (round ? happy * 0.02 : 0) - tn.sad * 0.015;
      });
      this.mouthUpdate(this.t, tn);
    }
    // nur rangi: jahl — qizg'ish, g'am — ko'kish; gapirganda yorqinroq
    const glowK = 0.55 + (L.shine / 100) * 0.75 + pulse * 0.55;
    const c = this.glowBase.clone();
    if (tn.anger > 0.05) c.lerp(new THREE.Color("#ff5a4a"), tn.anger * 0.45);
    if (tn.sad > 0.05) c.lerp(new THREE.Color("#8aa0ff"), tn.sad * 0.35);
    this.M.glow.color.copy(c).multiplyScalar(glowK);
    this.ring.material.opacity = Math.min(0.85, pulse * 0.9) * (0.6 + 0.4 * Math.sin(this.t * 10));
    this.ring.scale.setScalar(1 + pulse * 0.08);
    this.dots.visible = think;
    if (think) this.dots.children.forEach((d, i) => { const a = this.t * 3 + i * 2.1; d.position.set(Math.cos(a) * 0.32, Math.sin(this.t * 4 + i) * 0.05, Math.sin(a) * 0.32); });
    this.model.update(t, dt * speed, k);
    this.extras.forEach((fn) => fn(t, k));
    if (this.custom) this.custom.update(dt, this);
  }

  mouthUpdate(t, tn) {
    const f = this.face, m = f.mouth, o = this.mouth;
    if (!m) return;
    if (f.mouthKind === "ekv") {
      m.forEach((b, i) => {
        const mid = 1 - Math.abs(i - 2) / 2.5;
        const idle = 0.35 + Math.max(0, tn.smile) * mid * 0.3;
        b.scale.y = idle + o * (1.4 + 1.6 * Math.abs(Math.sin(t * 19 + i * 1.7))) * (0.6 + mid * 0.6);
      });
    } else if (f.mouthKind === "chiziq") {
      m.scale.set(1 + o * 0.6, 1 + o * 3.5, 1);
      f.mg.rotation.z = tn.anger * 0.0;
    } else if (f.mouthKind === "tabassum") {
      m.rotation.z = tn.smile >= -0.1 ? Math.PI : 0;          // ∪ — kulish, ∩ — xafa
      const curve = Math.max(0.35, Math.abs(tn.smile));
      m.scale.set(1 - o * 0.15, curve + o * 1.6, 1);
    }
  }

  dispose() {
    this.root.traverse((o) => {
      o.geometry?.dispose?.();
      const mats = Array.isArray(o.material) ? o.material : o.material ? [o.material] : [];
      mats.forEach((m) => m.dispose?.());
    });
    Object.values(this.M).forEach((m) => m?.dispose?.());
    this.custom?.dispose?.();
  }
}

export function buildAvatar(look, opts) { return new Avatar(look, opts); }

// ------------------------------------------------------------------ o'z modeli (.glb)
const GLB_CACHE = new Map();
async function loadGlb(url) {
  if (!GLB_CACHE.has(url)) GLB_CACHE.set(url, new THREE.GLTFLoader().loadAsync(url).catch((e) => { GLB_CACHE.delete(url); throw e; }));
  return GLB_CACHE.get(url);
}
const MOUTH_RE = /(jaw.?open|mouth.?open|viseme_?aa|^aa$|^a$|open)/i;
const BLINK_RE = /(blink|eye.?close|eyes.?closed)/i;

export async function attachCustom(av, url) {
  const gltf = await loadGlb(url);
  const obj = gltf.scene.clone(true);
  const box = new THREE.Box3().setFromObject(obj), size = box.getSize(new THREE.Vector3()), ctr = box.getCenter(new THREE.Vector3());
  const k = 2.5 / Math.max(size.x, size.y, size.z, 1e-6);
  obj.scale.setScalar(k);
  obj.position.set(-ctr.x * k, -ctr.y * k, -ctr.z * k);
  av.model.head.add(obj);
  const morphs = [];
  obj.traverse((o) => {
    if (o.isMesh && o.morphTargetDictionary) {
      for (const [name, idx] of Object.entries(o.morphTargetDictionary)) {
        if (MOUTH_RE.test(name)) morphs.push({o, idx, kind: "mouth"});
        else if (BLINK_RE.test(name)) morphs.push({o, idx, kind: "blink"});
      }
    }
  });
  let mixer = null;
  if (gltf.animations?.length) {
    mixer = new THREE.AnimationMixer(obj);
    const clip = gltf.animations.find((c) => /idle|stand|loop/i.test(c.name)) || gltf.animations[0];
    mixer.clipAction(clip).play();
  }
  av.custom = {
    update(dt, a) {
      mixer?.update(dt);
      for (const m of morphs) m.o.morphTargetInfluences[m.idx] = m.kind === "mouth" ? Math.min(1, a.mouth * 1.2) : 1 - a.blink;
      if (!morphs.some((m) => m.kind === "mouth")) obj.scale.setScalar(k * (1 + a.mouth * 0.04));   // og'zi bo'lmasa — «nafas»
    },
    dispose() { mixer?.stopAllAction(); },
  };
  return av;
}

// ------------------------------------------------------------------ sahna (panel)
function stage(renderer) {
  const scene = new THREE.Scene();
  const pm = new THREE.PMREMGenerator(renderer);
  const room = new THREE.RoomEnvironment();
  scene.environment = pm.fromScene(room, 0.04).texture;
  room.dispose?.();
  pm.dispose();
  scene.add(new THREE.HemisphereLight("#ffffff", "#1b2433", 0.7));
  const key = new THREE.DirectionalLight("#ffffff", 1.7); key.position.set(3, 4, 5); scene.add(key);
  const rim = new THREE.DirectionalLight("#ffffff", 1.3); rim.position.set(-4, 2.5, -3); scene.add(rim);
  const fill = new THREE.PointLight("#ffffff", 0.8, 12); fill.position.set(0, -1.4, 3.2); scene.add(fill);
  const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 50);
  camera.position.set(0, 0.15, 7.4);
  camera.lookAt(0, -0.05, 0);
  return {scene, camera, rim, fill};
}

function makeRenderer(canvasOpts = {}) {
  const r = new THREE.WebGLRenderer({antialias: true, alpha: true, powerPreference: "low-power", ...canvasOpts});
  r.toneMapping = THREE.ACESFilmicToneMapping;
  r.toneMappingExposure = 1.05;
  r.setClearColor(0x000000, 0);
  return r;
}

export function webglOk() {
  try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch (e) { return false; }
}

export class Agent3D {
  constructor(el, look, o = {}) {
    this.el = el; this.o = o; this.raf = 0; this.alive = true; this.visible = true;
    el.classList.add("a3d");
    try { this.r = makeRenderer(); } catch (e) { this.failed = true; el.classList.add("a3d-fail"); o.onError?.(e); return; }
    this.r.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    el.prepend(this.r.domElement);
    Object.assign(this, stage(this.r));
    this.clock = new THREE.Clock();
    this.setLook(look, o.moods);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(el);
    this.io = new IntersectionObserver((es) => { this.visible = es.some((x) => x.isIntersecting); });
    this.io.observe(el);
    if (o.interactive !== false) this.bindPointer();
    this.resize();
    this.loop = this.loop.bind(this);
    this.raf = requestAnimationFrame(this.loop);
  }
  setLook(look, moods = this.moods) {
    this.moods = moods;
    if (this.av) { this.scene.remove(this.av.root); this.av.dispose(); }
    const keep = this.av ? {state: this.av.state, drag: this.av.drag} : null;
    this.av = new Avatar(look, {hue: this.o.hue, moods});
    if (keep) { this.av.state = keep.state; this.av.drag = keep.drag; }
    this.scene.add(this.av.root);
    this.rim.color.set(this.av.look.accent);
    this.fill.color.set(this.av.look.glow);
    this.el.dataset.bg = this.av.look.bg;
    this.el.style.setProperty("--a3d-body", this.av.look.body);
    this.el.style.setProperty("--a3d-accent", this.av.look.accent);
    this.el.style.setProperty("--a3d-glow", this.av.look.glow);
    if (this.av.look.model === "custom") {
      const av = this.av, url = this.o.modelUrl;
      if (!url) { this.o.onError?.(new Error("no_model")); return this.setLook({...look, model: "yadro"}, moods); }
      attachCustom(av, url).catch((e) => { if (this.av === av) { this.o.onError?.(e); this.setLook({...look, model: "yadro"}, moods); } });
    }
  }
  setMoods(m) { this.moods = m; this.av?.setMoods(m); }
  setState(s) { this.av?.setState(s); this.el.dataset.state = s; }
  setLevel(v) { this.av?.setLevel(v); }
  resize() {
    const w = Math.max(40, this.el.clientWidth), h = Math.max(40, this.el.clientHeight);
    this.r.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }
  bindPointer() {
    const el = this.r.domElement;
    let down = null;
    el.style.touchAction = "none";
    el.addEventListener("pointerdown", (e) => { this.dragging = true; down = {x: e.clientX, y: e.clientY, yaw: this.av.drag.yaw, pitch: this.av.drag.pitch}; el.setPointerCapture(e.pointerId); el.classList.add("grab"); });
    el.addEventListener("pointermove", (e) => {
      const b = el.getBoundingClientRect();
      this.av.gaze.x = clamp(((e.clientX - b.left) / b.width) * 2 - 1, -1, 1);
      this.av.gaze.y = clamp(-(((e.clientY - b.top) / b.height) * 2 - 1), -1, 1);
      if (!down) return;
      this.av.drag.yaw = clamp(down.yaw + (e.clientX - down.x) / 90, -2.4, 2.4);
      this.av.drag.pitch = clamp(down.pitch + (e.clientY - down.y) / 160, -0.5, 0.5);
    });
    const up = () => { down = null; this.dragging = false; el.classList.remove("grab"); };
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", up);
    el.addEventListener("pointerleave", () => { this.av.gaze.x = 0; this.av.gaze.y = 0; });
    el.addEventListener("dblclick", () => { this.av.drag.yaw = 0; this.av.drag.pitch = 0; });
  }
  loop() {
    if (!this.alive) return;
    this.raf = requestAnimationFrame(this.loop);
    const dt = this.clock.getDelta();
    if (!this.visible || document.hidden) return;
    if (this.o.still) { this.av.t = 1.2; this.av.update(0); }
    else this.av.update(dt);
    if (!this.dragging) { this.av.drag.yaw *= 0.985; this.av.drag.pitch *= 0.96; }
    this.r.render(this.scene, this.camera);
  }
  dispose() {
    this.alive = false;
    cancelAnimationFrame(this.raf);
    this.ro?.disconnect(); this.io?.disconnect();
    this.av?.dispose();
    this.scene?.environment?.dispose();
    this.r?.dispose();
    this.r?.forceContextLoss?.();
    this.r?.domElement.remove();
  }
}

// ------------------------------------------------------------------ kichik rasmlar (ro'yxat, jamoa kartalari)
let thumbR = null, thumbStage = null;
const THUMBS = new Map();
export async function thumbnail(look, {hue, moods, size = 96, modelUrl} = {}) {
  const key = JSON.stringify([normLook(look, hue), size, modelUrl || ""]);
  if (THUMBS.has(key)) return THUMBS.get(key);
  const job = (async () => {
    if (!thumbR) { thumbR = makeRenderer({preserveDrawingBuffer: true}); thumbStage = stage(thumbR); }
    const av = new Avatar(look, {hue, moods});
    if (av.look.model === "custom") {
      if (!modelUrl) throw new Error("no_model");
      await attachCustom(av, modelUrl);
    }
    thumbStage.rim.color.set(av.look.accent);
    thumbStage.fill.color.set(av.look.glow);
    av.t = 1.3;
    av.update(0);
    av.root.rotation.y = -0.32;
    thumbR.setPixelRatio(2);
    thumbR.setSize(size, size, false);
    thumbStage.camera.aspect = 1;
    thumbStage.camera.updateProjectionMatrix();
    thumbStage.scene.add(av.root);
    thumbR.render(thumbStage.scene, thumbStage.camera);
    const url = thumbR.domElement.toDataURL("image/png");
    thumbStage.scene.remove(av.root);
    av.dispose();
    return url;
  })();
  THUMBS.set(key, job);
  if (THUMBS.size > 120) THUMBS.delete(THUMBS.keys().next().value);
  job.catch(() => THUMBS.delete(key));
  return job;
}
