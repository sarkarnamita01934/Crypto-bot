#!/usr/bin/env python3
"""ইন্টারনেট ছাড়া লজিক টেস্ট: python3 test_offline.py"""
import math
import random
import tempfile
from pathlib import Path

import config
import exchange
import telegram_bot as tg
from analyzer import analyze, build_trade, size_position
from backtest import backtest_symbol
from indicators import Candle, TF_MS, atr, ema, resample, rsi, structure, swings
from tracker import Tracker, check_signal, pnl_usd, summarize

OK = []


def check(name, cond):
    assert cond, "FAIL: " + name
    OK.append(name)
    print("ok  ", name)


# ---------- নকল ডেটা: রেজিমবদলানো র‍্যান্ডম ওয়াক ----------
def synth_5m(days=330, seed=7):
    rnd = random.Random(seed)
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % 86_400_000)
    price, out, drift = 100.0, [], 0.0
    for i in range(days * 288):
        if i % (288 * 6) == 0:
            drift = rnd.choice([-0.00006, 0.0, 0.00007, 0.00012])
        o = price
        c = o * (1 + drift + rnd.gauss(0, 0.0014))
        h = max(o, c) * (1 + abs(rnd.gauss(0, 0.0007)))
        l = min(o, c) * (1 - abs(rnd.gauss(0, 0.0007)))
        out.append(Candle(t0 + i * 300_000, o, h, l, c, 1000 * (1 + rnd.random())))
        price = c
    return out


def split(m5):
    return {tf: resample(m5, TF_MS[tf]) for tf in ("1d", "4h", "1h", "15m")} | {"5m": m5}


def slice_at(full, now):
    snap = {}
    for tf, cs in full.items():
        closed = [c for c in cs if c.t + TF_MS[tf] <= now]
        snap[tf] = closed[-300:]
    return snap


# ---------- ১. ইন্ডিকেটর ----------
check("ema ধ্রুবক সিরিজে একই থাকে", all(abs(x - 5) < 1e-9 for x in ema([5.0] * 50, 20)))
r = rsi([float(i) for i in range(1, 60)])
check("rsi সবসময় বাড়লে 100", r[-1] == 100.0)
r = rsi([100 + math.sin(i / 3) * 5 for i in range(200)])
check("rsi 0..100 এর মধ্যে", all(0 <= x <= 100 for x in r))
zig = [Candle(i * 60000, 10, p + 0.2, p - 0.2, p, 1) for i, p in enumerate(
    [10, 11, 12, 13, 12, 11, 10, 11, 12, 13, 14, 13, 12, 11, 12, 13, 14, 15, 16, 15, 14, 13, 14, 15, 16, 17, 18, 17, 16, 15])]
hs, ls = swings(zig, 2, 2)
check("সুইং হাই-লো পাওয়া যায়", len(hs) >= 2 and len(ls) >= 1)
check("HH+HL = আপট্রেন্ড", structure(zig, 2, 2) == 1)
check("atr পজিটিভ", atr(zig)[-1] > 0)

# ---------- ২. পজিশন সাইজ ----------
p = size_position(100.0, 3.0, 3.0)
check("মার্জিন = $10,000 এর 2% = $200", abs(p["margin"] - 200) < 1e-9)
check("5x এ পজিশন $1,000", abs(p["notional"] - 1000) < 1e-9)
check("3% SL এ ক্ষতি $30 (অ্যাকাউন্টের 0.3%)", abs(p["loss_usd"] - 30) < 1e-9)
check("3% TP তে লাভ $30", abs(p["gain_usd"] - 30) < 1e-9)

# ---------- ৩. SL/TP নির্ধারণ ----------
atr_abs = 0.5     # entry 100 এ 0.5%
t, why = build_trade(1, 100.0, [], atr_abs)
check("লেভেল না থাকলে ডিফল্ট 3%/3%", t and abs(t["sl_pct"] - 3) < 1e-9 and abs(t["tp_pct"] - 3) < 1e-9)
t, why = build_trade(1, 100.0, [(95.8, 3), (106.0, 2)], atr_abs)
check("সাপোর্ট 4.2% নিচে => SL ≈ 4.35% (3% এর বেশি, 5% এর কম)", t and 4.0 < t["sl_pct"] < 5.0 and t["structural"])
check("রেজিস্ট্যান্স 6% উপরে => TP ≈ 5.85%", t and 5.5 < t["tp_pct"] < 6.0)
t, why = build_trade(1, 100.0, [(98.0, 3), (102.0, 2)], atr_abs)
check("রেজিস্ট্যান্স 2% এ, SL 3% => R:R কম, বাতিল", t is None and why)
t, why = build_trade(-1, 100.0, [(104.0, 3), (93.0, 2)], atr_abs)
check("শর্ট: রেজিস্ট্যান্স উপরে 4% => SL ≈ 4.3%", t and 4.0 < t["sl_pct"] < 5.0)
check("শর্ট: সাপোর্ট 7% নিচে => TP ≈ 6.85%", t and 6.5 < t["tp_pct"] < 7.0)
t, why = build_trade(1, 100.0, [(93.0, 3)], atr_abs)
check("সাপোর্ট 7% নিচে (5% এর বেশি) => ডিফল্ট 3%, structural নয়", t and t["sl_pct"] == 3 and not t["structural"])
t, why = build_trade(1, 100.0, [(99.5, 3), (96.0, 2)], atr_abs)
check("খুব কাছের (0.5%) সাপোর্ট বাদ, পরেরটা (4%) ধরা হয়", t and t["structural"] and 4.0 < t["sl_pct"] < 5.0)

# ---------- ৪. অ্যানালাইজার: অনেক সময়ে চালিয়ে ইনভেরিয়্যান্ট চেক ----------
m5 = synth_5m()
full = split(m5)
n_sig, long_n, short_n, bad = 0, 0, 0, []
step = 288 // 6        # প্রতি 4 ঘণ্টা
start_i = 290 * 288
for i in range(start_i, len(m5) - 1, step):
    now = m5[i].t + 300_000
    snap = slice_at(full, now)
    sig, dbg = analyze("TESTUSDT", snap, now_ms=now)
    assert dbg["long"]["score"] <= 100 and dbg["short"]["score"] <= 100
    if not sig:
        continue
    n_sig += 1
    s = 1 if sig.side == "LONG" else -1
    long_n += s == 1
    short_n += s == -1
    ok = (s * (sig.tp - sig.entry) > 0 and s * (sig.entry - sig.sl) > 0
          and config.DEFAULT_SL_PCT - 1e-6 <= sig.sl_pct <= config.MAX_SL_PCT + 1e-6
          and sig.rr >= config.MIN_RR - 1e-9 and sig.score >= config.MIN_SCORE
          and abs(sig.loss_usd - sig.notional * sig.sl_pct / 100) < 1e-6
          and abs(sig.margin - 200) < 1e-9 and sig.reasons)
    if not ok:
        bad.append(sig)
check(f"অ্যানালাইজার ইনভেরিয়্যান্ট ঠিক ({n_sig}টা সিগন্যাল: {long_n} লং / {short_n} শর্ট)", not bad)
print(f"      (নকল ডেটায় {len(range(start_i, len(m5) - 1, step))}টা মুহূর্তের মধ্যে {n_sig}টায় সিগন্যাল)")

# ---------- ৫. ট্র্যাকার ----------
sig = {"id": "x", "symbol": "T", "side": "LONG", "entry": 100.0, "sl": 97.0, "tp": 103.0,
       "notional": 1000.0, "fees_usd": 1.0, "created_ms": 1000, "score": 80}
c = lambda t, h, l, cl=100: Candle(t, 100, h, l, cl, 1)
check("TP ছুঁলে TP", check_signal(sig, [c(2000, 103.5, 99)], 5000)["result"] == "TP")
check("SL ছুঁলে SL", check_signal(sig, [c(2000, 101, 96.5)], 5000)["result"] == "SL")
check("একই ক্যান্ডেলে দুটোই => SL (রক্ষণশীল)", check_signal(sig, [c(2000, 104, 96)], 5000)["result"] == "SL")
check("সিগন্যালের আগের ক্যান্ডেল উপেক্ষা", check_signal(sig, [c(500, 110, 90)], 5000) is None)
check("TP তে নেট লাভ = 30 - 1 ফি", abs(pnl_usd(sig, 103.0) - 29.0) < 1e-9)
check("SL এ নেট ক্ষতি = 30 + 1 ফি", abs(pnl_usd(sig, 97.0) + 31.0) < 1e-9)
sh = dict(sig, side="SHORT", sl=103.0, tp=97.0)
check("শর্ট TP", check_signal(sh, [c(2000, 101, 96.5)], 5000)["result"] == "TP")
check("শর্ট SL", check_signal(sh, [c(2000, 103.5, 99)], 5000)["result"] == "SL")
exp = check_signal(sig, [c(2000, 101, 99, 100.5)], 1000 + 25 * 3_600_000)
check("24 ঘণ্টা পরে EXPIRED", exp and exp["result"] == "EXPIRED")

tmp = Path(tempfile.mkdtemp()) / "state.json"
tr = Tracker(tmp)
check("নতুন সিগন্যাল অনুমোদিত", tr.can_signal("T", "LONG", 10**12)[0])
tr.add(dict(sig, created_ms=10**12))
check("চালু থাকলে একই কয়েনে দ্বিতীয় সিগন্যাল বন্ধ", not tr.can_signal("T", "SHORT", 10**12 + 1)[0])


class FakeFeed:
    def get(self, sym, tf):
        return [Candle(10**12 + 300_000, 100, 104, 99, 103, 1)]


msgs = []
tr.update(FakeFeed(), msgs.append, now_ms=10**12 + 600_000)
check("ট্র্যাকার TP ধরে, মেসেজ পাঠায়", len(tr.history) == 1 and tr.history[0]["result"] == "TP" and msgs)
check("ক্লোজের পর কুলডাউন চালু", not tr.can_signal("T", "LONG", 10**12 + 700_000)[0])
tr2 = Tracker(tmp)
check("state.json থেকে আবার লোড হয়", len(tr2.history) == 1)
check("stats ঠিক", summarize(tr2.history)["winrate"] == 100.0)

# ---------- ৬. টেলিগ্রাম মেসেজ ----------
now = m5[-1].t + 300_000
found = None
for i in range(len(m5) - 1, start_i, -step):
    snap = slice_at(full, m5[i].t + 300_000)
    s_, _ = analyze("SOLUSDT", snap, now_ms=m5[i].t + 300_000)
    if s_:
        found = s_
        found_snap = snap
        break
if found:
    text = tg.format_signal(found)
    check("টেলিগ্রাম মেসেজ ঠিকঠাক ও ছোট", "Entry" in text and "Stop Loss" in text and len(text) < 4000)
    print("\n--- নমুনা মেসেজ ---\n" + tg._strip_html(text) + "\n-------------------\n")
else:
    print("(নকল ডেটায় কোনো সিগন্যাল পাওয়া যায়নি — মেসেজ টেস্ট বাদ)")

# ---------- ৭. এক্সচেঞ্জ পার্সিং (নকল HTTP) ----------
orig = exchange._http_json
now_ms = 1_700_000_000_000
exchange._http_json = lambda url, timeout=15: [[now_ms - 120_000, "1", "2", "0.5", "1.5", "10", 0], [now_ms - 60_000, "1.5", "2", "1", "1.2", "11", 0]]
cs = exchange._binance_fut("BTCUSDT", "1m", 2, None)
check("Binance ডেটা পার্স", len(cs) == 2 and cs[0].c == 1.5 and cs[1].v == 11.0)
exchange._http_json = lambda url, timeout=15: {"retCode": 0, "result": {"list": [
    [str(now_ms - 60_000), "1.5", "2", "1", "1.2", "11", "0"], [str(now_ms - 120_000), "1", "2", "0.5", "1.5", "10", "0"]]}}
cs = exchange._bybit("BTCUSDT", "1m", 2, None)
check("Bybit ডেটা পার্স ও পুরনো→নতুন সাজানো", cs[0].t < cs[1].t and cs[0].c == 1.5)


def boom(url, timeout=15):
    raise exchange.ExchangeError("HTTP 451")


calls = []


def fake_bybit(sym, tf, lim, end):
    calls.append("bybit")
    return [Candle(1, 1, 1, 1, 1, 1)]


exchange._FETCHERS["binance"] = lambda *a: boom("")
exchange._FETCHERS["bybit"] = fake_bybit
config.EXCHANGES[:] = ["binance", "bybit", "binance_spot"]
exchange._sticky["i"] = 0
res = exchange.get_klines("BTCUSDT", "1m", 5)
check("Binance ব্লক হলে Bybit-এ ফলব্যাক", calls == ["bybit"] and len(res) == 1)
exchange._http_json = orig

# ---------- ৮. ব্যাকটেস্ট ইঞ্জিন (নকল ডেটায়) ----------
start = m5[-1].t - 40 * 86_400_000
bt = backtest_symbol("TESTUSDT", 40, data=full | {}, start=start)
check(f"ব্যাকটেস্ট চলে ({len(bt)}টা ট্রেড)", isinstance(bt, list))
check("ব্যাকটেস্টে প্রতিটা ট্রেডে ফলাফল আছে", all(t["result"] in ("TP", "SL", "EXPIRED") for t in bt))

# ---------- ৯. cron মোড (GitHub Actions-এর জন্য) ----------
import main as botmain

assert found, "নকল ডেটায় সিগন্যাল না পেলে cron টেস্ট চলবে না"


class SnapFeed:
    def get(self, sym, tf):
        if tf not in found_snap:
            raise exchange.ExchangeError("no data")
        return found_snap[tf]


class DeadFeed:
    def get(self, sym, tf):
        raise exchange.ExchangeError("blocked")


sent = []
orig_send, orig_upd = tg.send, tg.get_updates
tg.send = lambda text, chat_id=None: sent.append(text) or True
tg.get_updates = lambda offset=0: []
old_syms = list(config.SYMBOLS)
config.SYMBOLS[:] = ["SOLUSDT"]
state3 = Path(tempfile.mkdtemp()) / "state.json"

botmain.LAST.clear()
rc = botmain.run_cron(feed=SnapFeed(), tracker=Tracker(state3))
check("cron: প্রথম রানে সিগন্যাল + 'চালু হয়েছে' মেসেজ", rc == 0 and len(sent) == 2 and "সিগন্যাল" in sent[0])
t3 = Tracker(state3)
check("cron: সিগন্যাল state.json-এ সেভ হয়", len(t3.active) == 1 and "last_beat" in t3.meta)

botmain.LAST.clear()
n = len(sent)
rc = botmain.run_cron(feed=SnapFeed(), tracker=Tracker(state3))
check("cron: দ্বিতীয় রানে ডুপ্লিকেট সিগন্যাল/হার্টবিট নেই", rc == 0 and len(sent) == n)

botmain.LAST.clear()
state4 = Path(tempfile.mkdtemp()) / "state.json"
rc = botmain.run_cron(feed=DeadFeed(), tracker=Tracker(state4))
check("cron: ডেটা না এলে exit 1 ও সতর্কতা মেসেজ", rc == 1 and any("ডেটা আনা যায়নি" in x for x in sent))
n = len(sent)
botmain.LAST.clear()
botmain.run_cron(feed=DeadFeed(), tracker=Tracker(state4))
check("cron: সতর্কতা ৬ ঘণ্টায় একবারের বেশি নয়", len(sent) == n)

tg.send, tg.get_updates = orig_send, orig_upd
config.SYMBOLS[:] = old_syms

print(f"\nসব {len(OK)}টা টেস্ট পাস ✅")
