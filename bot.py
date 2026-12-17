import os
from datetime import datetime, timedelta, timezone

import requests

# ساعات التداول بتوقيت UTC: None = 24 ساعة، أو مثلاً (7, 17) للندن ونيويورك فقط
TRADE_HOURS = None

# كم شمعة نرجع نفحصها (3 = آخر 45 دقيقة) حتى ما تضيع إشارة إذا GitHub تأخر
LOOKBACK = 3
# إذا الإشارة أقدم من هذي الدقائق نكتب بالرسالة إنها متأخرة
LATE_AFTER = 10
# ملف يحفظ وقت آخر إشارة انرسلت حتى ما تنرسل مرتين
USE_STATE = True
# يرسل مع كل شمعة تتسكر سبب عدم وجود صفقة (بدون صوت إشعار). خليه False لإيقافه
REPORT_NO_TRADE = True
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_signal.txt")

API_KEY = os.environ["TWELVE_KEY"]
TG_TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT"]


def send(text, silent=False):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text, "disable_notification": silent},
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


def signal(c):
    """يفحص آخر شمعة بالقائمة c. يرجع (الإشارة أو None، السبب، المعلومات)."""
    end, _, _, price = c[-1]
    closes = [x[3] for x in c]
    trend = ema(closes, 50)
    big_trend = ema(closes, 200)  # فلتر 3: الاتجاه الأكبر
    now_rsi, prev_rsi = rsi(closes), rsi(closes[:-1])
    strength = adx(c)
    info = {"end": end, "price": price, "adx": strength, "rsi": now_rsi,
            "ema50": trend, "ema200": big_trend}

    # فلتر 1: ساعات التداول (معطّل افتراضياً = 24 ساعة)
    if TRADE_HOURS and not TRADE_HOURS[0] <= end.hour < TRADE_HOURS[1]:
        return None, "خارج ساعات التداول المسموحة", info
    # فلتر 2: تجاهل الشموع العنيفة (أخبار غالباً)
    if c[-1][1] - c[-1][2] > 3 * atr(c[:-1]):
        return None, "شمعة عنيفة (غالباً خبر)، تجاهلناها", info
    # فلتر 4: لا إشارة إذا السوق عرضي
    if strength < 25:
        return None, f"السوق عرضي (ADX {strength:.0f} أقل من 25)", info

    # بيع: اتجاه نازل وانتهى الارتداد. شراء: العكس
    if price < trend < big_trend:
        if prev_rsi >= 50 > now_rsi:
            side, sign = "بيع SELL", -1
        else:
            return None, f"الاتجاه نازل بس RSI ما قطع 50 لتحت (RSI {now_rsi:.0f})", info
    elif price > trend > big_trend:
        if prev_rsi <= 50 < now_rsi:
            side, sign = "شراء BUY", 1
        else:
            return None, f"الاتجاه طالع بس RSI ما قطع 50 لفوق (RSI {now_rsi:.0f})", info
    else:
        return None, "الاتجاه مو واضح (السعر والمتوسطات EMA 50 و200 متداخلة)", info

    a = atr(c)
    return {"end": end, "side": side, "sign": sign, "price": price,
            "strength": strength,
            "sl": price - sign * 1.5 * a, "tp": price + sign * 3 * a}, "", info


def load_last():
    try:
        with open(STATE_FILE) as f:
            return datetime.fromisoformat(f.read().strip())
    except (OSError, ValueError):
        return None


def save_last(end):
    with open(STATE_FILE, "w") as f:
        f.write(end.isoformat())


def main():
    # يشتغل يدوياً: رسالة تجربة حتى تتأكد من الإشعارات
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send("✅ البوت شغال والإشعارات توصل")

    c = candles()
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send_chart(c)  # صورة تجربة

    now = datetime.now(timezone.utc)
    last = load_last() if USE_STATE else None
    current = c[-1][3]
    sent_any = False

    # نفحص آخر LOOKBACK شموع (من الأقدم للأحدث) حتى ما تضيع إشارة إذا تأخر التشغيل
    for k in range(LOOKBACK - 1, -1, -1):
        sub = c[:len(c) - k]
        end = sub[-1][0]
        if now - end >= timedelta(minutes=15 * LOOKBACK):
            continue  # السوق مسدود أو الشمعة قديمة
        if last and end <= last:
            continue  # انرسلت سابقاً
        sig, _, _ = signal(sub)
        if not sig:
            continue

        late = int((now - end).total_seconds() // 60)
        text = (f"📢 XAU/USD {sig['side']}\n"
                f"الدخول: {sig['price']:.2f}\n"
                f"SL: {sig['sl']:.2f}\n"
                f"TP: {sig['tp']:.2f}\n"
                f"ADX: {sig['strength']:.0f}\n")
        if late >= LATE_AFTER:
            # إذا السعر وصل SL أو TP أثناء التأخير ما نرسل
            hit = (current <= sig["sl"] or current >= sig["tp"]) if sig["sign"] == 1 \
                else (current >= sig["sl"] or current <= sig["tp"])
            if hit:
                if USE_STATE:
                    save_last(end)
                continue
            text += f"⏱ إشارة متأخرة {late} دقيقة، السعر الحالي: {current:.2f}\n"
        text += "⚠️ التداول فيه مخاطرة، التزم بإدارة رأس المال"

        send(text)
        sent_any = True
        if USE_STATE:
            save_last(end)

        if __name__ == "__main__":  # حتى الاختبار ما يدز صور
            send_chart(c, (("ENTRY", sig["price"], "black"),
                           ("SL", sig["sl"], "red"),
                           ("TP", sig["tp"], "green")))

    # ما صارت صفقة: نخبرك ليش (إشعار صامت) عن آخر شمعة تسكرت
    if REPORT_NO_TRADE and not sent_any:
        end = c[-1][0]
        if now - end < timedelta(minutes=15):  # السوق مفتوح والشمعة طازجة
            _, reason, i = signal(c)
            send(f"🕒 شمعة {end:%H:%M} UTC: ما كو صفقة\n"
                 f"السبب: {reason}\n"
                 f"السعر {i['price']:.2f} | RSI {i['rsi']:.0f} | ADX {i['adx']:.0f}",
                 silent=True)


if __name__ == "__main__":
    main()
