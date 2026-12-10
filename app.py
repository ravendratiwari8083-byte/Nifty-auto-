from datetime import datetime
import pytz
import pandas as pd
import yfinance as yf
from flask import Flask, jsonify, render_template

app = Flask(__name__)
IST = pytz.timezone("Asia/Kolkata")


def safe_pct_change(ticker_symbol: str):
    """पिछले 2 दिनों के क्लोज़ से ताज़ा भाव और % बदलाव निकालता है।"""
    try:
        hist = yf.Ticker(ticker_symbol).history(period="5d", interval="1d")
        if hist.empty or len(hist) < 2:
            if not hist.empty:
                last_close = float(hist["Close"].iloc[-1])
                return round(last_close, 2), 0.0
            return None, 0.0
        prev_close = float(hist["Close"].iloc[-2])
        last_close = float(hist["Close"].iloc[-1])
        pct = ((last_close - prev_close) / prev_close) * 100.0
        return round(last_close, 2), round(pct, 2)
    except Exception:
        return None, 0.0


def fetch_first_5min_candle(ticker_symbol: str):
    """आज की 9:15–9:20 AM की पहली 5-मिनट कैंडल और ताज़ा VWAP निकालता है।"""
    try:
        df = yf.Ticker(ticker_symbol).history(period="2d", interval="5m")
        if df.empty:
            return None

        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC").tz_convert(IST)
        else:
            df.index = df.index.tz_convert(IST)

        latest_date = df.index[-1].date()
        today_df = df[df.index.date == latest_date].copy()
        if today_df.empty:
            return None

        first = today_df.iloc[0]
        typical_price = (today_df["High"] + today_df["Low"] + today_df["Close"]) / 3.0
        vol = today_df["Volume"].replace(0, 1)
        vwap_val = float((typical_price * vol).sum() / vol.sum())

        return {
            "date": str(latest_date),
            "time": today_df.index[0].strftime("%H:%M"),
            "open": round(float(first["Open"]), 2),
            "high": round(float(first["High"]), 2),
            "low": round(float(first["Low"]), 2),
            "close": round(float(first["Close"]), 2),
            "vwap": round(vwap_val, 2),
        }
    except Exception:
        return None


def compute_index_signal(candle, strike_step: int, min_range: float, index_name: str):
    if not candle:
        return {
            "signal": "NONE",
            "title": "डेटा प्रतीक्षारत",
            "strike": "--",
            "reason": f"{index_name} में 9:20 AM के बाद पहली 5-मिनट की कैंडल बनते ही सिग्नल दिखेगा।",
        }

    o, h, l, c, vwap = candle["open"], candle["high"], candle["low"], candle["close"], candle["vwap"]
    rng = max(1.0, h - l)
    body_ratio = abs(c - o) / rng
    close_pos = (c - l) / rng
    atm_strike = int(round(c / strike_step) * strike_step)

    if body_ratio < 0.35 or rng < min_range:
        return {
            "signal": "NONE",
            "title": "NO TRADE — रुकें (साइडवेज़)",
            "strike": "एंट्री न लें",
            "reason": f"{index_name} की पहली 5-मिनट कैंडल बहुत छोटी या अनिर्णायक है। अभी ट्रेड न लें।",
        }
    if c > o and c > vwap and close_pos >= 0.65:
        return {
            "signal": "CE",
            "title": "CALL (CE) खरीदें",
            "strike": f"{atm_strike} CE",
            "reason": f"{index_name} कैंडल VWAP ({vwap}) के ऊपर और High के पास बंद हुई है।",
        }
    if c < o and c < vwap and close_pos <= 0.35:
        return {
            "signal": "PE",
            "title": "PUT (PE) खरीदें",
            "strike": f"{atm_strike} PE",
            "reason": f"{index_name} कैंडल VWAP ({vwap}) के नीचे और Low के पास बंद हुई है।",
        }
    return {
        "signal": "NONE",
        "title": "NO TRADE — कन्फ्यूजन ज़ोन",
        "strike": "एंट्री न लें",
        "reason": f"{index_name} में कैंडल और VWAP एक दिशा में नहीं हैं। अगली कैंडल का इंतज़ार करें।",
    }


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/live-data")
def live_data():
    nifty_spot, nifty_pct = safe_pct_change("^NSEI")
    sensex_spot, sensex_pct = safe_pct_change("^BSESN")
    vix_val, _ = safe_pct_change("^INDIAVIX")
    sp500_val, sp500_pct = safe_pct_change("^GSPC")
    nasdaq_val, nasdaq_pct = safe_pct_change("^IXIC")

    us_avg = ((sp500_pct or 0.0) + (nasdaq_pct or 0.0)) / 2.0
    dom_avg = ((nifty_pct or 0.0) + (sensex_pct or 0.0)) / 2.0
    score = int(max(-100, min(100, (us_avg / 1.5) * 45 + (dom_avg * 20))))

    if score >= 15:
        bias_label = "सकारात्मक (Bullish) झुकाव"
    elif score <= -15:
        bias_label = "नकारात्मक (Bearish) झुकाव"
    else:
        bias_label = "मिला-जुला / Flat बाज़ार"

    nifty_candle = fetch_first_5min_candle("^NSEI")
    sensex_candle = fetch_first_5min_candle("^BSESN")

    nifty_sig = compute_index_signal(nifty_candle, strike_step=50, min_range=18.0, index_name="Nifty 50")
    sensex_sig = compute_index_signal(sensex_candle, strike_step=100, min_range=55.0, index_name="Sensex")

    return jsonify(
        {
            "updated_at": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
            "nifty_spot": nifty_spot,
            "nifty_pct": nifty_pct,
            "sensex_spot": sensex_spot,
            "sensex_pct": sensex_pct,
            "vix": vix_val,
            "sp500_pct": sp500_pct,
            "nasdaq_pct": nasdaq_pct,
            "score": score,
            "bias_label": bias_label,
            "nifty": {"lot_size": 65, "candle": nifty_candle, "signal": nifty_sig},
            "sensex": {"lot_size": 20, "candle": sensex_candle, "signal": sensex_sig},
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
