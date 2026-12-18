import json
import math
import os
from datetime import datetime, timedelta, timezone

import requests

# ساعات التداول بتوقيت UTC: None = 24 ساعة، أو مثلاً (7, 17) للندن ونيويورك فقط
TRADE_HOURS = None
# --- إعدادات الاستراتيجية (compare.py يختبر تغييرها قبل ما نعتمد أي تعديل) ---
# GOLD AI V2: ICT Fair Value Gap
SL_ATR = 1.5
RR_TARGET = 2.0
FVG_LOOKBACK = 80
SWEEP_LOOKBACK = 10
H1_EMA_FAST = 50
H1_EMA_SLOW = 200
VIOLENT_ATR = 3.0       # شمعة مداها أكبر من هذا × ATR تعتبر عنيفة وتتجاهل
BLOCK_HOURS = ()        # ساعات (UTC) نمنع فيها الإشارات، مثلاً (21, 22, 23)
# --- مميزات جديدة (تنختبر بـ backtest_pro.py قبل ما نعتمدها) ---
FIRST_RETEST_ONLY = False  # الفجوة تنحسب فقط إذا ما انلمست قبل (أول رجعة)
MIN_FVG_ATR = 0.0          # أقل حجم للفجوة × ATR (يتجاهل الفجوات الصغيرة)
MIN_ADX = 0                # أقل ADX (0 = بدون فلتر)
SL_BUFFER_ATR = 0.15       # زيادة الوقف خلف الفجوة × ATR
# --- نظام التقييم من 100 (كل شرط 20 نقطة) ---
SCORE_MODE = False          # False = كل الشروط مطلوبة (الطريقة القديمة)
MIN_SCORE = 80              # أقل تقييم لإرسال الإشارة
SCORE_REQUIRE_TREND = False # True = اتجاه H1 إلزامي حتى لو التقييم عالي
BOS_LOOKBACK = 10           # كسر آخر قمة/قاع بهالعدد من الشموع
FVG_STRONG_ATR = 0.3        # الفجوة "قوية" إذا حجمها >= هذا × ATR
BIG_TREND_FILTER = False  # يشترط السعر يكون مع EMA 800 (تقريباً EMA 200 على H1)

# كم شمعة نرجع نفحصها (3 = آخر 45 دقيقة) حتى ما تضيع إشارة إذا GitHub تأخر
LOOKBACK = 3
# إذا الإشارة أقدم من هذي الدقائق نكتب بالرسالة إنها متأخرة
LATE_AFTER = 10
# ملف يحفظ وقت آخر إشارة انرسلت حتى ما تنرسل مرتين
USE_STATE = True
# يرسل مع كل شمعة تتسكر سبب عدم وجود صفقة (بدون صوت إشعار). خليه False لإيقافه
REPORT_NO_TRADE = True
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_signal.txt")
# سجل الصفقات (متابعة الهدف والوقف + الملخصات)
TRADES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trades.json")
# صفقة وحدة مفتوحة بنفس الوقت (مثل الباكتست): ما ترسل إشارة جديدة قبل ما تنتهي الحالية
ONE_AT_A_TIME = True
# صورة الشارت تنرسل مع تقرير "ما كو صفقة" بس لما نكون قريبين من إشارة
# (السعر داخل FVG واتجاه H1 يوافقه بس التأكيد ما اكتمل)، وبحد أدنى هذي الدقائق بين صورة وصورة
NEAR_CHART_EVERY = 60
# --- تكاليف التنفيذ (تُخصم من نتيجة كل صفقة بالباكتست وبمتابعة الصفقات) ---
# السبريد بالدولار. عدله حسب وسيطك بعد ما تقيسه
SPREAD = 0.30
# سبريد إضافي حسب الساعة (UTC): افتراض لأن السبريد يتسع وقت الرول أوفر، عدله بعد ما تقيس
SPREAD_HOUR_EXTRA = {21: 0.30, 22: 0.30, 23: 0.30}
# انزلاق سعري بالدولار على الدخول وعلى الوقف (افتراض، عدله حسب تجربتك)
SLIPPAGE = 0.10
# عمولة الوسيط لكل لوت بالدولار (0 إذا حسابك بدون عمولة)
COMMISSION_PER_LOT = 0.0
# حجم لوت الاختبار وحجم العقد (غالباً 100 أونصة للذهب، تأكد من وسيطك)
LOT = 0.01
CONTRACT_SIZE = 100
# --- إدارة المخاطر: اللوت المقترح مع كل إشارة ---
ACCOUNT_BALANCE = 1000  # رصيد حسابك بالدولار، عدله
RISK_PCT = 0.25         # نسبة المخاطرة من الرصيد لكل صفقة
# ملخص اليوم يطلع بعد هذي الساعة بتوقيت العراق
SUMMARY_HOUR = 23
IQ = timezone(timedelta(hours=3))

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
            out.append((end, float(v["high"]), float(v["low"]), float(v["close"]), float(v["open"])))
    return out



def h1_candles():
    """يجلب شموع H1 المغلقة فقط لفلتر الاتجاه."""
    js = requests.get(
        "https://api.twelvedata.com/time_series",
        params={"symbol": "XAU/USD", "interval": "1h", "outputsize": 500,
                "timezone": "UTC", "apikey": API_KEY},
        timeout=30,
    ).json()
    if "values" not in js:
        raise RuntimeError("تعذر جلب H1: " + str(js.get("message", js)))
    now, out = datetime.now(timezone.utc), []
    for v in reversed(js["values"]):
        start = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
        end = start + timedelta(hours=1)
        if end <= now:
            out.append((end, float(v["high"]), float(v["low"]),
                        float(v["close"]), float(v["open"])))
    if len(out) < 220:
        raise RuntimeError(f"بيانات H1 غير كافية لـ EMA200: {len(out)} شمعة")
    return out


H1_DATA = []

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
          for p, (_, h, l, *_) in zip(c, c[1:])]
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
        o, cl = c[i][4], closes[i]
        col = "green" if cl >= o else "red"
        ax.vlines(k, c[i][2], c[i][1], color=col, lw=0.8)
        ax.vlines(k, min(o, cl), max(o, cl), color=col, lw=4)
    for n, col in ((50, "orange"), (200, "blue")):
        ax.plot([ema(closes[:i + 1], n) for i in idx], color=col, label=f"EMA {n}")
    for name, value, col in levels:
        ax.axhline(value, color=col, ls="--", lw=1)
        ax.text(0, value, f"{name} {value:.2f}", color=col, va="bottom")
    ticks = list(range(0, 90, 15))
    ax.set_xticks(ticks)
    ax.set_xticklabels([c[idx[k]][0].strftime("%d/%m\n%H:%M") for k in ticks], fontsize=8)
    ax.set_xlabel("UTC (candle close)")
    ax.set_title(f"XAUUSD M15   RSI {rsi(closes):.0f}   ADX {adx(c):.0f}   (Twelve Data)")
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


def indicators(c):
    """FVG ثلاث شموع + إعادة اختبار لاحقة + sweep + اتجاه H1."""
    if len(c) < 220:
        raise ValueError("نحتاج 220 شمعة M15 على الأقل")
    end, high, low, price, open_price = c[-1]
    highs, lows = [x[1] for x in c], [x[2] for x in c]
    h1_closes = [x[3] for x in H1_DATA if x[0] <= end][-500:]
    if len(h1_closes) < H1_EMA_SLOW:
        trend, e50, e200 = "unknown", float("nan"), float("nan")
    else:
        e50, e200 = ema(h1_closes, H1_EMA_FAST), ema(h1_closes, H1_EMA_SLOW)
        trend = "bull" if e50 > e200 else "bear" if e50 < e200 else "flat"

    prev_low = min(lows[-SWEEP_LOOKBACK-1:-1])
    prev_high = max(highs[-SWEEP_LOOKBACK-1:-1])
    bull_sweep = low < prev_low and price > prev_low
    bear_sweep = high > prev_high and price < prev_high

    # المنطقة لا تُنشأ إلا من شمعة ثالثة مغلقة، ولا نسمح بلمسها في شمعة تكوينها.
    zone = None
    first = max(2, len(c) - FVG_LOOKBACK)
    a14 = atr(c)

    def usable(zl, zh, j):
        if zh - zl < MIN_FVG_ATR * a14:
            return False
        if FIRST_RETEST_ONLY:  # انلمست بين التكوين واليوم؟
            return not any(lows[k] <= zh and highs[k] >= zl
                           for k in range(j + 1, len(c) - 1))
        return True

    for j in range(first, len(c)-1):
        if lows[j] > highs[j-2]:  # Bullish FVG
            zl, zh = highs[j-2], lows[j]
            if low <= zh and high >= zl and usable(zl, zh, j):
                zone = (zl, zh, "bull", j)
        if highs[j] < lows[j-2]:  # Bearish FVG
            zl, zh = highs[j], lows[j-2]
            if low <= zh and high >= zl and usable(zl, zh, j):
                zone = (zl, zh, "bear", j)

    bos_bull = price > max(highs[-BOS_LOOKBACK-1:-1])
    bos_bear = price < min(lows[-BOS_LOOKBACK-1:-1])
    fvg_strong = bool(zone) and (zone[1] - zone[0]) >= FVG_STRONG_ATR * a14
    closes = [x[3] for x in c]
    return {"end": end, "price": price, "open": open_price,
            "bos_bull": bos_bull, "bos_bear": bos_bear, "fvg_strong": fvg_strong,
            "high": high, "low": low, "atr": atr(c),
            "rsi": rsi(closes), "adx": adx(c),
            "h1_trend": trend, "h1_ema50": e50, "h1_ema200": e200,
            "bull_sweep": bull_sweep, "bear_sweep": bear_sweep,
            "zone": zone, "range": high-low}


def decide(ind):
    end, price = ind["end"], ind["price"]
    info = {"end": end, "price": price, "h1_trend": ind["h1_trend"],
            "fvg": ind["zone"], "rsi": ind["rsi"], "adx": ind["adx"],
            "near": False}
    if TRADE_HOURS and not TRADE_HOURS[0] <= end.hour < TRADE_HOURS[1]:
        return None, "خارج ساعات التداول", info
    if end.hour in BLOCK_HOURS:
        return None, "ساعة محجوبة بسبب السبريد", info
    if ind["range"] > VIOLENT_ATR * ind["atr"]:
        return None, "شمعة عنيفة؛ تم تجاهلها", info
    if ind["adx"] < MIN_ADX:
        return None, "ADX ضعيف (السوق عرضي)", info
    z = ind["zone"]
    if not z:
        return None, "لا يوجد FVG حديث تمّت إعادة اختباره", info
    zl, zh, direction, formed = z
    mid = (zl + zh) / 2
    # قريب من إشارة: السعر داخل FVG واتجاه H1 يوافقه (ناقص التأكيد فقط)
    info["near"] = ind["h1_trend"] == direction
    score, parts = 0, {}
    if SCORE_MODE:
        bull = direction == "bull"
        parts = {
            "اتجاه H1": ind["h1_trend"] == direction,
            "FVG قوية": ind["fvg_strong"],
            "سحب سيولة": ind["bull_sweep"] if bull else ind["bear_sweep"],
            "كسر هيكل": ind["bos_bull"] if bull else ind["bos_bear"],
            "شمعة تأكيد": (price > ind["open"] and price > mid) if bull
                          else (price < ind["open"] and price < mid),
        }
        score = 20 * sum(parts.values())
        info["score"] = score
        if score < MIN_SCORE:
            return None, f"التقييم {score}/100 أقل من {MIN_SCORE}", info
        if SCORE_REQUIRE_TREND and not parts["اتجاه H1"]:
            return None, "اتجاه H1 لا يوافق (إلزامي)", info
        sign, side = (1, "شراء BUY") if bull else (-1, "بيع SELL")
        sl = (min(zl, ind["low"]) - SL_BUFFER_ATR * ind["atr"]) if bull else \
             (max(zh, ind["high"]) + SL_BUFFER_ATR * ind["atr"])
    elif direction == "bull":
        if ind["h1_trend"] != "bull":
            return None, "FVG شراء لكن اتجاه H1 غير صاعد", info
        if not (price > ind["open"] and price > mid and ind["bull_sweep"]):
            return None, "لم يكتمل تأكيد الشراء أو سحب السيولة", info
        sign, side = 1, "شراء BUY"
        sl = min(zl, ind["low"]) - SL_BUFFER_ATR * ind["atr"]
    else:  # bear (الطريقة القديمة)
        if ind["h1_trend"] != "bear":
            return None, "FVG بيع لكن اتجاه H1 غير هابط", info
        if not (price < ind["open"] and price < mid and ind["bear_sweep"]):
            return None, "لم يكتمل تأكيد البيع أو سحب السيولة", info
        sign, side = -1, "بيع SELL"
        sl = max(zh, ind["high"]) + SL_BUFFER_ATR * ind["atr"]
    distance = abs(price-sl)
    if distance <= 0:
        return None, "مسافة الوقف غير صالحة", info
    tp = price + sign * RR_TARGET * distance
    return {"end": end, "side": side, "sign": sign, "price": price,
            "sl": sl, "tp": tp, "strength": ind["adx"],
            "score": score, "parts": parts,
            "fvg_low": zl, "fvg_high": zh}, "", info


def signal(c):
    return decide(indicators(c))


def load_last():
    try:
        with open(STATE_FILE) as f:
            return datetime.fromisoformat(f.read().strip())
    except (OSError, ValueError):
        return None


def save_last(end):
    with open(STATE_FILE, "w") as f:
        f.write(end.isoformat())


def trade_net(entry, exit_price, sign, hit_sl, hour):
    """صافي نتيجة الصفقة بالدولار لـ LOT بعد السبريد والانزلاق والعمولة."""
    cost = SPREAD + SPREAD_HOUR_EXTRA.get(hour, 0) + SLIPPAGE + (SLIPPAGE if hit_sl else 0)
    return ((exit_price - entry) * sign - cost) * CONTRACT_SIZE * LOT - COMMISSION_PER_LOT * LOT


def lot_text(sl_distance):
    """سطر اللوت المقترح حسب المخاطرة من الرصيد."""
    risk = ACCOUNT_BALANCE * RISK_PCT / 100
    lot = math.floor(risk / (sl_distance * CONTRACT_SIZE) * 100) / 100
    if lot >= 0.01:
        return f"اللوت المقترح (مخاطرة {RISK_PCT}% من {ACCOUNT_BALANCE:.0f}$): {lot:.2f}"
    actual = sl_distance * CONTRACT_SIZE * 0.01
    return (f"اللوت: 0.01 (أقل حد). المخاطرة الفعلية {actual:.1f}$ "
            f"= {actual / ACCOUNT_BALANCE * 100:.2f}% من رصيدك (المطلوب {RISK_PCT}%)")


def load_book():
    try:
        with open(TRADES_FILE, encoding="utf-8") as f:
            book = json.load(f)
    except (OSError, ValueError):
        book = {}
    book.setdefault("trades", [])
    return book


def save_book(book):
    with open(TRADES_FILE, "w", encoding="utf-8") as f:
        json.dump(book, f, ensure_ascii=False, indent=1)


def track_trades(book, c):
    """يتابع الصفقات المفتوحة: إذا الشموع الجديدة لمست الهدف أو الوقف يرسل النتيجة."""
    for t in book["trades"]:
        if t["status"] != "open":
            continue
        opened = datetime.fromisoformat(t["opened"])
        sign = t["sign"]
        for end, high, low, *_ in c:
            if end <= opened:
                continue
            hit_sl = low <= t["sl"] if sign == 1 else high >= t["sl"]
            hit_tp = high >= t["tp"] if sign == 1 else low <= t["tp"]
            if not (hit_sl or hit_tp):
                continue
            # إذا الاثنين بنفس الشمعة نحسبها خسارة (مثل الباكتست)
            exit_price = t["sl"] if hit_sl else t["tp"]
            t["status"] = "sl" if hit_sl else "tp"
            t["closed"] = end.isoformat()
            t["pnl"] = round(trade_net(t["entry"], exit_price, sign, hit_sl, opened.hour), 2)
            title = "❌ الوقف انضرب" if hit_sl else "✅ الهدف تحقق"
            word = "الخسارة" if hit_sl else "الربح"
            send(f"{title}\n"
                 f"XAU/USD {t['side']} | الدخول {t['entry']:.2f}\n"
                 f"{word}: {t['pnl']:+.2f}$ (لوت 0.01 بعد السبريد والانزلاق)\n"
                 f"وقت الإغلاق: {end:%H:%M} UTC")
            break
        else:
            if datetime.now(timezone.utc) - opened > timedelta(days=7):
                t["status"] = "expired"  # قديمة جداً، ما نتابعها


def stats(trades):
    done = [t for t in trades if t["status"] in ("tp", "sl")]
    wins = sum(t["status"] == "tp" for t in done)
    net = sum(t["pnl"] for t in done)
    return len(done), wins, net


def send_summaries(book, now):
    """ملخص يومي (وأسبوعي يوم الجمعة) بعد الساعة SUMMARY_HOUR بتوقيت العراق."""
    local = now.astimezone(IQ)
    if local.hour < SUMMARY_HOUR or local.weekday() > 4:  # الأحد والسبت السوق مسدود
        return
    day = local.date().isoformat()
    if book.get("last_daily") == day:
        return
    book["last_daily"] = day

    def closed_in(pred):
        return [t for t in book["trades"]
                if t["status"] in ("tp", "sl")
                and pred(datetime.fromisoformat(t["closed"]).astimezone(IQ))]

    open_n = sum(t["status"] == "open" for t in book["trades"])
    today = closed_in(lambda d: d.date() == local.date())
    if today or open_n:
        n, w, net = stats(today)
        send(f"📊 ملخص اليوم {day}\n"
             f"الصفقات المغلقة: {n} | رابحة {w} | خاسرة {n - w}\n"
             f"الصافي (لوت 0.01): {net:+.2f}$\n"
             f"صفقات مفتوحة: {open_n}", silent=True)

    if local.weekday() == 4:  # الجمعة
        iso = local.isocalendar()
        week_key = f"{iso[0]}-W{iso[1]}"
        if book.get("last_weekly") != week_key:
            book["last_weekly"] = week_key
            week = closed_in(lambda d: d.isocalendar()[:2] == iso[:2])
            n, w, net = stats(week)
            tn, tw, tnet = stats(book["trades"])
            rate = f"{w / n * 100:.0f}%" if n else "-"
            trate = f"{tw / tn * 100:.0f}%" if tn else "-"
            send(f"📅 ملخص الأسبوع\n"
                 f"الصفقات: {n} | رابحة {w} | خاسرة {n - w} | نسبة الربح {rate}\n"
                 f"الصافي (لوت 0.01): {net:+.2f}$\n"
                 f"━━━━━━━━\n"
                 f"الإجمالي منذ البداية: {tn} صفقة | نسبة الربح {trate} | الصافي {tnet:+.2f}$")


def main():
    # تشغيل تجريبي (من زر Run workflow): رسالة وصورة حتى تتأكد من الإشعارات
    if os.environ.get("TEST_RUN") == "true":
        send("✅ البوت شغال والإشعارات توصل")

    global H1_DATA
    H1_DATA = h1_candles()
    c = candles()
    if os.environ.get("TEST_RUN") == "true":
        send_chart(c)  # صورة تجربة

    now = datetime.now(timezone.utc)
    last = load_last() if USE_STATE else None
    current = c[-1][3]
    sent_any = False
    book = load_book() if USE_STATE else {"trades": []}
    if USE_STATE:
        track_trades(book, c)
        save_book(book)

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
        if USE_STATE and ONE_AT_A_TIME and any(t["status"] == "open" for t in book["trades"]):
            save_last(end)  # فيه صفقة مفتوحة، نتجاهل الإشارة
            continue

        late = int((now - end).total_seconds() // 60)
        d_sl, d_tp = abs(sig["price"] - sig["sl"]), abs(sig["tp"] - sig["price"])
        text = (f"📢 XAU/USD {sig['side']}\n"
                f"الدخول: {sig['price']:.2f}\n"
                f"SL: {sig['sl']:.2f}\n"
                f"TP: {sig['tp']:.2f}\n"
                f"ADX: {sig['strength']:.0f}\n"
                + (f"التقييم: {sig['score']}/100 (" + "، ".join(
                    ("✅ " if v else "❌ ") + k for k, v in sig["parts"].items())
                    + ")\n" if SCORE_MODE else "")
                +
                f"المسافة: وقف {d_sl:.2f}$ | هدف {d_tp:.2f}$\n"
                f"{lot_text(d_sl)}\n"
                f"ℹ️ طبّق المسافات على سعر وسيطك وقت الدخول\n")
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
            book["trades"].append({
                "side": "BUY" if sig["sign"] == 1 else "SELL", "sign": sig["sign"],
                "entry": round(sig["price"], 2), "sl": round(sig["sl"], 2),
                "tp": round(sig["tp"], 2), "opened": end.isoformat(),
                "status": "open", "closed": None, "pnl": None})
            save_book(book)

        if __name__ == "__main__":  # حتى الاختبار ما يدز صور
            send_chart(c, (("ENTRY", sig["price"], "black"),
                           ("SL", sig["sl"], "red"),
                           ("TP", sig["tp"], "green")))

    # ما صارت صفقة: نخبرك ليش (إشعار صامت) عن آخر شمعة تسكرت
    if REPORT_NO_TRADE and not sent_any:
        end = c[-1][0]
        if now - end < timedelta(minutes=15):  # السوق مفتوح والشمعة طازجة
            _, reason, i = signal(c)
            reason = reason or "ظهرت إشارة بس ما انرسلت (فيه صفقة مفتوحة أو السعر تجاوزها)"
            open_n = sum(t["status"] == "open" for t in book["trades"])
            send(f"🕒 شمعة {end:%H:%M} UTC: ما كو صفقة\n"
                 f"السبب: {reason}\n"
                 f"السعر {i['price']:.2f} | RSI {i['rsi']:.0f} | ADX {i['adx']:.0f}"
                 + (f"\n📌 صفقات مفتوحة: {open_n}" if open_n else "")
                 + ("\n👀 قريب من إشارة" if i.get("near") else ""),
                 silent=True)
            # صورة الشارت فقط إذا قريبين من إشارة (وبدون تكرار قبل NEAR_CHART_EVERY دقيقة)
            if i.get("near") and USE_STATE:
                last_chart = book.get("last_chart")
                if not last_chart or now - datetime.fromisoformat(last_chart) >= timedelta(minutes=NEAR_CHART_EVERY):
                    send_chart(c)
                    book["last_chart"] = now.isoformat()

    if USE_STATE:
        send_summaries(book, now)
        save_book(book)


if __name__ == "__main__":
    main()
