import os
import re
from datetime import timedelta

import requests

os.environ.pop("GITHUB_EVENT_NAME", None)  # بدون رسالة التجربة
import bot

bot.LOOKBACK = 1      # الباكتست يفحص كل شمعة بوقتها
bot.USE_STATE = False  # بدون ملف حالة
bot.REPORT_NO_TRADE = False  # بدون تقارير "ما كو صفقة"

SPREAD = 0.30  # دولار، عدله حسب وسيطك

report = bot.send
real_datetime = bot.datetime

# نجيب آخر 5000 شمعة
original_get = requests.get
def big_get(url, params=None, **kw):
    return original_get(url, params={**params, "outputsize": 5000}, **kw)
requests.get = big_get
data = bot.candles()
requests.get = original_get

signals = []
bot.send = signals.append


def test():
    trades, open_trade = [], None
    for i in range(999, len(data)):
        end, high, low, close = data[i]
        if open_trade:
            sign, sl, tp, entry = open_trade
            hit_sl = low <= sl if sign == 1 else high >= sl
            hit_tp = high >= tp if sign == 1 else low <= tp
            if hit_sl or hit_tp:  # إذا الاثنين بنفس الشمعة نحسبها خسارة
                exit_price = sl if hit_sl else tp
                trades.append((exit_price - entry) * sign - SPREAD)
                open_trade = None
            continue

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
            open_trade = (1 if "BUY" in s else -1, sl, tp, close)
    return trades


t = test()
wins = sum(x > 0 for x in t)
report(f"📊 اختبار XAU/USD M15\n"
       f"من {data[999][0]:%Y-%m-%d} إلى {data[-1][0]:%Y-%m-%d}\n"
       f"الصفقات: {len(t)}\n"
       f"الرابحة: {wins} | الخاسرة: {len(t) - wins}\n"
       f"الصافي (لوت 0.01): {sum(t):.2f}$")
