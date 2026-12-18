import os
import re
from datetime import timedelta

import requests

os.environ.pop("TEST_RUN", None)  # بدون رسالة التجربة
import bot

bot.LOOKBACK = 1      # الباكتست يفحص كل شمعة بوقتها
bot.USE_STATE = False  # بدون ملف حالة
bot.REPORT_NO_TRADE = False  # بدون تقارير "ما كو صفقة"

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
        end, high, low, close, *_ = data[i]
        if open_trade:
            sign, sl, tp, entry, hour = open_trade
            hit_sl = low <= sl if sign == 1 else high >= sl
            hit_tp = high >= tp if sign == 1 else low <= tp
            if hit_sl or hit_tp:  # إذا الاثنين بنفس الشمعة نحسبها خسارة
                exit_price = sl if hit_sl else tp
                trades.append(bot.trade_net(entry, exit_price, sign, hit_sl, hour))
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


t, still_open = test()
wins = sum(x > 0 for x in t)
text = (f"📊 اختبار واقعي XAU/USD M15\n"
        f"من {data[999][0]:%Y-%m-%d} إلى {data[-1][0]:%Y-%m-%d}\n"
        f"الصفقات المغلقة: {len(t)}\n"
        f"الرابحة: {wins} | الخاسرة: {len(t) - wins}\n"
        f"الصافي (لوت {bot.LOT}): {sum(t):.2f}$")
if still_open:
    sign, sl, tp, entry, hour = still_open
    floating = bot.trade_net(entry, data[-1][3], sign, False, hour)
    text += f"\nمفتوحة بنهاية الاختبار: 1 (عائم {floating:+.2f}$، غير داخل الصافي)"
text += (f"\nالتكاليف: سبريد {bot.SPREAD} + إضافي {max(bot.SPREAD_HOUR_EXTRA.values(), default=0)} "
         f"بساعات الرول أوفر | انزلاق {bot.SLIPPAGE} | عمولة {bot.COMMISSION_PER_LOT}/لوت"
         f"\nالدخول بافتتاح الشمعة التالية")
report(text)
