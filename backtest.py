"""اختبار نسخ الاستراتيجية: تقسيم زمني (تدريب 70% / اختبار 30%) + ضغط السبريد."""
import bot
from backtest import fetch, MONTHS, WARMUP

DEFAULTS = {k: getattr(bot, k) for k in (
    "FIRST_RETEST_ONLY", "MIN_FVG_ATR", "MIN_ADX", "SL_BUFFER_ATR",
    "RR_TARGET", "TRADE_HOURS")}

# عدد قليل من النسخ عمداً: كل نسخة زيادة تزيد خطر "الحظ بالصدفة"
VARIANTS = [
    ("A الحالية", {}),
    ("B أول رجعة", {"FIRST_RETEST_ONLY": True}),
    ("C +فجوة≥0.3ATR", {"FIRST_RETEST_ONLY": True, "MIN_FVG_ATR": 0.3}),
    ("D C+هدف3R", {"FIRST_RETEST_ONLY": True, "MIN_FVG_ATR": 0.3, "RR_TARGET": 3.0}),
    ("E C+لندن/نيويورك", {"FIRST_RETEST_ONLY": True, "MIN_FVG_ATR": 0.3, "TRADE_HOURS": (7, 17)}),
    ("F C+ADX≥20", {"FIRST_RETEST_ONLY": True, "MIN_FVG_ATR": 0.3, "MIN_ADX": 20}),
    ("G أول رجعة+هدف1.5R", {"FIRST_RETEST_ONLY": True, "RR_TARGET": 1.5}),
]


def apply(params):
    for k, v in DEFAULTS.items():
        setattr(bot, k, v)
    for k, v in params.items():
        setattr(bot, k, v)


def simulate(m15):
    """يرجع الصفقات الخام (بدون تكاليف) حتى نعيد حسابها بسبريدات مختلفة."""
    raw, opened = [], None
    for i in range(WARMUP, len(m15) - 1):
        end, high, low, close, _ = m15[i]
        if opened:
            sign, entry, sl, tp, hour = opened
            hit_sl = low <= sl if sign == 1 else high >= sl
            hit_tp = high >= tp if sign == 1 else low <= tp
            if hit_sl or hit_tp:
                raw.append((end, entry, sl if hit_sl else tp, sign, hit_sl, hour))
                opened = None
            continue
        sig, _, _ = bot.signal(m15[max(0, i - 999):i + 1])
        if not sig:
            continue
        entry = m15[i + 1][4]
        risk = abs(sig["price"] - sig["sl"])
        opened = (sig["sign"], entry, entry - sig["sign"] * risk,
                  entry + sig["sign"] * bot.RR_TARGET * risk, m15[i + 1][0].hour)
    return raw


def score(raw, spread):
    old = bot.SPREAD
    bot.SPREAD = spread
    p = [bot.trade_net(e, x, s, h, hr) for _, e, x, s, h, hr in raw]
    bot.SPREAD = old
    gw = sum(v for v in p if v > 0)
    gl = -sum(v for v in p if v <= 0)
    return len(p), sum(p), (gw / gl if gl else 0)


def main():
    m15 = fetch("15min", MONTHS)
    bot.H1_DATA = fetch("1h", MONTHS + 2)
    cut = m15[WARMUP + int((len(m15) - WARMUP) * 0.7)][0]
    lines = [f"🧪 اختبار النسخ | {m15[WARMUP][0]:%Y-%m-%d} → {m15[-1][0]:%Y-%m-%d}",
             f"تدريب قبل {cut:%Y-%m-%d} | اختبار بعدها (ما شافته الإعدادات)",
             "الصيغة: صفقات | صافي تدريب | صافي اختبار | PF اختبار | PF اختبار بسبريد 0.8", ""]
    for name, params in VARIANTS:
        apply(params)
        raw = simulate(m15)
        tr = [r for r in raw if r[0] < cut]
        te = [r for r in raw if r[0] >= cut]
        _, net_tr, _ = score(tr, 0.30)
        n_te, net_te, pf_te = score(te, 0.30)
        _, _, pf_hi = score(te, 0.80)
        lines.append(f"{name}\n  {len(raw)} | {net_tr:+.0f}$ | {net_te:+.0f}$ ({n_te}) | "
                     f"PF {pf_te:.2f} | PF {pf_hi:.2f}")
        print(lines[-1], flush=True)
    apply({})
    lines += ["", "النسخة الجيدة = موجبة بالتدريب والاختبار، وPF أكبر من 1.2 حتى بسبريد 0.8.",
              "لا تختار نسخة بس لأنها الأعلى؛ اختار اللي ثابتة بالجهتين."]
    bot.send("\n".join(lines))


if __name__ == "__main__":
    main()
