"""মাল্টি-টাইমফ্রেম অ্যানালাইসিস -> Entry / SL / TP / কারণসহ সিগন্যাল।

ধাপ:  1D + 4H = বড় ছবি (বায়াস)  ->  1H = স্ট্রাকচার  ->  15m = সেটআপ
      ->  5m + 1m = এন্ট্রি ট্রিগার  ->  S/R দেখে SL/TP ঠিক করা  ->  স্কোর (০-১০০)
"""
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import config
from indicators import (
    Candle, TF_MS, atr, ema, merge_levels, rsi, sr_levels, structure, vol_ratio,
)


class Frame:
    """এক টাইমফ্রেমের ক্যান্ডেল + ইন্ডিকেটর।"""

    def __init__(self, candles: List[Candle], with_structure: bool = False):
        self.c = candles
        self.closes = [x.c for x in candles]
        self.e20 = ema(self.closes, 20)
        self.e50 = ema(self.closes, 50)
        self.e200 = ema(self.closes, 200)
        self.rsi = rsi(self.closes, 14)
        self.atr = atr(candles, 14)
        self.last = candles[-1]
        self.st = structure(candles) if with_structure else 0


@dataclass
class Signal:
    id: str
    symbol: str
    side: str            # "LONG" / "SHORT"
    entry: float
    entry_lo: float
    entry_hi: float
    sl: float
    tp: float
    sl_pct: float
    tp_pct: float
    rr: float
    score: int
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    margin: float = 0.0
    notional: float = 0.0
    qty: float = 0.0
    loss_usd: float = 0.0
    gain_usd: float = 0.0
    fees_usd: float = 0.0
    created_ms: int = 0


# ------------------------------------------------------------------ পজিশন সাইজ
def size_position(entry: float, sl_pct: float, tp_pct: float) -> dict:
    margin = config.ACCOUNT_USD * config.MARGIN_PCT / 100.0
    notional = margin * config.LEVERAGE
    return {
        "margin": margin,
        "notional": notional,
        "qty": notional / entry,
        "fees_usd": notional * config.FEE_PCT / 100.0 * 2,
        "loss_usd": notional * sl_pct / 100.0,
        "gain_usd": notional * tp_pct / 100.0,
    }


# ------------------------------------------------------------------ SL / TP নির্ধারণ
def build_trade(s: int, entry: float, levels, atr_abs: float):
    """s=+1 লং, -1 শর্ট। levels = [(price, touches)...]।
    রিটার্ন (trade_dict, None) অথবা (None, কারণ)।"""
    # d>0 মানে লেভেলটা প্রফিটের দিকে (টার্গেট), d<0 মানে উল্টো দিকে (SL-এর ভিত্তি)
    dists = [(s * (p - entry) / entry * 100.0, p) for p, _ in levels]

    # --- Stop Loss: প্রথম অর্থবহ স্ট্রাকচারের ঠিক পেছনে ---
    buf = max(0.3 * atr_abs / entry * 100.0, 0.2)
    stop_side = sorted((-d, p) for d, p in dists if d < 0)
    sl_pct, sl_level, structural = None, None, False
    for dist, p in stop_side:
        if dist < config.MIN_STRUCT_SL_PCT:
            continue                      # খুব কাছের লেভেল — SL এর ভিত্তি নয়
        if dist + buf <= config.MAX_SL_PCT:
            sl_pct, sl_level, structural = dist + buf, p, True
        break                             # প্রথম অর্থবহ লেভেলটাই দেখা হয়
    if sl_pct is None:
        sl_pct = config.DEFAULT_SL_PCT
    elif sl_pct < config.DEFAULT_SL_PCT:
        sl_pct = config.DEFAULT_SL_PCT    # ডিফল্টের চেয়ে কাছে হলে ডিফল্ট (স্ট্রাকচারের আরও পেছনে)

    # --- Take Profit: প্রথম অর্থবহ রেজিস্ট্যান্সের ঠিক আগে ---
    tgt = sorted((d, p) for d, p in dists if d >= config.MIN_TARGET_PCT)
    tp_level = None
    if tgt and tgt[0][0] <= config.MAX_TP_PCT + 0.5:
        tp_pct = min(tgt[0][0] - 0.15, config.MAX_TP_PCT)
        tp_level = tgt[0][1]
        if tp_pct < sl_pct * config.MIN_RR:
            return None, (
                f"পরের {'রেজিস্ট্যান্স' if s == 1 else 'সাপোর্ট'} খুব কাছে "
                f"({tgt[0][0]:.1f}%) — R:R যথেষ্ট নয়"
            )
    else:
        tp_pct = max(config.DEFAULT_TP_PCT, sl_pct * config.MIN_RR)
        tp_pct = min(tp_pct, config.MAX_TP_PCT)
        if tp_pct < sl_pct * config.MIN_RR:
            return None, "SL অনেক দূরে, R:R মিলছে না"

    near_support = bool(stop_side) and stop_side[0][0] <= 2.0
    return {
        "sl_pct": sl_pct, "tp_pct": tp_pct, "rr": tp_pct / sl_pct,
        "structural": structural, "sl_level": sl_level, "tp_level": tp_level,
        "near_level": near_support,
    }, None


# ------------------------------------------------------------------ এক দিকের মূল্যায়ন
def trend_dir(F: Frame) -> int:
    c, a, b = F.last.c, F.e20[-1], F.e50[-1]
    if c > b and a > b:
        return 1
    if c < b and a < b:
        return -1
    return 0


def evaluate(s: int, F: Dict[str, Frame], price: float, levels, btc_state=None, symbol: str = ""):
    pts, why, block, warn = 0, [], [], []
    d1, h4, h1, m15, m5 = F["1d"], F["4h"], F["1h"], F["15m"], F["5m"]
    m1 = F.get("1m")
    up = "উপরে" if s == 1 else "নিচে"
    gt = ">" if s == 1 else "<"

    # 1D (১০)
    if s * (d1.last.c - d1.e50[-1]) > 0:
        pts += 6
        why.append(f"1D ক্লোজ EMA50-এর {up} — বড় ছবির বায়াস {'বুলিশ' if s == 1 else 'বেয়ারিশ'}")
    if s * (d1.e50[-1] - d1.e200[-1]) > 0:
        pts += 4
        why.append(f"1D: EMA50 {gt} EMA200")

    # 4H (২০)
    if h4.st == s:
        pts += 10
        why.append(f"4H স্ট্রাকচার: {'Higher High + Higher Low' if s == 1 else 'Lower High + Lower Low'}")
    if s * (h4.last.c - h4.e50[-1]) > 0:
        pts += 5
        why.append(f"4H ক্লোজ EMA50-এর {up}")
    if s * (h4.e50[-1] - h4.e200[-1]) > 0:
        pts += 5
    if s * (h4.last.c - h4.e50[-1]) < 0 and s * (h4.e50[-1] - h4.e200[-1]) < 0:
        block.append("4H ট্রেন্ড উল্টো দিকে")

    # 1H (২০)
    if s * (h1.e20[-1] - h1.e50[-1]) > 0:
        pts += 7
        why.append(f"1H: EMA20 {gt} EMA50 (মোমেন্টাম মিলছে)")
    if h1.st == s:
        pts += 8
        why.append(f"1H স্ট্রাকচার {'আপট্রেন্ড (HH+HL)' if s == 1 else 'ডাউনট্রেন্ড (LH+LL)'}")
    r1 = h1.rsi[-1]
    if (45 <= r1 <= 68) if s == 1 else (32 <= r1 <= 55):
        pts += 5
        why.append(f"1H RSI {r1:.0f} — সুস্থ জোন, ওভারএক্সটেন্ডেড নয়")

    # 15m (২৫)
    atr15, e20 = m15.atr[-1], m15.e20[-1]
    pair = list(zip(m15.c[-12:], m15.e20[-12:]))
    if s == 1:
        touched = any(x.l <= e + 0.25 * atr15 for x, e in pair)
    else:
        touched = any(x.h >= e - 0.25 * atr15 for x, e in pair)
    resumed = s * (m15.last.c - e20) > 0 and s * (m15.last.c - m15.c[-2].c) > 0
    prev = m15.c[-21:-1]
    if s == 1:
        breakout = m15.last.c > max(x.h for x in prev)
    else:
        breakout = m15.last.c < min(x.l for x in prev)
    vr15 = vol_ratio(m15.c)
    if touched and resumed:
        pts += 15
        why.append(f"15m পুলব্যাক: EMA20 ছুঁয়ে আবার {'উপরের' if s == 1 else 'নিচের'} দিকে ফিরেছে")
    elif breakout and vr15 >= 1.3:
        pts += 15
        why.append(f"15m ব্রেকআউট ভলিউমসহ (গড়ের x{vr15:.1f})")
    if s * (e20 - m15.e50[-1]) > 0:
        pts += 5
        why.append(f"15m: EMA20 {gt} EMA50")
    r15 = m15.rsi[-1]
    if (45 <= r15 <= 70) if s == 1 else (30 <= r15 <= 55):
        pts += 5
    # ব্লকার
    if s * (price - e20) > 2.0 * atr15:
        block.append("দাম 15m EMA20 থেকে অনেক দূরে (চেজ করা হবে)")
    if (r15 > 75) if s == 1 else (r15 < 25):
        block.append(f"15m RSI {r15:.0f} — অতিরিক্ত {'ওভারবট' if s == 1 else 'ওভারসোল্ড'}")

    # 5m + 1m ট্রিগার (১৫)
    if s * (m5.last.c - m5.e20[-1]) > 0 and s * (m5.last.c - m5.last.o) > 0:
        pts += 8
        why.append(f"5m ক্যান্ডেল EMA20-এর {up} {'বুলিশ' if s == 1 else 'বেয়ারিশ'} ক্লোজ")
    if m1 is not None and len(m1.c) >= 5:
        ok1 = s * (m1.last.c - m1.e20[-1]) > 0 and s * (m1.last.c - m1.c[-4].c) > 0
    else:
        ok1 = s * (m5.e20[-1] - m5.e20[-4]) > 0
    if ok1:
        pts += 4
        why.append("1m/5m মোমেন্টাম একই দিকে")
    if vr15 >= 1.2:
        pts += 3
        why.append(f"ভলিউম গড়ের x{vr15:.1f}")

    # BTC ফিল্টার (অল্টকয়েনের জন্য)
    if btc_state and symbol != "BTCUSDT":
        if btc_state.get("4h") == -s and btc_state.get("1h") == -s:
            block.append("BTC-র 4H ও 1H দুটোই উল্টো দিকে")

    # SL/TP + লেভেল (১০)
    trade, why_not = build_trade(s, price, levels, h1.atr[-1])
    if trade is None:
        block.append(why_not)
    else:
        if trade["structural"]:
            pts += 5
            lvl = trade["sl_level"]
            why.append(
                f"SL {'সাপোর্ট' if s == 1 else 'রেজিস্ট্যান্স'} ({lvl:.6g}) এর পেছনে বসানো হয়েছে"
            )
        else:
            warn.append(f"কাছাকাছি স্ট্রাকচার পাওয়া যায়নি — SL ডিফল্ট {trade['sl_pct']:.1f}%")
        if trade["rr"] >= 1.2:
            pts += 5
            why.append(f"Risk:Reward 1:{trade['rr']:.2f}")
        if trade["tp_level"]:
            why.append(
                f"TP পরের {'রেজিস্ট্যান্স' if s == 1 else 'সাপোর্ট'} ({trade['tp_level']:.6g}) এর ঠিক আগে"
            )
        if trade["rr"] < 1.2:
            warn.append(f"R:R মাত্র 1:{trade['rr']:.2f} — ফি ধরলে মার্জিন কম")
    return {"score": int(pts), "why": why, "block": block, "warn": warn, "trade": trade}


# ------------------------------------------------------------------ মূল ফাংশন
def analyze(symbol: str, data: Dict[str, List[Candle]], btc_state=None, now_ms: Optional[int] = None):
    """data = {"1d":[..], "4h":[..], "1h":[..], "15m":[..], "5m":[..], "1m":[..] (ঐচ্ছিক)}
    রিটার্ন (Signal | None, dbg)"""
    dbg = {"symbol": symbol, "long": None, "short": None, "note": "", "state": None, "price": None}
    for tf in ("1d", "4h", "1h", "15m", "5m"):
        if tf not in data or len(data[tf]) < 60:
            dbg["note"] = f"{tf} ডেটা যথেষ্ট নয়"
            return None, dbg

    F = {tf: Frame(data[tf], with_structure=(tf in ("4h", "1h"))) for tf in ("1d", "4h", "1h", "15m", "5m")}
    if "1m" in data and len(data["1m"]) >= 25:
        F["1m"] = Frame(data["1m"])
    price = F["1m"].last.c if "1m" in F else F["5m"].last.c
    dbg["price"] = price
    dbg["state"] = {"4h": trend_dir(F["4h"]), "1h": trend_dir(F["1h"])}

    levels = merge_levels(sr_levels(data["1h"][-300:]), sr_levels(data["4h"][-300:]))
    res = {1: evaluate(1, F, price, levels, btc_state, symbol),
           -1: evaluate(-1, F, price, levels, btc_state, symbol)}
    dbg["long"] = {k: res[1][k] for k in ("score", "block")}
    dbg["short"] = {k: res[-1][k] for k in ("score", "block")}

    cands = []
    for s in (1, -1):
        r, o = res[s], res[-s]
        if (r["trade"] and not r["block"] and r["score"] >= config.MIN_SCORE
                and r["score"] - o["score"] >= config.SCORE_LEAD):
            cands.append((r["score"], s))
    if not cands:
        return None, dbg

    _, s = max(cands)
    r = res[s]
    t = r["trade"]
    side = "LONG" if s == 1 else "SHORT"
    sl = price * (1 - s * t["sl_pct"] / 100.0)
    tp = price * (1 + s * t["tp_pct"] / 100.0)
    z = config.ENTRY_ZONE_PCT / 100.0
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    sig = Signal(
        id=f"{symbol}-{side}-{ts}", symbol=symbol, side=side, entry=price,
        entry_lo=price * (1 - z), entry_hi=price * (1 + z), sl=sl, tp=tp,
        sl_pct=t["sl_pct"], tp_pct=t["tp_pct"], rr=t["rr"], score=r["score"],
        reasons=r["why"], warnings=r["warn"], created_ms=ts,
        **size_position(price, t["sl_pct"], t["tp_pct"]),
    )
    return sig, dbg
