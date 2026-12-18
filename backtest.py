"""Backtest GOLD AI V2 (ICT FVG): يرسل النتيجة لتيليگرام، بدون أوامر حقيقية."""
import os
import time
from datetime import datetime, timedelta, timezone

import requests
import bot

MONTHS = int(os.environ.get("BACKTEST_MONTHS", "6"))
WARMUP = 250


def fetch(interval, months, limit=5000):
    start_needed = datetime.now(timezone.utc) - timedelta(days=months * 31 + 30)
    rows, end_date = {}, None
    for _ in range(15):
        params = {"symbol": "XAU/USD", "interval": interval, "outputsize": limit,
                  "timezone": "UTC", "apikey": bot.API_KEY}
        if end_date:
            params["end_date"] = end_date
        for attempt in range(4):
            js = requests.get("https://api.twelvedata.com/time_series",
                              params=params, timeout=60).json()
            if "values" in js:
                break
            msg = str(js.get("message", js))
            if "credit" in msg.lower() or js.get("code") == 429:
                print("حد API؛ انتظار دقيقة...")
                time.sleep(65)
                continue
            raise RuntimeError(msg)
        else:
            raise RuntimeError("تعذر تحميل البيانات بعد إعادة المحاولة")
        vals = js["values"]
        for v in vals:
            rows[v["datetime"]] = v
        oldest = vals[-1]["datetime"]
        oldest_dt = datetime.fromisoformat(oldest).replace(tzinfo=timezone.utc)
        print(f"{interval}: {len(rows)} شمعة، الأقدم {oldest}")
        if len(vals) < limit or oldest_dt <= start_needed:
            break
        end_date = oldest
        time.sleep(8)
    out, now = [], datetime.now(timezone.utc)
    delta = timedelta(minutes=15) if interval == "15min" else timedelta(hours=1)
    for key in sorted(rows):
        v = rows[key]
        dt = datetime.fromisoformat(key).replace(tzinfo=timezone.utc)
        close_time = dt + delta
        if close_time <= now:
            out.append((close_time, float(v["high"]), float(v["low"]),
                        float(v["close"]), float(v["open"])))
    return out


def main():
    m15 = fetch("15min", MONTHS)
    h1 = fetch("1h", MONTHS + 2)
    if len(m15) < WARMUP + 20 or len(h1) < 220:
        raise RuntimeError("البيانات التاريخية غير كافية")
    bot.H1_DATA = h1
    trades, opened = [], None
    for i in range(WARMUP, len(m15)-1):
        candle = m15[i]
        end, high, low, close, op = candle
        if opened:
            sign, entry, sl, tp, entry_hour = opened
            hit_sl = low <= sl if sign == 1 else high >= sl
            hit_tp = high >= tp if sign == 1 else low <= tp
            if hit_sl or hit_tp:
                # افتراض محافظ إذا لمس SL وTP داخل الشمعة نفسها
                exit_price = sl if hit_sl else tp
                pnl = bot.trade_net(entry, exit_price, sign, hit_sl, entry_hour)
                trades.append((end, pnl, sign))
                opened = None
            continue
        sig, reason, info = bot.signal(m15[max(0, i - 999):i + 1])  # نفس نافذة البوت الحي
        if not sig:
            continue
        entry = m15[i+1][4]  # تنفيذ عند افتتاح الشمعة التالية
        # نحافظ على مسافة الوقف/الهدف المحددة من إشارة الإغلاق مع تحريكهما مع سعر الدخول
        risk = abs(sig["price"] - sig["sl"])
        sl = entry - sig["sign"] * risk
        tp = entry + sig["sign"] * bot.RR_TARGET * risk
        opened = (sig["sign"], entry, sl, tp, m15[i+1][0].hour)

    pnls = [x[1] for x in trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x <= 0]
    equity = peak = max_dd = 0.0
    gross_win = gross_loss = 0.0
    for value in pnls:
        equity += value
        peak = max(peak, equity)
        max_dd = max(max_dd, peak-equity)
        if value > 0:
            gross_win += value
        else:
            gross_loss += abs(value)
    n = len(pnls)
    first, last = m15[WARMUP][0], m15[-1][0]
    pf = gross_win/gross_loss if gross_loss else float("inf") if gross_win else 0
    avg = sum(pnls)/n if n else 0
    weeks = max((last-first).total_seconds()/604800, 1)
    lines = [
        "GOLD AI V2 — ICT FVG / XAUUSD M15 + H1",
        f"الفترة: {first:%Y-%m-%d} إلى {last:%Y-%m-%d}",
        f"الصفقات المغلقة: {n} | المعدل الأسبوعي: {n/weeks:.2f}",
        f"الرابحة: {len(wins)} ({len(wins)/n*100 if n else 0:.1f}%) | الخاسرة: {len(losses)}",
        f"الصافي للوت {bot.LOT}: {sum(pnls):+.2f}$ | متوسط الصفقة: {avg:+.2f}$",
        f"Profit Factor: {pf:.2f} | Max Drawdown: {max_dd:.2f}$",
        f"Long: {sum(t[2]==1 for t in trades)} | Short: {sum(t[2]==-1 for t in trades)}",
        f"التكاليف المفترضة: spread={bot.SPREAD}$, slippage={bot.SLIPPAGE}$, commission={bot.COMMISSION_PER_LOT}/lot",
    ]
    if opened:
        sign, entry, sl, tp, hour = opened
        lines.append("صفقة مفتوحة بنهاية الاختبار: مستبعدة من الصافي")
    text = "\n".join(lines)
    print(text)
    bot.send(text)


if __name__ == "__main__":
    main()
