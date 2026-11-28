"""সব সেটিংস এখানে। চাইলে .env ফাইল বা এনভায়রনমেন্ট ভেরিয়েবল দিয়ে বদলানো যায়।"""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _load_env():
    f = BASE / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def _num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


# ---------- টেলিগ্রাম ----------
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ---------- কয়েন (USDT পারপেচুয়াল) ----------
SYMBOLS = [
    s.strip().upper()
    for s in os.environ.get(
        "SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT,DOGEUSDT,HBARUSDT,UNIUSDT,APTUSDT"
    ).split(",")
    if s.strip()
]

# ---------- অ্যাকাউন্ট ও রিস্ক ----------
ACCOUNT_USD = _num("ACCOUNT_USD", 10000)   # অ্যাকাউন্ট সাইজ
MARGIN_PCT = _num("MARGIN_PCT", 2)         # প্রতি ট্রেডে অ্যাকাউন্টের % মার্জিন
LEVERAGE = _num("LEVERAGE", 5)             # সবসময় 5x
FEE_PCT = _num("FEE_PCT", 0.05)            # প্রতি দিকে টেকার ফি % (আনুমানিক)

# ---------- SL / TP নিয়ম (দাম কত % নড়লে) ----------
DEFAULT_SL_PCT = _num("DEFAULT_SL_PCT", 3)  # ডিফল্ট SL
DEFAULT_TP_PCT = _num("DEFAULT_TP_PCT", 3)  # ডিফল্ট TP
MAX_SL_PCT = _num("MAX_SL_PCT", 5)          # স্ট্রাকচার দেখে SL সর্বোচ্চ এত % পর্যন্ত যাবে
MAX_TP_PCT = _num("MAX_TP_PCT", 8)          # TP সর্বোচ্চ এত % পর্যন্ত যাবে
MIN_RR = _num("MIN_RR", 1.0)                # কমপক্ষে এই Risk:Reward না হলে সিগন্যাল নয়
MIN_STRUCT_SL_PCT = 0.8                     # এর চেয়ে কাছের সাপোর্টকে SL-এর ভিত্তি ধরা হয় না
MIN_TARGET_PCT = 1.0                        # এর চেয়ে কাছের রেজিস্ট্যান্সকে টার্গেট ধরা হয় না

# ---------- সিগন্যাল ফিল্টার ----------
MIN_SCORE = _num("MIN_SCORE", 70)           # 100-এর মধ্যে কমপক্ষে কত স্কোর
SCORE_LEAD = 10                             # উল্টো দিকের চেয়ে কমপক্ষে এতটা এগিয়ে থাকতে হবে
COOLDOWN_HOURS = _num("COOLDOWN_HOURS", 4)  # একই কয়েন+দিকে আবার সিগন্যালের আগে বিরতি
MAX_ACTIVE = int(_num("MAX_ACTIVE", 5))     # একসাথে সর্বোচ্চ কয়টা সিগন্যাল চালু
SIGNAL_MAX_HOURS = _num("SIGNAL_MAX_HOURS", 24)  # এত ঘণ্টায় SL/TP না ছুঁলে EXPIRED
ENTRY_ZONE_PCT = 0.15                       # এন্ট্রি জোন ± এত %
ENTRY_VALID_MIN = 15                        # সিগন্যাল কত মিনিট ভ্যালিড

# ---------- রান ----------
SCAN_INTERVAL_SEC = int(_num("SCAN_INTERVAL_SEC", 60))
HEARTBEAT_HOURS = _num("HEARTBEAT_HOURS", 12)   # বট বেঁচে আছে জানাতে প্রতি এত ঘণ্টায় মেসেজ (0 = বন্ধ)
# ডেটা সোর্সের ক্রম: আগেরটা ব্যর্থ হলে পরেরটা চেষ্টা করবে
EXCHANGES = [
    x.strip()
    for x in os.environ.get("EXCHANGES", "binance,bybit,binance_spot").split(",")
    if x.strip()
]
