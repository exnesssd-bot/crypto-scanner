import json
import time
import ccxt
import requests
from datetime import datetime, timedelta
import os
import traceback  # مهم جداً للـ Debug


# ================================
# مفاتيح API للتداول الحقيقي
# ================================
API_KEY = "MO8VR3zOYTiDgrinIWHP96uJVixBWXa4NTaAVvFNMo1tIOJuKRAnT9kPWI3soLqq"
API_SECRET = "WJUK2jNcaO1Jc8oryZZfAgYWBgzgMWvWdIUSaKuIuRjNoG457ORB3UugbXwveUBj"

exchange = ccxt.binance({
    "apiKey": API_KEY,
    "secret": API_SECRET,
    "enableRateLimit": True,
})

exchange.options["warnOnFetchOpenOrdersWithoutSymbol"] = False


# ================================
# إعدادات Telegram Monitor
# ================================
TELEGRAM_TOKEN = "8336911944:AAHlNOnCnz_FfgnCWh8wYPKLIrxtGaCtBDI"
CHAT_ID = "8120446099"


def notify(msg):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {"chat_id": CHAT_ID, "text": msg}
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print("خطأ إرسال Telegram:", e)


def notify_error(title, error):
    tb = traceback.format_exc()
    notify(
        f"⚠️ **ERROR — {title}**\n"
        f"{error}\n\n"
        f"Traceback:\n{tb}"
    )


# ================================
# ملفات التداول
# ================================
SIGNAL_FILE = "signal_realtime.json"
TRADE_LOG = "executed_trades.json"


def load_trade_log():
    try:
        if not os.path.exists(TRADE_LOG):
            return {}
        with open(TRADE_LOG, "r") as f:
            return json.load(f)
    except Exception:
        notify_error("تحميل سجل التداول", "تعذر قراءة TRADE_LOG")
        return {}


def save_trade_log(log):
    try:
        with open(TRADE_LOG, "w") as f:
            json.dump(log, f, indent=2)
    except Exception:
        notify_error("حفظ سجل التداول", "تعذر حفظ TRADE_LOG")


# ============================================================
# تنفيذ أمر BUY مع precision صحيح
# ============================================================
def place_market_buy(symbol, amount_usdt=10):
    try:
        ticker = exchange.fetch_ticker(symbol)
        price = float(ticker["last"])

        raw_qty = amount_usdt / price

        try:
            qty = float(exchange.amount_to_precision(symbol, raw_qty))
        except:
            qty = float(f"{raw_qty:.8f}")

        order = exchange.create_market_buy_order(symbol, qty)

        notify(
            f"💰 تم تنفيذ BUY\n"
            f"العملة: {symbol}\n"
            f"السعر: {price}\n"
            f"الكمية: {qty}"
        )

        return order, qty

    except Exception as e:
        notify_error("BUY ERROR", e)
        return None, None


# ============================================================
# أمر OCO — مع Precision محسّن + تأخير + حماية
# ============================================================
def place_oco_sell(symbol, qty, take_profit, stop_loss):
    try:
        # منع OCO إذا كانت الكمية صغيرة جداً
        if qty < 0.00001:
            notify("🚫 الكمية صغيرة جداً — لن يتم وضع OCO ، يرجى رفع مبلغ الشراء.")
            return None

        # تأخير ضروري للسماح بوصول الرصيد إلى Binance
        time.sleep(1.5)

        try:
            qty = float(exchange.amount_to_precision(symbol, qty))
            take_profit = float(exchange.price_to_precision(symbol, take_profit))
            stop_loss = float(exchange.price_to_precision(symbol, stop_loss))
        except:
            qty = float(f"{qty:.8f}")
            take_profit = float(f"{take_profit:.8f}")
            stop_loss = float(f"{stop_loss:.8f}")

        params = {
            "symbol": symbol.replace("/", ""),
            "side": "SELL",
            "quantity": qty,
            "price": str(take_profit),
            "stopPrice": str(stop_loss),
            "stopLimitPrice": str(stop_loss),
            "stopLimitTimeInForce": "GTC"
        }

        order = exchange.private_post_order_oco(params)

        notify(
            f"📌 OCO مضاف بنجاح\n"
            f"TP: {take_profit}\n"
            f"SL: {stop_loss}"
        )

        return order

    except Exception as e:
        notify_error("OCO ERROR", e)
        return None


# ============================================================
# مراقبة الإشارات وتنفيذ التداول
# ============================================================
def watch_signals():
    notify("🚀 تم تشغيل نظام التداول — Debug Mode مفعل")

    trade_log = load_trade_log()
    last_signal_cache = None

    while True:
        try:
            time.sleep(1)

            if not os.path.exists(SIGNAL_FILE):
                continue

            with open(SIGNAL_FILE, "r") as f:
                sig = json.load(f)

            if sig == last_signal_cache:
                continue

            last_signal_cache = sig

            symbol = sig["symbol"]
            price = float(sig["price"])
            signal_time = datetime.strptime(sig["time"], "%Y-%m-%d %H:%M:%S")

            if datetime.now() - signal_time > timedelta(minutes=2):
                notify(f"⏳ إشارة قديمة {symbol} — تم تجاهلها")
                continue

            if price > 1:
                notify(f"❌ تجاهل {symbol} — السعر > 1$")
                continue

            today = datetime.utcnow().strftime("%Y-%m-%d")
            if symbol in trade_log and trade_log[symbol] == today:
                notify(f"🚫 {symbol} تم التداول عليها اليوم — تجاهل")
                continue

            # =====================================================
            # فحص وجود صفقة مفتوحة
            # =====================================================
            try:
                open_orders = exchange.fetch_open_orders()
                if open_orders and len(open_orders) > 0:
                    notify("⛔ يوجد صفقة مفتوحة — لن يتم فتح صفقة جديدة حتى تغلق الصفقة الحالية.")
                    continue
            except Exception as e:
                notify_error("CHECK_OPEN_POSITIONS", e)
                continue

            notify(f"📡 بدء تنفيذ صفقة {symbol}")

            order, qty = place_market_buy(symbol)
            if not order:
                continue

            take_profit = price * 1.02
            stop_loss = price * 0.98

            oco = place_oco_sell(symbol, qty, take_profit, stop_loss)
            if not oco:
                continue

            trade_log[symbol] = today
            save_trade_log(trade_log)

            notify(f"✅ صفقة {symbol} اكتملت — OCO فعال")

        except Exception as e:
            notify_error("LOOP ERROR", e)
            continue


def start_trade_watcher():
    notify("⚡ تشغيل start_trade_watcher()")
    watch_signals()


if __name__ == "__main__":
    start_trade_watcher()