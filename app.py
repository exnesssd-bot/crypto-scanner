# ===============================================================
#                app.py — نسخة نظيفة جداً للتاب
# ===============================================================

import threading
import time
import json
import csv
import os
from datetime import datetime
from flask import Flask
import ccxt

# استيراد التحليل (RSI/RSL مطابق لبينانس)
from analysis_module import analyze_symbol, allow_symbol


# ===== ألوان =====
RESET   = "\033[0m"
RED     = "\033[31m"
GREEN   = "\033[32m"
YELLOW  = "\033[33m"
BLUE    = "\033[34m"
MAGENTA = "\033[35m"
CYAN    = "\033[36m"


def log(msg, color=RESET):
    now = datetime.now().strftime("%H:%M:%S")
    print(f"{color}[{now}] {msg}{RESET}", flush=True)


# ===== ملفات =====
HISTORY_FILE = "signals_history.csv"
CURRENT_FILE = "signals_current.json"

UPDATE_INTERVAL = 30
SHOW_LIMIT = 30
MAX_WORKERS = 8


exchange = ccxt.binance({'enableRateLimit': True})
markets_cache = None
signals = []
signals_lock = threading.Lock()
scan_meta = {"cycle": 0, "last": "لم يبدأ"}

app = Flask(__name__)


# ===== CSV =====
def ensure_history_header():
    if not os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "w", newline='', encoding="utf-8") as f:
            csv.writer(f).writerow(
                ["الوقت", "الرمز", "السعر", "RSI", "RSL", "الحالة"]
            )


def save_history(row):
    with open(HISTORY_FILE, "a", newline='', encoding="utf-8") as f:
        csv.writer(f).writerow(row)


# ===== فلترة أسواق Spot / USDT =====
def load_spot_usdt_symbols(markets):
    syms = []
    for sym, m in markets.items():

        if not sym.endswith("/USDT"):
            continue

        if m.get("active") is False:
            continue

        if m.get("type") not in (None, "spot"):
            continue

        info = m.get("info", {})
        if info.get("contractType") or info.get("isFutures"):
            continue

        syms.append(sym)

    return sorted(syms)


# ===== شريط تقدم احترافي بدون مشاكل في موبايلك =====
def progress_bar(scanned, total):
    pct = int((scanned / total) * 100)
    bar_len = 30
    filled = int(bar_len * pct / 100)
    bar = "#" * filled + "-" * (bar_len - filled)

    print(
        f"\rالتقدم: {scanned}/{total} ({pct}%)  [{bar}]",
        end="",
        flush=True
    )


# ===============================================================
#                L O O P  الأساسي
# ===============================================================
def scanner_loop():
    global markets_cache, signals

    ensure_history_header()

    # اتصال بينانس
    log("جاري الاتصال ببينانس…", YELLOW)
    try:
        exchange.load_time_difference()
        log("تم الاتصال ببينانس.", GREEN)
    except Exception as e:
        log(f"فشل الاتصال ببينانس: {e}", RED)

    # تحميل الأسواق
    log("جاري تحميل الأسواق…", YELLOW)
    try:
        markets_cache = exchange.load_markets()
        log(f"تم تحميل {len(markets_cache)} سوق.", GREEN)
    except Exception as e:
        log(f"خطأ تحميل الأسواق: {e}", RED)
        return

    # استخراج USDT Spot فقط
    symbols = load_spot_usdt_symbols(markets_cache)
    total = len(symbols)

    log(f"عدد العملات الكلية (USDT Spot): {total}", CYAN)

    # ================= LOOP =================
    while True:
        scanned = 0
        found = []

        print()  # سطر جديد

        progress_bar(0, total)

        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as exe:
            futures = {exe.submit(analyze_symbol, exchange, s): s for s in symbols}

            for future in concurrent.futures.as_completed(futures):
                sym = futures[future]

                try:
                    result = future.result()
                except Exception as e:
                    print(f"\n{RED}خطأ أثناء تحليل {sym}: {e}{RESET}")
                    scanned += 1
                    progress_bar(scanned, total)
                    continue

                if result:
                    found.append(result)

                    arrow = "↑↑" if result["rsl"] > result["rsl_prev"] else "→"
                    now = datetime.now().strftime("%H:%M:%S")

                    print(
                        f"\n{MAGENTA}[{now}] إشارة جديدة: {result['symbol']}  "
                        f"RSI={result['rsi']}  RSL={result['rsl']}  {arrow}{RESET}",
                        flush=True
                    )

                scanned += 1
                progress_bar(scanned, total)

        print()  # نهاية الشريط

        # ترتيب الإشارات
        found_sorted = sorted(found, key=lambda x: x["rsl"], reverse=True)[:SHOW_LIMIT]

        # عرض الإشارات المكتشفة دائماً (حتى لو صفر)
        print(f"\n{YELLOW}الإشارات المكتشفة حالياً ({len(found_sorted)}):{RESET}")
        if found_sorted:
            for i, sig in enumerate(found_sorted, 1):
                print(f"{i} - {sig['symbol']}  RSI={sig['rsi']}  RSL={sig['rsl']}")
        else:
            print(RED + "لا توجد إشارات حالياً." + RESET)

        print(YELLOW + "-" * 40 + RESET)

        # حفظ JSON & CSV
        with signals_lock:
            signals = found_sorted.copy()
            with open(CURRENT_FILE, "w", encoding="utf-8") as f:
                json.dump(found_sorted, f, ensure_ascii=False, indent=2)

        for sig in found_sorted:
            save_history([
                datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                sig["symbol"],
                sig["price"],
                sig["rsi"],
                sig["rsl"],
                sig["condition"]
            ])

        scan_meta["cycle"] += 1
        scan_meta["last"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        time.sleep(UPDATE_INTERVAL)


# ===============================================================
#                        API
# ===============================================================
@app.route("/")
def index():
    with signals_lock:
        return {
            "cycle": scan_meta["cycle"],
            "last": scan_meta["last"],
            "count": len(signals),
            "signals": signals,
        }


# ===============================================================
#                  تشغيل الخادم
# ===============================================================
if __name__ == "__main__":
    log("تشغيل الخادم…", YELLOW)

    # تشغيل ماسح الإشارات
    t1 = threading.Thread(target=scanner_loop, daemon=True)
    t1.start()

    # تشغيل نظام التداول الآلي
    try:
        from trade_watcher import start_trade_watcher
        t2 = threading.Thread(target=start_trade_watcher, daemon=True)
        t2.start()
        log("تم تشغيل نظام التداول.", GREEN)
    except Exception as e:
        log(f"خطأ في تشغيل نظام التداول: {e}", RED)

    # تشغيل API
    app.run(host="0.0.0.0", port=5000, debug=False)