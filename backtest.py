import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

os.environ.pop("TEST_RUN", None)  # بدون رسالة التجربة
import bot

bot.LOOKBACK = 1      # الباكتست يفحص كل شمعة بوقتها
bot.USE_STATE = False  # بدون ملف حالة
bot.REPORT_NO_TRADE = False  # بدون تقارير "ما كو صفقة"

# كم شهر نختبر (غيّره أو حط BACKTEST_MONTHS بالـ workflow)
MONTHS = int(os.environ.get("BACKTEST_MONTHS", "12"))

report = bot.send
real_datetime = bot.datetime


def fetch_history(months):
    """يسحب شموع M15 على دفعات (5000 بكل طلب) ويرجعها بنفس شكل bot.candles()."""
    need_start = datetime.now(timezone.utc) - timedelta(days=months * 31 + 15)  # +15 يوم تسخين للمؤشرات
    rows, end_date = {}, None
    for _ in range(15):
        params = {"symbol": "XAU/USD", "interval": "15min", "outputsize": 5000,
                  "timezone": "UTC", "apikey": bot.API_KEY}
        if end_date:
            params["end_date"] = end_date
        for _try in range(4):
            js = requests.get("https://api.twelvedata.com/time_series", params=params, timeout=60).json()
            if "values" in js:
                break
            msg = str(js.get("message", js))
            if "credit" in msg.lower() or js.get("code") == 429:
                print("حد الطلبات، ننتظر دقيقة...")
                time.sleep(65)
                continue
            raise SystemExit(msg)
        else:
            raise SystemExit("ما قدرنا نسحب البيانات (حد الطلبات)")
        vals = js["values"]
        for v in vals:
            rows[v["datetime"]] = v  # نفس الشمعة ممكن تتكرر بين دفعتين
        oldest = vals[-1]["datetime"]
        print(f"سحبنا {len(vals)} شمعة، أقدمها {oldest}")
        oldest_dt = datetime.fromisoformat(oldest).replace(tzinfo=timezone.utc)
        if len(vals) < 5000 or oldest_dt <= need_start:
            break
        end_date = oldest
        time.sleep(8)  # الخطة المجانية: 8 طلبات بالدقيقة

    now = datetime.now(timezone.utc)
    out = []
    for key in sorted(rows):
        v = rows[key]
        start = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
        end = start + timedelta(minutes=15)
        if end <= now:
            out.append((end, float(v["high"]), float(v["low"]), float(v["close"]), float(v["open"])))
    return out


data = fetch_history(MONTHS)
if len(data) < 1500:
    raise SystemExit("البيانات قليلة جداً للاختبار")

signals = []
bot.send = signals.append


def test():
    trades, open_trade = [], None  # trades: (وقت الإغلاق، الصافي)
    for i in range(999, len(data)):
        end, high, low, close, *_ = data[i]
        if open_trade:
            sign, sl, tp, entry, hour = open_trade
            hit_sl = low <= sl if sign == 1 else high >= sl
            hit_tp = high >= tp if sign == 1 else low <= tp
            if hit_sl or hit_tp:  # إذا الاثنين بنفس الشمعة نحسبها خسارة
                exit_price = sl if hit_sl else tp
                trades.append((end, bot.trade_net(entry, exit_price, sign, hit_sl, hour)))
                open_trade = None
            continue
        if i + 1 >= len(data):
            break  # ما كو شمعة بعدها ندخل عليها

        class Clock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return end + timedelta(minutes=1)

        bot.datetime = Clock
        bot.candles = lambda: data[i - 999:i + 1]
        signals.clear()
        bot.main()
        if signals:
            s = signals[0]
            sl = float(re.search(r"SL: ([\d.]+)", s).group(1))
            tp = float(re.search(r"TP: ([\d.]+)", s).group(1))
            # الدخول بافتتاح الشمعة التالية (أقرب للتنفيذ الحقيقي من سعر إغلاق شمعة الإشارة)
            open_trade = (1 if "BUY" in s else -1, sl, tp, data[i + 1][4], end.hour)
    return trades, open_trade


trades, still_open = test()
pnls = [p for _, p in trades]
wins = [p for p in pnls if p > 0]
losses = [p for p in pnls if p <= 0]

# أكبر تراجع وأطول سلسلة خسائر
cum = peak = max_dd = 0.0
streak = max_streak = 0
for p in pnls:
    cum += p
    peak = max(peak, cum)
    max_dd = max(max_dd, peak - cum)
    streak = streak + 1 if p <= 0 else 0
    max_streak = max(max_streak, streak)

first, last = data[999][0], data[-1][0]
weeks = max((last - first).days / 7, 1)
n = len(pnls)
text = (f"📊 اختبار واقعي XAU/USD M15\n"
        f"من {first:%Y-%m-%d} إلى {last:%Y-%m-%d}\n"
        f"الصفقات المغلقة: {n} (حوالي {n / weeks:.1f} بالأسبوع)\n"
        f"الرابحة: {len(wins)} ({len(wins) / n * 100 if n else 0:.0f}%) | الخاسرة: {len(losses)}\n"
        f"الصافي (لوت {bot.LOT}): {sum(pnls):+.2f}$\n"
        f"متوسط الربح: {sum(wins) / len(wins) if wins else 0:.2f}$ | "
        f"متوسط الخسارة: {sum(losses) / len(losses) if losses else 0:.2f}$\n"
        f"أكبر تراجع: {max_dd:.2f}$ | أطول سلسلة خسائر: {max_streak}\n"
        f"━━━━ شهرياً\n")

# تفصيل شهري (كل الأشهر حتى اللي بدون صفقات)
by_month = {}
for end, p in trades:
    by_month.setdefault((end.year, end.month), []).append(p)
y, m = first.year, first.month
while (y, m) <= (last.year, last.month):
    ps = by_month.get((y, m), [])
    text += f"{y}-{m:02d}: {len(ps)} صفقات | {sum(ps):+.2f}$\n"
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)

if still_open:
    sign, sl, tp, entry, hour = still_open
    floating = bot.trade_net(entry, data[-1][3], sign, False, hour)
    text += f"مفتوحة بنهاية الاختبار: 1 (عائم {floating:+.2f}$، غير داخل الصافي)\n"
text += (f"━━━━\nالتكاليف: سبريد {bot.SPREAD} + إضافي {max(bot.SPREAD_HOUR_EXTRA.values(), default=0)} "
         f"بساعات الرول أوفر | انزلاق {bot.SLIPPAGE} | عمولة {bot.COMMISSION_PER_LOT}/لوت\n"
         f"الدخول بافتتاح الشمعة التالية")
report(text)


# ================= مقارنة تعديلات الاستراتيجية (تنرسل كرسالة ثانية) =================
# أول 60% من المدة = تدريب، آخر 40% = اختبار (ما شفناه وقت اختيار التعديل)
TRAIN_SHARE = 0.6


def compare_variants():
    # المؤشرات تتحسب مرة وحدة لكل شمعة وتنستخدم لكل التعديلات
    print("نحسب المؤشرات...", flush=True)
    WARM = 999
    ind = {i: bot.indicators(data[i - WARM:i + 1]) for i in range(WARM, len(data) - 1)}
    split = WARM + int((len(data) - WARM) * TRAIN_SHARE)
    split_time = data[split][0]
    print(f"تقسيم التدريب/الاختبار عند {split_time:%Y-%m-%d}", flush=True)

    DEFAULTS = {k: getattr(bot, k) for k in
                ("ADX_MIN", "RSI_LEVEL", "SL_ATR", "TP_ATR", "VIOLENT_ATR", "BLOCK_HOURS",
                 "BIG_TREND_FILTER", "TRADE_HOURS")}


    def simulate(params, be_r=None):
        """يرجع قائمة (وقت الإغلاق، الصافي)."""
        for k, v in {**DEFAULTS, **params}.items():
            setattr(bot, k, v)
        trades, op = [], None
        for i in range(WARM, len(data) - 1):
            end, high, low, close, *_ = data[i]
            if op:
                sign, sl, tp, entry, hour, risk, moved = op
                hit_sl = low <= sl if sign == 1 else high >= sl
                hit_tp = high >= tp if sign == 1 else low <= tp
                if hit_sl or hit_tp:  # إذا الاثنين بنفس الشمعة نحسبها خسارة
                    exit_price = sl if hit_sl else tp
                    trades.append((end, bot.trade_net(entry, exit_price, sign, hit_sl, hour)))
                    op = None
                elif be_r and not moved:
                    trigger = entry + sign * be_r * risk
                    if (high >= trigger) if sign == 1 else (low <= trigger):
                        op = (sign, entry, tp, entry, hour, risk, True)  # الوقف للدخول من الشمعة الجاية
                continue
            sig, _, _ = bot.decide(ind[i])
            if sig:
                entry = data[i + 1][4]  # افتتاح الشمعة التالية
                op = (sig["sign"], sig["sl"], sig["tp"], entry, end.hour, abs(entry - sig["sl"]), False)
        for k, v in DEFAULTS.items():
            setattr(bot, k, v)
        return trades


    def summarize(trades):
        pnls = [p for _, p in trades]
        cum = peak = dd = 0.0
        for p in pnls:
            cum += p
            peak = max(peak, cum)
            dd = max(dd, peak - cum)
        train = sum(p for t, p in trades if t < split_time)
        test = sum(p for t, p in trades if t >= split_time)
        n = len(pnls)
        return {"n": n, "win": (sum(p > 0 for p in pnls) / n * 100) if n else 0,
                "net": sum(pnls), "train": train, "test": test, "dd": dd}


    VARIANTS = [
        ("الحالية", {}, None),
        ("ADX 30", {"ADX_MIN": 30}, None),
        ("ADX 20", {"ADX_MIN": 20}, None),
        ("وقف 2 / هدف 4 ATR", {"SL_ATR": 2.0, "TP_ATR": 4.0}, None),
        ("وقف 2.5 / هدف 5 ATR", {"SL_ATR": 2.5, "TP_ATR": 5.0}, None),
        ("وقف 1.5 / هدف 4.5 ATR", {"TP_ATR": 4.5}, None),
        ("نقل الوقف للدخول عند 1R", {}, 1.0),
        ("بدون ساعات 21-23", {"BLOCK_HOURS": (21, 22, 23)}, None),
        ("لندن ونيويورك فقط 7-17", {"TRADE_HOURS": (7, 17)}, None),
        ("فلتر الاتجاه الأكبر", {"BIG_TREND_FILTER": True}, None),
        ("ADX 30 + وقف 2 / هدف 4", {"ADX_MIN": 30, "SL_ATR": 2.0, "TP_ATR": 4.0}, None),
        ("الأخيرة + بدون 21-23 + نقل للدخول",
         {"ADX_MIN": 30, "SL_ATR": 2.0, "TP_ATR": 4.0, "BLOCK_HOURS": (21, 22, 23)}, 1.0),
    ]

    results = []
    for name, params, be in VARIANTS:
        r = summarize(simulate(params, be))
        results.append((name, r))
        print(f"{name}: {r['n']} صفقة، الصافي {r['net']:+.0f}", flush=True)

    base = results[0][1]
    first, last = data[WARM][0], data[-1][0]
    text = (f"🔬 مقارنة تعديلات الاستراتيجية\n"
            f"من {first:%Y-%m-%d} إلى {last:%Y-%m-%d}\n"
            f"تدريب: قبل {split_time:%Y-%m-%d} | اختبار: بعده\n"
            f"الأرقام بالدولار للوت 0.01 بعد التكاليف\n━━━━\n")
    for name, r in results:
        mark = ""
        if name != "الحالية":
            mark = " ✅" if (r["train"] > base["train"] and r["test"] > base["test"]) else " ⚠️"
        text += (f"{name}{mark}\n"
                 f"  {r['n']} صفقة | ربح {r['win']:.0f}% | كلي {r['net']:+.0f}\n"
                 f"  تدريب {r['train']:+.0f} | اختبار {r['test']:+.0f} | تراجع {r['dd']:.0f}\n")

    best = max(results[1:], key=lambda x: x[1]["train"])
    text += (f"━━━━\nالأفضل بالتدريب: {best[0]}\n"
             f"نتيجته على الاختبار: {best[1]['test']:+.0f}$ (الحالية: {base['test']:+.0f}$)\n"
             f"✅ = أحسن من الحالية بالتدريب والاختبار معاً.\n"
             f"جربنا {len(VARIANTS) - 1} تعديل، فواحد منهم ممكن يطلع حلو بالصدفة، "
             f"فلا نعتمد إلا اللي ثابت بالنصفين.")
    report(text)


try:
    compare_variants()
except Exception as e:  # الباكتست انرسل، فقط نبلغ عن فشل المقارنة
    report(f"⚠️ المقارنة فشلت: {e}")
    raise
