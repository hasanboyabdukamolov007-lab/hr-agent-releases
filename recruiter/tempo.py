"""3.13.0: gapirish tezligi — ovozni balandligini (tembrini) o'zgartirmasdan tezlatish yoki sekinlatish.

ElevenLabs'da tezlik API'ning o'zida bor (voice_settings.speed, 0.7–1.2). Gemini TTS va Gemini Live'da tezlik
parametri yo'q, shuning uchun tayyor ovoz shu yerda WSOLA usuli bilan qayta yig'iladi: 30 ms li bo'laklar
o'xshash joyidan ulanadi, natijada ovoz tezroq/sekinroq, lekin "chipmunk" bo'lib qolmaydi.

Tempo — oqim uchun (jonli qo'ng'iroq: Gemini audiosi bo'lak-bo'lak keladi); stretch() — tayyor audio uchun.
shorten_pauses() — gaplar orasidagi uzun jimlikni qisqartiradi (ovozli javoblar tabiiyroq va tezroq eshitiladi).
"""
from __future__ import annotations

import numpy as np

# Sozlama qiymati → tezlik koeffitsienti. «fast» — standart (rahbar «juda sekin gapiryapti» degani uchun).
SPEEDS: dict[str, float] = {"slow": 0.9, "normal": 1.0, "fast": 1.15}
DEFAULT_SPEED = "fast"
# Ovozli javobdagi jimlik shundan uzun bo'lsa qisqartiriladi (ms); None — qisqartirilmaydi
MAX_PAUSE_MS: dict[str, int | None] = {"slow": None, "normal": 450, "fast": 300}


def speed_name(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in SPEEDS else DEFAULT_SPEED


def factor(value) -> float:
    return SPEEDS[speed_name(value)]


def speed_of(rec) -> str:
    """Agent sozlamasidagi tezlik (Sozlamalar → Ovoz → «Gapirish tezligi»)."""
    try:
        return speed_name(rec.cfg.company.voice.speed)
    except Exception:  # noqa: BLE001 — eski sozlama / test obyekti
        return DEFAULT_SPEED


class Tempo:
    """Oqimli WSOLA. push(pcm16) → tayyor bo'lgan qismi (pcm16), flush() → qolgani. factor=1 — o'zgarishsiz."""

    def __init__(self, rate: int, speed: float, win_ms: int = 30, seek_ms: int = 8):
        self.speed = float(speed)
        self.n = max(32, int(rate * win_ms / 1000) // 2 * 2)
        self.hs = self.n // 2                              # chiqish qadami
        self.ha = self.hs * self.speed                     # kirish qadami (tezroq — kattaroq)
        self.seek = max(1, int(rate * seek_ms / 1000))
        k = np.arange(self.n, dtype=np.float32)
        self.win = (0.5 - 0.5 * np.cos(2 * np.pi * k / self.n)).astype(np.float32)   # davriy Hann: 50% ustma-ust = 1
        self.reset()

    @property
    def active(self) -> bool:
        return abs(self.speed - 1.0) > 1e-3

    @property
    def holding(self) -> bool:
        """Hali eshittirilmagan audio ichkarida qolganmi."""
        return self.active and (self.pending or len(self.buf) > 0)

    def reset(self) -> None:
        """Suhbatdosh gapni bo'ldi yoki yangi navbat — eski qoldiq tashlanadi."""
        self.buf = np.zeros(0, dtype=np.float32)
        self.off = 0                                       # buf[0] ning umumiy indeksi
        self.k = 0                                         # chiqarilgan kadrlar soni
        self.prev = 0                                      # oxirgi tanlangan bo'lak boshi (umumiy indeks)
        self.tail = np.zeros(self.hs, dtype=np.float32)
        self.pending = False                               # chiqishda hali aytilmagan dum bor
        self._odd = b""                                    # toq baytli bo'lakdan qolgan bayt

    def push(self, pcm: bytes) -> bytes:
        if not self.active:
            return pcm
        data = self._odd + pcm
        n = len(data) // 2 * 2
        self._odd = data[n:]
        if n:
            x = np.frombuffer(data[:n], dtype="<i2").astype(np.float32)
            self.buf = np.concatenate([self.buf, x])
        return self._run(final=False)

    def flush(self) -> bytes:
        """Navbat tugadi: qolgan audio to'liq chiqariladi (oxiri jimlik bilan to'ldirib)."""
        if not self.active:
            return b""
        if not len(self.buf) and not self.pending:
            return b""
        out = self._run(final=True)
        rest = self.tail if self.pending else np.zeros(0, dtype=np.float32)
        res = out + _to_pcm(rest)
        self.reset()
        return res

    def _seg(self, start: int, length: int) -> np.ndarray:
        i = start - self.off
        s = self.buf[max(0, i):max(0, i + length)]
        if i < 0:
            s = np.concatenate([np.zeros(min(length, -i), dtype=np.float32), s])
        if len(s) < length:
            s = np.concatenate([s, np.zeros(length - len(s), dtype=np.float32)])
        return s

    def _run(self, final: bool) -> bytes:
        n, hs, seek = self.n, self.hs, self.seek
        end = self.off + len(self.buf)                     # mavjud kirishning oxiri (umumiy indeks)
        outs: list[np.ndarray] = []
        while True:
            ideal = int(round(self.k * self.ha))
            if self.k == 0:
                need = n
            else:
                need = max(ideal + seek + n, self.prev + hs + n)
            if need > end:
                # oxirgi navbatda: hali chiqmagan kirish bor bo'lsa — jimlik bilan to'ldirib davom etamiz
                if not final or ideal >= end:
                    break
            if self.k == 0:
                pos = 0
            else:
                target = self._seg(self.prev + hs, n)       # tabiiy davomi
                lo = max(0, ideal - seek)
                region = self._seg(lo, n + 2 * seek)
                corr = np.correlate(region, target, mode="valid")
                sq = np.concatenate([[0.0], np.cumsum(region.astype(np.float64) ** 2)])
                energy = np.sqrt(sq[n:n + len(corr)] - sq[:len(corr)]) + 1e-6
                pos = lo + int(np.argmax(corr / energy))
            seg = self._seg(pos, n) * self.win
            outs.append(self.tail + seg[:hs])
            self.tail = seg[hs:].copy()
            self.pending = True
            self.prev = pos
            self.k += 1
            # endi kerak bo'lmagan kirishni tashlaymiz
            keep_from = min(self.prev + hs, int(round(self.k * self.ha)) - seek)
            drop = keep_from - self.off
            if drop > 0:
                self.buf = self.buf[drop:]
                self.off += drop
        return _to_pcm(np.concatenate(outs)) if outs else b""


def _to_pcm(x: np.ndarray) -> bytes:
    if not len(x):
        return b""
    return np.clip(np.round(x), -32768, 32767).astype("<i2").tobytes()


def stretch(pcm: bytes, rate: int, speed: float) -> bytes:
    """Tayyor audio uchun: butun PCM16 ni bir yo'la tezlatadi/sekinlatadi."""
    t = Tempo(rate, speed)
    if not t.active:
        return pcm
    return t.push(pcm) + t.flush()


def shorten_pauses(pcm: bytes, rate: int, max_ms: int | None, frame_ms: int = 10, min_level: float = 0.02) -> bytes:
    """max_ms dan uzun jimliklarni max_ms gacha qisqartiradi (boshi va oxiridagi jimlik ham)."""
    if not max_ms:
        return pcm
    n = len(pcm) // 2 * 2
    a = np.frombuffer(pcm[:n], dtype="<i2").astype(np.float32)
    f = max(1, rate * frame_ms // 1000)
    cnt = len(a) // f
    if cnt < 3:
        return pcm
    rms = np.sqrt((a[:cnt * f].reshape(cnt, f) ** 2).mean(axis=1))
    peak = float(rms.max())
    if peak <= 0:
        return pcm
    silent = rms < peak * min_level
    keep_frames = max(1, max_ms // frame_ms)
    keep = np.ones(cnt, dtype=bool)
    i = 0
    while i < cnt:
        if not silent[i]:
            i += 1
            continue
        j = i
        while j < cnt and silent[j]:
            j += 1
        if j - i > keep_frames:
            half = keep_frames // 2
            keep[i + half:j - (keep_frames - half)] = False
        i = j
    if keep.all():
        return pcm
    parts = [a[k * f:(k + 1) * f] for k in range(cnt) if keep[k]]
    parts.append(a[cnt * f:])
    return np.concatenate(parts).astype("<i2").tobytes()
