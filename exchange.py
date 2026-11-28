"""ফ্রি পাবলিক API থেকে ক্যান্ডেল ডেটা (API key লাগে না)।
Binance Futures -> Bybit -> Binance Spot, একটা ব্যর্থ হলে পরেরটা।"""
import json
import time
import urllib.error
import urllib.request
from typing import List

import config
from indicators import Candle, TF_MS


class ExchangeError(Exception):
    pass


_UA = {"User-Agent": "Mozilla/5.0 (tradebot)"}


def _http_json(url: str, timeout: int = 15):
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=_UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1.5)
                last = e
                continue
            raise ExchangeError(f"HTTP {e.code}") from None
        except Exception as e:  # নেটওয়ার্ক/টাইমআউট
            last = e
            time.sleep(1)
    raise ExchangeError(str(last))


def _binance_like(base_url, symbol, tf, limit, end_ms):
    url = f"{base_url}?symbol={symbol}&interval={tf}&limit={int(limit)}"
    if end_ms:
        url += f"&endTime={int(end_ms)}"
    rows = _http_json(url)
    if not isinstance(rows, list):
        raise ExchangeError(str(rows)[:120])
    return [
        Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
        for r in rows
    ]


def _binance_fut(symbol, tf, limit, end_ms):
    return _binance_like("https://fapi.binance.com/fapi/v1/klines", symbol, tf, limit, end_ms)


def _binance_spot(symbol, tf, limit, end_ms):
    return _binance_like("https://data-api.binance.vision/api/v3/klines", symbol, tf, limit, end_ms)


_BYBIT_TF = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}


def _bybit(symbol, tf, limit, end_ms):
    url = (
        "https://api.bybit.com/v5/market/kline?category=linear"
        f"&symbol={symbol}&interval={_BYBIT_TF[tf]}&limit={int(limit)}"
    )
    if end_ms:
        url += f"&end={int(end_ms)}"
    data = _http_json(url)
    if data.get("retCode") != 0:
        raise ExchangeError(f"bybit: {data.get('retMsg')}")
    rows = data["result"]["list"]            # নতুন থেকে পুরনো ক্রমে আসে
    out = [
        Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
        for r in rows
    ]
    out.sort(key=lambda c: c.t)
    return out


_FETCHERS = {"binance": _binance_fut, "bybit": _bybit, "binance_spot": _binance_spot}
_sticky = {"i": 0}


def get_klines(symbol: str, tf: str, limit: int = 300, end_ms=None, closed_only: bool = True) -> List[Candle]:
    names = config.EXCHANGES
    start = _sticky["i"] % len(names)
    order = list(range(start, len(names))) + list(range(0, start))
    errs = []
    for idx in order:
        name = names[idx]
        fn = _FETCHERS.get(name)
        if fn is None:
            errs.append(f"{name}: অজানা সোর্স")
            continue
        try:
            candles = fn(symbol, tf, limit, end_ms)
        except Exception as e:
            errs.append(f"{name}: {e}")
            continue
        if not candles:
            errs.append(f"{name}: খালি ডেটা")
            continue
        _sticky["i"] = idx
        if closed_only:
            now = time.time() * 1000
            candles = [c for c in candles if c.t + TF_MS[tf] <= now]
        return candles
    raise ExchangeError(f"{symbol} {tf} — " + " | ".join(errs))


def get_klines_range(symbol: str, tf: str, start_ms: int, end_ms: int) -> List[Candle]:
    """start_ms থেকে end_ms পর্যন্ত সব ক্লোজড ক্যান্ডেল (ব্যাকটেস্টের জন্য)।"""
    out: List[Candle] = []
    cur_end = int(end_ms)
    prev_earliest = None
    while True:
        batch = get_klines(symbol, tf, 1000, end_ms=cur_end, closed_only=True)
        if not batch:
            break
        out = batch + out
        earliest = batch[0].t
        if earliest <= start_ms or (prev_earliest is not None and earliest >= prev_earliest):
            break
        prev_earliest = earliest
        cur_end = earliest - 1
        time.sleep(0.12)
    seen, res = set(), []
    for c in out:
        if c.t >= start_ms and c.t not in seen:
            seen.add(c.t)
            res.append(c)
    res.sort(key=lambda c: c.t)
    return res


class Feed:
    """ক্যান্ডেল ক্যাশ: নতুন ক্যান্ডেল ক্লোজ হওয়ার আগে আবার ফেচ করে না।"""

    LIMITS = {"1d": 300, "4h": 300, "1h": 300, "15m": 300, "5m": 300, "1m": 120}

    def __init__(self):
        self.cache = {}

    def get(self, symbol: str, tf: str) -> List[Candle]:
        key = (symbol, tf)
        now = int(time.time() * 1000)
        ent = self.cache.get(key)
        if ent and now < ent[0]:
            return ent[1]
        candles = get_klines(symbol, tf, self.LIMITS[tf])
        nxt = candles[-1].t + 2 * TF_MS[tf] + 2000 if candles else now + 30_000
        self.cache[key] = (nxt, candles)
        return candles
