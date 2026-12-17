import os
from datetime import datetime, timedelta, timezone

import requests

# ساعات التداول بتوقيت UTC: None = 24 ساعة، أو مثلاً (7, 17) للندن ونيويورك فقط
TRADE_HOURS = None

API_KEY = os.environ["TWELVE_KEY"]
TG_TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT"]


def send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text},
        timeout=30,
    )
    r.raise_for_status()


def candles():
    data = requests.get(
        "https://api.twelvedata.com/time_series",
        params={"symbol": "XAU/USD", "interval": "15min", "outputsize": 1000,
                "timezone": "UTC", "apikey": API_KEY},
        timeout=30,
    ).json()
    if "values" not in data:
        raise SystemExit(data.get("message", "no data"))
    now = datetime.now(timezone.utc)
    out = []
    for v in reversed(data["values"]):  # oldest first
        start = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
        end = start + timedelta(minutes=15)
        if end <= now:  # closed candles only
            out.append((end, float(v["high"]), float(v["low"]), float(v["close"])))
    return out


def ema(values, n):
    k, e = 2 / (n + 1), values[0]
    for x in values[1:]:
        e = x * k + e * (1 - k)
    return e


def rsi(closes, n=14):
    diffs = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(d, 0) for d in diffs[:n]) / n
    loss = sum(max(-d, 0) for d in diffs[:n]) / n
    for d in diffs[n:]:
        gain = (gain * (n - 1) + max(d, 0)) / n
        loss = (loss * (n - 1) + max(-d, 0)) / n
    return 100 if loss == 0 else 100 - 100 / (1 + gain / loss)


def atr(c, n=14):
    tr = [max(h - l, abs(h - p[3]), abs(l - p[3]))
          for p, (_, h, l, _) in zip(c, c[1:])]
    a = sum(tr[:n]) / n
    for x in tr[n:]:
        a = (a * (n - 1) + x) / n
    return a


def adx(c, n=14):
    tr, up, down = [], [], []
    for p, q in zip(c, c[1:]):
        u, d = q[1] - p[1], p[2] - q[2]
        up.append(u if u > d and u > 0 else 0)
        down.append(d if d > u and d > 0 else 0)
        tr.append(max(q[1] - q[2], abs(q[1] - p[3]), abs(q[2] - p[3])))
    t, u, d = sum(tr[:n]), sum(up[:n]), sum(down[:n])
    dx = []
    for i in range(n, len(tr)):
        t = t - t / n + tr[i]
        u = u - u / n + up[i]
        d = d - d / n + down[i]
        dx.append(100 * abs(u - d) / (u + d) if u + d else 0)
    a = sum(dx[:n]) / n
    for x in dx[n:]:
        a = (a * (n - 1) + x) / n
    return a


def send_chart(c, levels=()):
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    closes = [x[3] for x in c]
    idx = range(len(c) - 90, len(c))
    fig, ax = plt.subplots(figsize=(7, 8))
    for k, i in enumerate(idx):
        o, cl = closes[i - 1], closes[i]
        col = "green" if cl >= o else "red"
        ax.vlines(k, c[i][2], c[i][1], color=col, lw=0.8)
        ax.vlines(k, min(o, cl), max(o, cl), color=col, lw=4)
    for n, col in ((50, "orange"), (200, "blue")):
        ax.plot([ema(closes[:i + 1], n) for i in idx], color=col, label=f"EMA {n}")
    for name, value, col in levels:
        ax.axhline(value, color=col, ls="--", lw=1)
        ax.text(0, value, f"{name} {value:.2f}", color=col, va="bottom")
    ax.set_title(f"XAUUSD M15   RSI {rsi(closes):.0f}   ADX {adx(c):.0f}")
    ax.legend()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
        data={"chat_id": CHAT_ID},
        files={"photo": ("chart.png", buf.getvalue())},
        timeout=60,
    ).raise_for_status()


def main():
    # يشتغل يدوياً: رسالة تجربة حتى تتأكد من الإشعارات
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send("✅ البوت شغال والإشعارات توصل")

    c = candles()
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send_chart(c)  # صورة تجربة
    end, _, _, price = c[-1]
    if datetime.now(timezone.utc) - end >= timedelta(minutes=15):
        return  # السوق مسدود أو الشمعة قديمة

    closes = [x[3] for x in c]
    trend = ema(closes, 50)
    # فلتر 1: ساعات التداول (معطّل افتراضياً = 24 ساعة)
    if TRADE_HOURS and not TRADE_HOURS[0] <= end.hour < TRADE_HOURS[1]:
        return
    # فلتر 2: تجاهل الشموع العنيفة (أخبار غالباً)
    if c[-1][1] - c[-1][2] > 3 * atr(c[:-1]):
        return

    # فلتر 4: لا إشارة إذا السوق عرضي
    strength = adx(c)
    if strength < 25:
        return

    big_trend = ema(closes, 200)  # فلتر 3: الاتجاه الأكبر
    now_rsi, prev_rsi = rsi(closes), rsi(closes[:-1])

    # بيع: اتجاه نازل وانتهى الارتداد. شراء: العكس
    if price < trend < big_trend and prev_rsi >= 50 > now_rsi:
        side, sign = "بيع SELL", -1
    elif price > trend > big_trend and prev_rsi <= 50 < now_rsi:
        side, sign = "شراء BUY", 1
    else:
        return

    a = atr(c)
    send(f"📢 XAU/USD {side}\n"
         f"الدخول: {price:.2f}\n"
         f"SL: {price - sign * 1.5 * a:.2f}\n"
         f"TP: {price + sign * 3 * a:.2f}\n"
         f"ADX: {strength:.0f}\n"
         f"⚠️ التداول فيه مخاطرة، التزم بإدارة رأس المال")

    if __name__ == "__main__":  # حتى الاختبار ما يدز صور
        send_chart(c, (("ENTRY", price, "black"),
                       ("SL", price - sign * 1.5 * a, "red"),
                       ("TP", price + sign * 3 * a, "green")))


if __name__ == "__main__":
    main()
