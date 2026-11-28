#!/usr/bin/env python3
"""পুরনো ডেটায় স্ট্র্যাটেজি যাচাই (ওয়াক-ফরওয়ার্ড)।

  python3 backtest.py --days 60                    সব কয়েন
  python3 backtest.py --days 90 --symbols BTCUSDT,SOLUSDT --min-score 75

সীমাবদ্ধতা: 1m ক্যান্ডেল ও BTC-ফিল্টার ধরা হয় না; ফান্ডিং রেট/স্লিপেজ নেই।
একই ক্যান্ডেলে SL ও TP দুটোই ছুঁলে SL ধরা হয়। ফলাফল ভবিষ্যতের গ্যারান্টি নয়।
"""
import argparse
import bisect
import csv
import time
from dataclasses import asdict

import config
from analyzer import analyze
from exchange import get_klines_range
from indicators import TF_MS
from tracker import check_signal, pnl_usd, summarize

WARM = 300          # প্রতি টাইমফ্রেমে আগে থেকে এতগুলো ক্যান্ডেল লাগে
TFS = ["1d", "4h", "1h", "15m", "5m"]


def prepare(symbol: str, days: int):
    now = int(time.time() * 1000)
    start = now - days * 86_400_000
    data = {}
    for tf in TFS:
        t0 = start - WARM * TF_MS[tf]
        data[tf] = get_klines_range(symbol, tf, t0, now)
    return start, data


def backtest_symbol(symbol: str, days: int, data=None, start=None):
    if data is None:
        start, data = prepare(symbol, days)
    opens = {tf: [c.t for c in data[tf]] for tf in TFS}
    m15, m5 = data["15m"], data["5m"]
    trades = []
    busy_until = 0
    next_ok = {"LONG": 0, "SHORT": 0}
    cool = config.COOLDOWN_HOURS * 3_600_000
    for c in m15:
        if c.t < start:
            continue
        now = c.t + TF_MS["15m"]                  # এই মুহূর্তে এই ক্যান্ডেল ক্লোজ হলো
        if now < busy_until:
            continue
        snap = {}
        for tf in TFS:
            idx = bisect.bisect_right(opens[tf], now - TF_MS[tf])   # যেগুলো ক্লোজড
            snap[tf] = data[tf][max(0, idx - WARM):idx]
        sig, _ = analyze(symbol, snap, now_ms=now)
        if not sig or now < next_ok[sig.side]:
            continue
        sd = asdict(sig)
        j = bisect.bisect_left(opens["5m"], now)
        res = check_signal(sd, m5[j: j + 288 + 1], now + config.SIGNAL_MAX_HOURS * 3_600_000 + 1)
        if res is None:                           # ডেটা শেষ — ট্রেড অসম্পূর্ণ
            continue
        p = pnl_usd(sd, res["exit"])
        trades.append({"symbol": symbol, "side": sig.side, "time_ms": now, "score": sig.score,
                       "entry": sig.entry, "sl_pct": round(sig.sl_pct, 2), "tp_pct": round(sig.tp_pct, 2),
                       "result": res["result"], "exit": res["exit"], "pnl": round(p, 2),
                       "closed_ms": res["closed_ms"]})
        busy_until = res["closed_ms"]
        next_ok[sig.side] = res["closed_ms"] + cool
    return trades


def report(trades, label: str):
    if not trades:
        print(f"{label}: কোনো ট্রেড হয়নি")
        return
    s = summarize([{"pnl": t["pnl"], "result": t["result"]} for t in trades])
    eq = peak = dd = 0.0
    for t in sorted(trades, key=lambda x: x["closed_ms"]):
        eq += t["pnl"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    pf = "∞" if s["profit_factor"] == float("inf") else f"{s['profit_factor']:.2f}"
    print(f"{label:<10} ট্রেড {s['n']:>4} | TP {s['tp']:>3} SL {s['sl']:>3} মেয়াদ {s['expired']:>2} | "
          f"উইনরেট {s['winrate']:5.1f}% | নেট ${s['net']:>9,.1f} | PF {pf:>5} | সর্বোচ্চ ড্রডাউন ${dd:,.0f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--symbols", default=",".join(config.SYMBOLS))
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--csv", default="backtest_trades.csv")
    a = ap.parse_args()
    if a.min_score is not None:
        config.MIN_SCORE = a.min_score
    allt = []
    print(f"ব্যাকটেস্ট: {a.days} দিন | স্কোর ≥ {config.MIN_SCORE:g} | মার্জিন ${config.ACCOUNT_USD * config.MARGIN_PCT / 100:,.0f} × {config.LEVERAGE:g}x")
    for sym in [x.strip().upper() for x in a.symbols.split(",") if x.strip()]:
        try:
            t = backtest_symbol(sym, a.days)
        except Exception as e:
            print(f"{sym}: ব্যর্থ — {e}")
            continue
        report(t, sym)
        allt += t
    print("-" * 100)
    report(allt, "মোট")
    if allt:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(allt[0].keys()))
            w.writeheader()
            w.writerows(sorted(allt, key=lambda x: x["time_ms"]))
        print(f"ট্রেডের তালিকা: {a.csv}")


if __name__ == "__main__":
    main()
