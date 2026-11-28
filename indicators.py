"""ইন্ডিকেটর ও স্ট্রাকচার — কোনো বাইরের লাইব্রেরি ছাড়া, খাঁটি Python।"""
from typing import List, NamedTuple, Tuple


class Candle(NamedTuple):
    t: int      # ওপেন টাইম (ms)
    o: float
    h: float
    l: float
    c: float
    v: float


TF_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def fmt_price(p: float) -> str:
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 10:
        return f"{p:.3f}"
    if p >= 1:
        return f"{p:.4f}"
    return f"{p:.5f}"


def ema(values: List[float], period: int) -> List[float]:
    out = []
    k = 2.0 / (period + 1)
    s = 0.0
    e = 0.0
    for i, v in enumerate(values):
        if i < period:
            s += v
            e = s / (i + 1)      # শুরুতে সিম্পল গড় দিয়ে সিড
        else:
            e = v * k + e * (1 - k)
        out.append(e)
    return out


def _rsi_val(ag: float, al: float) -> float:
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def rsi(closes: List[float], period: int = 14) -> List[float]:
    n = len(closes)
    out = [50.0] * n
    if n <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag, al = gains / period, losses / period
    out[period] = _rsi_val(ag, al)
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        ag = (ag * (period - 1) + max(d, 0.0)) / period
        al = (al * (period - 1) + max(-d, 0.0)) / period
        out[i] = _rsi_val(ag, al)
    return out


def atr(candles: List[Candle], period: int = 14) -> List[float]:
    n = len(candles)
    out = [0.0] * n
    if n == 0:
        return out
    trs = [candles[0].h - candles[0].l]
    for i in range(1, n):
        c, pc = candles[i], candles[i - 1].c
        trs.append(max(c.h - c.l, abs(c.h - pc), abs(c.l - pc)))
    a = 0.0
    for i in range(n):
        if i < period - 1:
            out[i] = sum(trs[: i + 1]) / (i + 1)
        elif i == period - 1:
            a = sum(trs[:period]) / period
            out[i] = a
        else:
            a = (a * (period - 1) + trs[i]) / period
            out[i] = a
    return out


def vol_ratio(candles: List[Candle], n: int = 20) -> float:
    """শেষ ক্যান্ডেলের ভলিউম / আগের n ক্যান্ডেলের গড়।"""
    if len(candles) < n + 1:
        return 1.0
    avg = sum(x.v for x in candles[-n - 1:-1]) / n
    return candles[-1].v / avg if avg > 0 else 1.0


def swings(candles: List[Candle], left: int = 3, right: int = 3) -> Tuple[list, list]:
    """সুইং হাই/লো। রিটার্ন: ([(index, price)...], [(index, price)...])"""
    highs, lows = [], []
    n = len(candles)
    for i in range(left, n - right):
        h, l = candles[i].h, candles[i].l
        win = candles[i - left: i + right + 1]
        if h == max(x.h for x in win) and all(candles[j].h < h for j in range(i - left, i)):
            highs.append((i, h))
        if l == min(x.l for x in win) and all(candles[j].l > l for j in range(i - left, i)):
            lows.append((i, l))
    return highs, lows


def structure(candles: List[Candle], left: int = 3, right: int = 3) -> int:
    """+1 = HH+HL (আপট্রেন্ড), -1 = LH+LL (ডাউনট্রেন্ড), 0 = রেঞ্জ/অস্পষ্ট"""
    sh, sl = swings(candles, left, right)
    if len(sh) < 2 or len(sl) < 2:
        return 0
    hh, hl = sh[-1][1] > sh[-2][1], sl[-1][1] > sl[-2][1]
    lh, ll = sh[-1][1] < sh[-2][1], sl[-1][1] < sl[-2][1]
    if hh and hl:
        return 1
    if lh and ll:
        return -1
    return 0


def merge_levels(*level_lists, tol_pct: float = 0.4):
    """কাছাকাছি লেভেলগুলো এক করে। ইনপুট/আউটপুট: [(price, touches)...] (দাম অনুযায়ী সাজানো)"""
    pts = sorted((x for lst in level_lists for x in lst), key=lambda z: z[0])
    out = []
    for p, n in pts:
        if out and abs(p - out[-1][0]) / out[-1][0] * 100 <= tol_pct:
            p0, n0 = out[-1]
            out[-1] = ((p0 * n0 + p * n) / (n0 + n), n0 + n)
        else:
            out.append((p, n))
    return out


def sr_levels(candles: List[Candle], left: int = 3, right: int = 3, tol_pct: float = 0.4):
    sh, sl = swings(candles, left, right)
    pts = [(p, 1) for _, p in sh] + [(p, 1) for _, p in sl]
    return merge_levels(pts, tol_pct=tol_pct)


def resample(candles: List[Candle], dst_ms: int) -> List[Candle]:
    """ছোট টাইমফ্রেম থেকে বড় টাইমফ্রেম বানায় (UTC-তে অ্যালাইন)। শেষ বাকেট অসম্পূর্ণ হতে পারে।"""
    out = []
    cur = None
    for c in candles:
        b = c.t - (c.t % dst_ms)
        if cur is None or cur[0] != b:
            if cur is not None:
                out.append(Candle(*cur))
            cur = [b, c.o, c.h, c.l, c.c, c.v]
        else:
            cur[2] = max(cur[2], c.h)
            cur[3] = min(cur[3], c.l)
            cur[4] = c.c
            cur[5] += c.v
    if cur is not None:
        out.append(Candle(*cur))
    return out
