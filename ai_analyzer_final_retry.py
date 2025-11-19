#!/usr/bin/env python3
# ai_analyzer_full_merged.py
# دمج كامل: واجهة مراقبة عربية + FULL payload + حفظ JSON + ضغط ZIP + إرسال لتليجرام
# ملاحظة: ضع مفاتيحك أسفل هذا الملف قبل التشغيل.

import os
import json
import time
import zipfile
import requests
import numpy as np
import pandas as pd
from datetime import datetime, date
from decimal import Decimal
from binance_indicators import compute_indicators

# ------------------------------------------------------------
# === إعدادات المفاتيح (ضع مفاتيحك هنا) ===
# ------------------------------------------------------------
BOT_TOKEN = "8336911944:AAHlNOnCnz_FfgnCWh8wYPKLIrxtGaCtBDI"     # مثال: "8336...."
CHAT_ID = 8120446099                 # مثال: 8120446099  (بصيغة integer)

# إذا أردت أن يستدعي الكود OpenAI للحصول على توصية (اختياري)
# ضع مفتاح sk-proj هنا أو اتركه فارغًا إذا لا تريد استدعاء GPT تلقائيًا
OPENAI_API_KEY = ""  # مثال: "sk-proj-xxxxxxxx..."
OPENAI_MODEL = "gpt-4.1-mini"

# رابط قاعدة الإشارات Firebase
FIREBASE_URL = "https://signalrealtimejson-default-rtdb.asia-southeast1.firebasedatabase.app/signals.json"

# مكان حفظ الملفات الناتجة
OUT_DIR = "analysis_out"
os.makedirs(OUT_DIR, exist_ok=True)

# حدود إرسال تيليجرام (آمنة)
TELEGRAM_LIMIT_MB = 49.0

# ------------------------------------------------------------
# Console Arabic colored logger (B style)
# ------------------------------------------------------------
class C:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    BLUE = "\033[94m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    MAGENTA = "\033[95m"
    RED = "\033[91m"
    CYAN = "\033[96m"

def log_info(msg):  print(f"{C.BLUE}[معلومة]{C.RESET} {msg}")
def log_ok(msg):    print(f"{C.GREEN}[نجح]{C.RESET} {msg}")
def log_warn(msg):  print(f"{C.YELLOW}[تحذير]{C.RESET} {msg}")
def log_step(msg):  print(f"{C.MAGENTA}[خطوة]{C.RESET} {msg}")
def log_err(msg):   print(f"{C.RED}[خطأ]{C.RESET} {msg}")

# ------------------------------------------------------------
# JSON-safe converter (يعالج pandas/numpy/Decimal/Timestamp)
# ------------------------------------------------------------
def make_json_safe(obj):
    """تحويل كائنات pandas/numpy/datetime/decimal إلى JSON-serializable"""
    # None, bool, str
    if obj is None:
        return None
    if isinstance(obj, (bool, str)):
        return obj
    # ints & floats (python or numpy)
    if isinstance(obj, (int, float, np.integer, np.floating, Decimal)):
        try:
            # Decimal -> float
            if isinstance(obj, Decimal):
                return float(obj)
            # numpy scalars
            if isinstance(obj, np.generic):
                return obj.item()
            return obj
        except Exception:
            return float(obj)
    # numpy scalar
    if isinstance(obj, np.generic):
        return obj.item()
    # timestamps / dates
    if isinstance(obj, (pd.Timestamp, datetime, date)):
        try:
            return obj.isoformat()
        except Exception:
            return str(obj)
    # pandas DataFrame -> list of dicts
    if isinstance(obj, pd.DataFrame):
        try:
            return obj.applymap(make_json_safe).to_dict(orient="records")
        except Exception:
            return obj.to_dict(orient="records")
    # dict
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            try:
                out[str(k)] = make_json_safe(v)
            except Exception:
                out[str(k)] = str(v)
        return out
    # list/tuple/set
    if isinstance(obj, (list, tuple, set)):
        return [make_json_safe(v) for v in obj]
    # fallback: try json.dumps
    try:
        json.dumps(obj)
        return obj
    except Exception:
        return str(obj)

# ------------------------------------------------------------
# retry helper (exponential backoff)
# ------------------------------------------------------------
def retry_until_success(fn, description, timeout_seconds=60, base_interval=1.0):
    start = time.time()
    attempt = 0
    while True:
        attempt += 1
        try:
            val = fn()
            if val is None:
                raise RuntimeError("returned None")
            return val
        except Exception as e:
            elapsed = time.time() - start
            log_warn(f"{description} محاولة #{attempt} فشلت: {e}")
            if elapsed >= timeout_seconds:
                log_err(f"{description} انتهت مهلة الانتظار ({timeout_seconds}s).")
                return None
            wait = min(base_interval * (2 ** (attempt - 1)), 10)
            log_info(f"إعادة المحاولة بعد {wait:.1f} ثانية...")
            time.sleep(wait)

# ------------------------------------------------------------
# Telegram helpers
# ------------------------------------------------------------
def send_telegram_message(bot_token, chat_id, text):
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        r = requests.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
        if r.status_code == 200:
            return True
        else:
            log_err(f"فشل إرسال رسالة تلغرام: HTTP {r.status_code} - {r.text}")
            return False
    except Exception as e:
        log_err(f"استثناء عند إرسال رسالة تلغرام: {e}")
        return False

def send_telegram_document(bot_token, chat_id, file_path, caption=None):
    url = f"https://api.telegram.org/bot{bot_token}/sendDocument"
    try:
        with open(file_path, "rb") as fh:
            files = {"document": (os.path.basename(file_path), fh)}
            data = {"chat_id": chat_id}
            if caption:
                data["caption"] = caption
                data["parse_mode"] = "HTML"
            r = requests.post(url, data=data, files=files, timeout=120)
        if r.status_code == 200:
            return True, r.json()
        else:
            return False, {"status_code": r.status_code, "text": r.text}
    except Exception as e:
        return False, {"error": str(e)}

# ------------------------------------------------------------
# Firebase helpers
# ------------------------------------------------------------
def fetch_last_signal_from_firebase():
    r = requests.get(FIREBASE_URL, timeout=10)
    data = r.json()
    if not data:
        return None, None
    items = list(data.items())
    items.sort(key=lambda x: x[0])
    last_key, last_signal = items[-1]
    if "symbol" not in last_signal or "time" not in last_signal:
        return None, None
    return last_key, last_signal

def is_signal_fresh(signal):
    try:
        t = datetime.fromisoformat(signal["time"].replace("Z", "+00:00"))
        return (datetime.utcnow() - t).total_seconds() <= 120
    except Exception:
        return False

# ------------------------------------------------------------
# Binance helpers (data collection)
# ------------------------------------------------------------
def fetch_ohlcv_df(exchange, symbol, timeframe, limit=200):
    data = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(data, columns=["time","open","high","low","close","volume"])
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    df[["open","high","low","close","volume"]] = df[["open","high","low","close","volume"]].astype(float)
    return df

def fetch_orderbook_and_trades(exchange, symbol, depth=200, trades_limit=500):
    ob = exchange.fetch_order_book(symbol, depth)
    trades = exchange.fetch_trades(symbol, limit=trades_limit)
    return ob, trades

def compute_orderbook_metrics(ob):
    bids = ob.get("bids", [])
    asks = ob.get("asks", [])
    bid_size = sum([b[1] for b in bids[:50]])
    ask_size = sum([a[1] for a in asks[:50]])
    imbalance = (bid_size - ask_size) / (bid_size + ask_size + 1e-9)
    top_bid = bids[0][0] if bids else None
    top_ask = asks[0][0] if asks else None
    spread = (top_ask - top_bid) / top_bid if top_bid and top_ask else None
    return {
        "bid_size": bid_size,
        "ask_size": ask_size,
        "imbalance": imbalance,
        "top_bid": top_bid,
        "top_ask": top_ask,
        "spread": spread
    }

# ------------------------------------------------------------
# Build FULL payload (includes recent_trades_raw and orderbook_raw)
# ------------------------------------------------------------
def build_full_payload(exchange, symbol, ohlcv_limit=200, trades_limit=500, ob_depth=200):
    payload = {}
    # ticker
    ticker = exchange.fetch_ticker(symbol)
    payload["symbol"] = symbol
    payload["timestamp"] = datetime.utcnow().isoformat()
    payload["ticker"] = make_json_safe(ticker)

    # OHLCV each timeframe
    timeframes = ("1m","5m","15m","1h","4h","1d")
    ohlcv_map = {}
    for tf in timeframes:
        df = fetch_ohlcv_df(exchange, symbol, tf, limit=ohlcv_limit)
        df2 = df.copy()
        df2["time"] = df2["time"].apply(lambda t: t.isoformat() if not pd.isna(t) else None)
        ohlcv_map[tf] = df2.to_dict(orient="records")
    payload["ohlcv"] = ohlcv_map

    # Indicators full per timeframe (records)
    indicators = {}
    for tf, records in ohlcv_map.items():
        try:
            df_tf = pd.DataFrame(records)
            df_tf[["open","high","low","close","volume"]] = df_tf[["open","high","low","close","volume"]].astype(float)
            ind_df = compute_indicators(df_tf.copy())
            indicators[tf] = make_json_safe(ind_df.to_dict(orient="records"))
        except Exception as e:
            indicators[tf] = {"error": str(e)}
    payload["indicators_full"] = indicators

    # orderbook raw and trades raw
    ob_raw, trades_raw = fetch_orderbook_and_trades(exchange, symbol, depth=ob_depth, trades_limit=trades_limit)
    payload["orderbook_raw"] = make_json_safe(ob_raw)
    payload["trades_raw"] = make_json_safe(trades_raw)

    # summaries
    payload["orderbook_summary"] = compute_orderbook_metrics(payload["orderbook_raw"])
    trades_list = payload["trades_raw"]
    buys = sum(1 for t in trades_list if t.get("side") == "buy")
    sells = sum(1 for t in trades_list if t.get("side") == "sell")
    payload["trades_summary"] = {"total": len(trades_list), "buys": buys, "sells": sells}

    # meta
    payload["meta"] = {"ohlcv_limit": ohlcv_limit, "trades_limit": trades_limit, "ob_depth": ob_depth}
    return make_json_safe(payload)

# ------------------------------------------------------------
# Save JSON and ZIP helpers
# ------------------------------------------------------------
def save_analysis_file(symbol, market_payload, recommendation=None, out_dir=OUT_DIR):
    ts = datetime.utcnow().isoformat().replace(":", "-").split(".")[0]
    name_safe = symbol.replace("/", "_").replace(" ", "_")
    filename = f"analysis_{name_safe}_{ts}.json"
    path = os.path.join(out_dir, filename)
    full = {"symbol": symbol, "analyzed_at": datetime.utcnow().isoformat(), "market_payload": market_payload, "recommendation": recommendation or {}}
    safe = make_json_safe(full)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(safe, f, ensure_ascii=False, indent=2)
    return path

def zip_file(file_path):
    zip_name = f"{file_path}.zip"
    with zipfile.ZipFile(zip_name, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(file_path, arcname=os.path.basename(file_path))
    return zip_name

# ------------------------------------------------------------
# Optional: call OpenAI /v1/responses for recommendation (if key provided)
# ------------------------------------------------------------
def call_openai_for_recommendation(payload):
    if not OPENAI_API_KEY:
        return None
    url = "https://api.openai.com/v1/responses"
    system_prompt = ("You are a professional crypto analyst. Return ONLY valid JSON with fields: "
                     "action (BUY/HOLD/SELL), entry_price (numeric or null), oco:{stop_loss,take_profit}, confidence (0-100), "
                     "rationale (list of strings). No extra text.")
    req = {"model": OPENAI_MODEL, "input": [{"role": "system", "content": system_prompt}, {"role": "user", "content": json.dumps(payload)}], "max_output_tokens": 700, "temperature": 0.0}
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"}
    r = requests.post(url, headers=headers, json=req, timeout=60)
    rj = r.json()
    if "error" in rj:
        log_warn(f"OpenAI returned error: {rj['error']}")
        return None
    # extract output_text or concatenate parts
    text = ""
    if "output_text" in rj and isinstance(rj["output_text"], str):
        text = rj["output_text"]
    elif "output" in rj and isinstance(rj["output"], list):
        parts = []
        for o in rj["output"]:
            if isinstance(o, dict):
                for c in o.get("content", []):
                    if isinstance(c, dict) and "text" in c:
                        parts.append(c["text"])
        text = "\n".join(parts)
    else:
        text = json.dumps(rj)
    text = text.strip()
    try:
        return json.loads(text)
    except Exception as e:
        log_warn("تعذر تحويل رد OpenAI إلى JSON.")
        log_err(str(e))
        return None

# ------------------------------------------------------------
# Main loop - Monitoring + Full pipeline
# ------------------------------------------------------------
def main_loop():
    import ccxt
    ex = ccxt.binance({"enableRateLimit": True})

    last_processed = {}  # symbol -> datetime of last processed

    log_info("بدء مراقبة قاعدة الإشارات... التحقق كل 3 ثوانٍ")
    print("------------------------------------------------------------")

    while True:
        try:
            log_step("جلب آخر إشارة من Firebase...")
            key, sig = fetch_last_signal_from_firebase()
            if not sig:
                log_info("لا توجد إشارات في القاعدة الآن.")
                time.sleep(3)
                continue

            symbol = sig.get("symbol")
            log_info(f"تم العثور على إشارة: {symbol} — وقت الإشارة: {sig.get('time')} — مفتاح: {key}")

            # فحص الحداثة (أقل من دقيقتين)
            if not is_signal_fresh(sig):
                log_warn("الإشارة قديمة (>120s). سيتم تجاهلها.")
                time.sleep(3)
                continue

            # منع التكرار 30 دقيقة
            now = datetime.utcnow()
            if symbol in last_processed:
                elapsed = (now - last_processed[symbol]).total_seconds()
                log_info(f"منذ آخر تحليل لهذه العملة: {int(elapsed)} ثانية")
                if elapsed < 1800:
                    log_warn("العملة تم تحليلها خلال آخر 30 دقيقة — تجاهل.")
                    time.sleep(3)
                    continue

            # خطوة: بناء FULL payload
            log_step("بناء الحزمة الكاملة (OHLCV, indicators, orderbook, trades)...")
            payload = retry_until_success(lambda: build_full_payload(ex, symbol, ohlcv_limit=200, trades_limit=500, ob_depth=200),
                                         "build_full_payload", timeout_seconds=120, base_interval=2.0)
            if payload is None:
                log_err("فشل بناء الحزمة الكاملة ضمن الحدود الزمنية.")
                time.sleep(3)
                continue
            log_ok("تم بناء الحزمة الكاملة بنجاح (JSON-safe).")

            # optional: استدعاء OpenAI اذا مفتاح موجود
            recommendation = None
            if OPENAI_API_KEY:
                log_step("استدعاء OpenAI للحصول على توصية (اختياري)...")
                recommendation = retry_until_success(lambda: call_openai_for_recommendation(payload),
                                                    "openai_call", timeout_seconds=60, base_interval=2.0)
                if recommendation is None:
                    log_warn("لم يتم الحصول على توصية من OpenAI أو فشلت المحاولة.")
                else:
                    log_ok("تم الحصول على توصية من OpenAI.")

            # حفظ الملف
            log_step("حفظ ملف JSON الكامل على القرص...")
            json_path = save_analysis_file(symbol, payload, recommendation=recommendation, out_dir=OUT_DIR)
            log_ok(f"حفظ الملف: {json_path}")

            # ضغط الملف
            log_step("ضغط JSON إلى ZIP...")
            zip_path = zip_file(json_path)
            size_mb = os.path.getsize(zip_path) / (1024 * 1024)
            log_ok(f"تم إنشاء ZIP: {zip_path} ({size_mb:.2f} MB)")

            # إرسال تنبيه نصي أولاً
            notif = (f"📁 تم إنشاء ملف التحليل الكامل للرمز <b>{symbol}</b>\n"
                     f"🗂 الاسم: <code>{os.path.basename(zip_path)}</code>\n"
                     f"📏 الحجم: {size_mb:.2f} MB\n"
                     f"⏱ الوقت: {datetime.utcnow().isoformat()}")
            send_telegram_message(BOT_TOKEN, CHAT_ID, notif)

            # فحص حجم قبل الإرسال للتلجرام
            if size_mb > TELEGRAM_LIMIT_MB:
                log_warn(f"حجم ZIP ({size_mb:.2f}MB) أكبر من حد Telegram ({TELEGRAM_LIMIT_MB}MB). لن يتم الإرسال عبر البوت.")
                send_telegram_message(BOT_TOKEN, CHAT_ID, f"⚠️ الملف كبير جدًا للإرسال عبر Telegram ({size_mb:.2f}MB). محفوظ محليًا في: <code>{json_path}</code>")
                last_processed[symbol] = datetime.utcnow()
                time.sleep(3)
                continue

            # إرسال الملف المضغوط كوثيقة
            log_step("إرسال ZIP إلى Telegram كبـ Document...")
            ok, info = send_telegram_document(BOT_TOKEN, CHAT_ID, zip_path, caption=f"Full analysis for {symbol} — {datetime.utcnow().isoformat()}")
            if ok:
                log_ok("تم إرسال الملف المضغوط إلى Telegram بنجاح.")
            else:
                log_err(f"فشل إرسال الملف إلى Telegram: {info}")
                send_telegram_message(BOT_TOKEN, CHAT_ID, f"❌ فشل إرسال الملف. تم حفظه محليًا: <code>{json_path}</code>")

            # تسجيل آخر تحليل
            last_processed[symbol] = datetime.utcnow()

        except Exception as e:
            log_err(f"خطأ غير متوقع في الحلقة: {e}")

        log_info("انتهت دورة الفحص — الانتظار 3 ثوانٍ...")
        time.sleep(3)

# ------------------------------------------------------------
# Run
# ------------------------------------------------------------
if __name__ == "__main__":
    main_loop()