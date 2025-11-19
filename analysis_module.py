import os
import json
import requests
from datetime import datetime
from binance_indicators import get_klines, compute_indicators


# =======================================================
# إعدادات TELEGRAM BOT
# =======================================================

TELEGRAM_TOKEN = "8435995544:AAF3emZbgB7S7ZKOqJOVA3QRCz_9tcTSvF0"
CHAT_ID = 8120446099


# -------------------------------------------------------
# دالة إرسال رسالة مع زر + إرسال رمز العملة للنسخ
# -------------------------------------------------------

def send_telegram_message_with_button(text, symbol):

    binance_link = "https://app.binance.com"

    reply_markup = {
        "inline_keyboard": [
            [{"text": "فتح Binance", "url": binance_link}]
        ]
    }

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    payload_main = {"chat_id": CHAT_ID, "text": text, "reply_markup": reply_markup}

    try:
        requests.post(url, json=payload_main, timeout=3)
    except:
        pass

    payload_symbol = {"chat_id": CHAT_ID, "text": symbol}

    try:
        requests.post(url, json=payload_symbol, timeout=3)
    except:
        pass



# =======================================================
# السماح برموز USDT فقط
# =======================================================

def allow_symbol(symbol):
    return symbol.endswith("/USDT")



# =======================================================
# الدالة الأساسية لتحليل العملة
# =======================================================

def analyze_symbol(exchange, symbol):

    # تحميل بيانات 5m
    df = get_klines(exchange, symbol, "5m", 120)
    if df is None:
        return None

    df = compute_indicators(df)
    if df is None or len(df) < 3:
        return None

    # آخر 3 شموع
    last  = df.iloc[-1]
    prev  = df.iloc[-2]
    prev2 = df.iloc[-3]

    rsi_now   = last["rsi"]
    rsi_prev  = prev["rsi"]
    rsi_prev2 = prev2["rsi"]

    close_now = last["close"]
    ema20 = last["ema20"]
    ema50 = last["ema50"]
    ema200 = last["ema200"]

    vol_now = last["volume"]
    avg_vol = df["volume"].rolling(20).mean().iloc[-1]

    # ---------------------------------------------------
    # المتغيرات الإضافية المطلوبة لشروط EARLY SIGNAL
    # ---------------------------------------------------

    # 1) سعر قبل 15 دقيقة
    try:
        price_15m = df.iloc[-4]["close"]
    except:
        return None

    # 2) بيانات اليوم (open / close)
    try:
        df_day = get_klines(exchange, symbol, "1d", 2)
        open_today  = df_day.iloc[-1]["open"]
        close_today = df_day.iloc[-1]["close"]
    except:
        open_today = close_today = None
        return None

    # 3) بيانات فريم 1h
    try:
        df_h1 = get_klines(exchange, symbol, "1h", 50)
        df_h1 = compute_indicators(df_h1)
        rsi_1h_value   = df_h1.iloc[-1]["rsi"]
        ema50_1h_value = df_h1.iloc[-1]["ema50"]
    except:
        rsi_1h_value = None
        ema50_1h_value = None

    # 4) EMA50 للشمعتين السابقتين
    prev_ema50  = prev.get("ema50", prev["close"])
    prev2_ema50 = prev2.get("ema50", prev2["close"])

    # ==========================================================
    # EARLY SIGNAL — شروط الإشارة
    # ==========================================================

    def early_signal_conditions(
        close_now, ema50, ema200, rsi_now, vol_now,
        prev, prev2, prev_ema50, prev2_ema50,
        avg_vol, price_15m, close_today, open_today,
        rsi_1h_value, ema50_1h_value
    ):

        cond_today_not_down = close_today >= open_today * 0.998

        cond_trend_1h_ok = (
            (rsi_1h_value is None or rsi_1h_value > 48) or
            (ema50_1h_value is None or close_now > ema50_1h_value * 0.998)
        )

        movement_up = (close_now - price_15m) / price_15m
        cond_recent_move = movement_up >= 0.0015

        cond_break_ema50 = close_now > ema50

        ema50_tolerance = 1.003

        prev_under = (
            prev["close"] < prev_ema50 * ema50_tolerance and
            prev["open"]  < prev_ema50 * ema50_tolerance
        )
        prev2_under = (
            prev2["close"] < prev2_ema50 * ema50_tolerance and
            prev2["open"]  < prev2_ema50 * ema50_tolerance
        )
        cond_first_break = prev_under and prev2_under

        cond_rsi_early = 55 <= rsi_now <= 65

        if avg_vol is None or avg_vol == 0:
            cond_volume_early = True
        else:
            cond_volume_early = vol_now > avg_vol * 1.03

        count_up = 0
        if close_now > prev["close"]: count_up += 1
        if prev["close"] > prev2["close"]: count_up += 1
        if close_now > prev2["close"]: count_up += 1

        cond_3candles = count_up >= 2

        if ema200 is None or close_now == 0:
            cond_no_ema200_block = True
        else:
            ema200_distance = abs(ema200 - close_now) / close_now
            cond_no_ema200_block = not (ema200 > close_now and ema200_distance < 0.01)

        early_signal = all([
            cond_today_not_down,
            cond_trend_1h_ok,
            cond_recent_move,
            cond_break_ema50,
            cond_first_break,
            cond_rsi_early,
            cond_volume_early,
            cond_3candles,
            cond_no_ema200_block
        ])

        return early_signal

    # تشغيل الشروط
    if not early_signal_conditions(
        close_now, ema50, ema200, rsi_now, vol_now,
        prev, prev2, prev_ema50, prev2_ema50,
        avg_vol, price_15m, close_today, open_today,
        rsi_1h_value, ema50_1h_value
    ):
        return None

    # ---------------------------------------------------
    # تجهيز بيانات الإشارة
    # ---------------------------------------------------

    signal_data = {
        "symbol": symbol,
        "price": round(close_now, 4),
        "rsi": round(rsi_now, 2),
        "rsl": round(last["rsl"], 4),
        "rsl_prev": round(prev["rsl"], 4),
        "volume": int(vol_now),
        "condition": "Strong Signal",
        "arrow": "↑↑",
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    # ---------------------------------------------------
    # منع إرسال نفس الإشارة مرتين
    # ---------------------------------------------------

    if os.path.exists("signal_realtime.json"):
        try:
            with open("signal_realtime.json", "r", encoding="utf-8") as f:
                last_signal = json.load(f)

            if (
                last_signal.get("symbol") == signal_data["symbol"] and
                last_signal.get("rsl") == signal_data["rsl"] and
                last_signal.get("price") == signal_data["price"]
            ):
                return None
        except:
            pass

    # ---------------------------------------------------
    # إرسال الإشارة إلى Telegram
    # ---------------------------------------------------

    message = (
        "🚀 إشارة جديدة تم اكتشافها:\n\n"
        f"العملة: {signal_data['symbol']}\n"
        f"السعر الحالي: {signal_data['price']}\n\n"
        f"المؤشرات:\n"
        f"• RSI: {signal_data['rsi']}\n"
        f"• RSL: {signal_data['rsl']}\n\n"
        f"الحجم: {signal_data['volume']}\n"
        f"الوقت: {signal_data['time']}\n\n"
        f"انسخ رمز العملة:\n{signal_data['symbol']}\n\n"
        f"اضغط الزر بالأسفل لفتح تطبيق Binance."
    )

    send_telegram_message_with_button(message, signal_data["symbol"])

    # ---------------------------------------------------
    # تحديث آخر إشارة
    # ---------------------------------------------------

    with open("signal_realtime.json", "w", encoding="utf-8") as f:
        json.dump(signal_data, f, ensure_ascii=False, indent=2)

    return signal_data