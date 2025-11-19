# ===============================================================
#  binance_indicators.py — نسخة مكتملة (تشمل get_klines)
# ===============================================================

import pandas as pd
import numpy as np
import ccxt


# ============================================
#  MOVING AVERAGES
# ============================================

def sma(series, length):
    return series.rolling(length).mean()


def ema(series, length):
    alpha = 2 / (length + 1)
    return series.ewm(alpha=alpha, adjust=False).mean()


def rma(series, length):
    alpha = 1 / length
    return series.ewm(alpha=alpha, adjust=False).mean()


# ============================================
#  INDICATORS (MATCH BINANCE)
# ============================================

def rsi(close, length=14):
    delta = close.diff()

    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)

    avg_gain = rma(gain, length)
    avg_loss = rma(loss, length)

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def rsl(close, length=27):
    base = rma(close, length)
    return close / base


def macd(close, fast=12, slow=26, signal=9):
    ema_fast = ema(close, fast)
    ema_slow = ema(close, slow)
    line = ema_fast - ema_slow
    signal_line = ema(line, signal)
    hist = line - signal_line
    return line, signal_line, hist


def atr(high, low, close, length=14):
    cp = close.shift(1)

    tr1 = high - low
    tr2 = (high - cp).abs()
    tr3 = (low - cp).abs()

    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return rma(tr, length)


def roc(close, length=12):
    return (close / close.shift(length)) - 1


def adx(high, low, close, length=14):
    df = pd.DataFrame({"high": high, "low": low, "close": close})

    df["pdm"] = np.where(
        (df["high"] - df["high"].shift(1)) > (df["low"].shift(1) - df["low"]),
        df["high"] - df["high"].shift(1),
        0,
    )

    df["mdm"] = np.where(
        (df["low"].shift(1) - df["low"]) > (df["high"] - df["high"].shift(1)),
        df["low"].shift(1) - df["low"],
        0,
    )

    tr = atr(df["high"], df["low"], df["close"], length)

    pdi = 100 * (rma(df["pdm"], length) / tr)
    mdi = 100 * (rma(df["mdm"], length) / tr)

    dx = (abs(pdi - mdi) / (pdi + mdi)) * 100
    return rma(dx, length)


def vwap(high, low, close, volume):
    typical = (high + low + close) / 3
    cum_vol = volume.cumsum()
    cum_vol_price = (typical * volume).cumsum()
    return cum_vol_price / cum_vol


# ============================================
#  GET KLINES (ccxt) — بدون أخطاء
# ============================================

def get_klines(exchange, symbol, timeframe="5m", limit=200):
    """
    يرجع DataFrame مطابق لبينانس:
    time, open, high, low, close, volume
    """

    data = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)

    df = pd.DataFrame(
        data,
        columns=["time", "open", "high", "low", "close", "volume"]
    )

    df["time"] = pd.to_datetime(df["time"], unit="ms")

    return df


# ============================================
#  MASTER (bundle indicators)
# ============================================

def compute_indicators(df):
    df = df.copy()

    df["rsi"] = rsi(df["close"])
    df["rsl"] = rsl(df["close"])

    line, sig, hist = macd(df["close"])
    df["macd"] = line
    df["signal"] = sig
    df["hist"] = hist

    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["ema200"] = ema(df["close"], 200)

    df["atr"] = atr(df["high"], df["low"], df["close"])
    df["roc"] = roc(df["close"])
    df["adx"] = adx(df["high"], df["low"], df["close"])
    df["vwap"] = vwap(df["high"], df["low"], df["close"], df["volume"])

    return df