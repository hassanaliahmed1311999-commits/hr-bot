#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
اختبار البوت من غير توكن ومن غير إنترنت.
بيستخدم Transport وهمي، فكل حاجة بتحصل محلياً.

    python3 test_offline.py
"""

import json
import random
import sys
import threading
import time
import urllib.request

import sahbi_bot as sb

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (("  -> " + extra) if (extra and not cond) else ""))


class FakeTransport(object):
    """بديل HttpTransport: بيسجل اللي اتبعت ويرجّع تحديثات جاهزة."""

    def __init__(self, updates=None):
        self.updates = list(updates or [])
        self.sent = []
        self.calls = []

    def call(self, method, params=None, timeout=45):
        self.calls.append((method, params or {}))
        if method == "getUpdates":
            if not self.updates:
                raise KeyboardInterrupt          # يوقف حلقة polling في الاختبار
            return [self.updates.pop(0)]
        if method == "sendMessage":
            self.sent.append(params or {})
            return {"message_id": len(self.sent)}
        return True


def new_bot(updates=None, seed=7):
    transport = FakeTransport(updates)
    brain = sb.Brain(name=sb.BOT_NAME, memory_path=None, rng=random.Random(seed))
    return sb.Bot(transport, brain=brain), transport


def main():
    print("== 1. الأوامر الأساسية")
    bot, t = new_bot()
    for cmd in ("/start", "/help", "/about", "/id", "/name حسن", "/stats", "/new"):
        out = bot.answer(100, cmd)
        check("أمر %s بيرد" % cmd, bool(out) and len(out) < 4000, out[:80])
    check("/name بيحفظ الاسم", "حسن" in bot.brain.mem(100).name)

    print("== 2. نفس الرسالة 8 مرات: مفيش تكرار ممل")
    bot, t = new_bot()
    replies = [bot.answer(200, "ازيك يا صاحبي") for _ in range(8)]
    unique = len(set(replies))
    check("ردود مختلفة لنفس الرسالة", unique >= 5, "unique=%d" % unique)

    print("== 3. ردود على 60 رسالة متنوعة")
    bot, t = new_bot(seed=11)
    samples = [
        "السلام عليكم", "صباح الخير", "انت مين", "اسمك ايه", "عندك كام سنة",
        "قولي نكتة", "أنا زعلان ومخنوق", "أنا مبسوط النهارده", "زهقان جداً",
        "عايز اتجوز", "الشغل مضايقني", "الامتحان قرب", "جعان أوي",
        "الأهلي كسب امبارح", "الجو حر جداً", "اكتب كود بايثون", "مش معايا فلوس",
        "سهران ومش قادر أنام", "محتار أعمل ايه", "ادعيلي", "ممكن تساعدني",
        "انت جامد", "أنا متنرفز", "انت غبي", "الساعة كام", "النهارده كام",
        "12 * 7", "200 / 8", "اسمي محمود", "تمام", "ماشي", "لا",
        "ايه أحسن حاجة أذاكر بيها؟", "طب ليه؟", "ازاي أعمل ده", "فين أقرب مطعم",
        "مين أحسن لاعب؟", "الكلام معاك حلو", "أنا عايز أعمل مشروع صغير",
        "النت فصل عندي", "عندي مقابلة شغل بكرة", "امي تعبانة",
        "بحب واحدة ومش عارف أقولها", "صحابي سابوني", "أنا تعبان من الشغل",
        "عندي فكرة بس خايف", "قولي حاجة حلوة", "خلصت المذاكرة أخيراً",
        "الدنيا ماشية", "مش لاقي شغل", "عايز أغير شغلي", "أنا فاضي خالص",
        "الحمد لله على كل حال", "مراتي زعلانة مني", "ابني عنده امتحانات",
        "الفطار إيه", "شكراً على كل حاجة", "باي",
    ]
    bad = []
    seen_replies = []
    for msg in samples:
        try:
            out = bot.answer(300, msg)
        except Exception as exc:
            bad.append((msg, repr(exc)))
            continue
        seen_replies.append(out)
        if not out or len(out) > 4096:
            bad.append((msg, "length %d" % len(out)))
        if not sb.has_arabic(out):
            bad.append((msg, "مفيش عربي"))
    check("كل الرسائل اترد عليها من غير أخطاء", not bad, str(bad[:3]))
    check("مفيش تكرار حرفي متقفل", len(set(seen_replies)) >= len(samples) - 4,
          "unique=%d/%d" % (len(set(seen_replies)), len(samples)))

    print("== 4. الحساب")
    check("12 * 7 = 84", sb.safe_math("12 * 7") == 84)
    check("200 / 8 = 25", sb.safe_math("200 / 8") == 25)
    check("(3+4)*2 = 14", sb.safe_math("(3+4)*2") == 14)
    check("كود خبيث مرفوض", sb.safe_math("__import__('os').system('ls')") is None)

    print("== 5. الوقت والتاريخ من رد البوت")
    bot, t = new_bot()
    out = bot.answer(400, "الساعة كام؟")
    check("رد الساعة فيه رقم", any(ch.isdigit() for ch in out), out)
    out = bot.answer(400, "النهارده كام")
    check("رد التاريخ فيه سنة", "2026" in out or "2027" in out, out)

    print("== 5b. المساعد: القدرات والافتكار والترتيب")
    bot, t = new_bot(seed=21)
    out = bot.answer(450, "بتعرف تعمل ايه؟")
    check("بيعرف يوصف قدراته", any(k in out for k in ("بفتكر", "ألخّص", "مساعد", "شغلي", "أفكار")), out)
    bot.answer(450, "أنا بشتغل على مشروع تشطيب شقة في المعادي")
    out = bot.answer(450, "فاكر عني ايه؟")
    check("بيفتكر المواضيع اللي اتكلمنا فيها",
          any(k in out for k in ("تشطيب", "المعادي", "مشروع")), out)
    out = bot.answer(450, "منين أبدأ؟")
    check("بيرد على طلب ترتيب", bool(out) and len(out) > 10, out)
    mem = bot.brain.mem(450)
    clone = sb.ChatMemory.from_dict(mem.to_dict())
    check("ذاكرة المواضيع بتتحفظ وتترجع", list(clone.topics) == list(mem.topics), str(clone.topics))

    print("== 6. رسالة طويلة جداً تتقسم على رسائل")
    bot, t = new_bot()
    long_text = "كلام طويل " * 800
    chunks = sb.split_message(long_text)
    check("التقسيم يحترم 4096", all(len(c) <= 4096 for c in chunks) and len(chunks) > 1,
          "chunks=%d" % len(chunks))

    print("== 7. تحديث مكرر مايتعالجش مرتين")
    upd = {"update_id": 5, "message": {"chat": {"id": 500}, "text": "ازيك"}}
    bot, t = new_bot()
    bot.handle_update(upd)
    bot.handle_update(upd)
    check("تحديث مكرر اتجاهل", len(t.sent) == 1, "sent=%d" % len(t.sent))

    print("== 8. رسالة مش نص (استيكر)")
    bot, t = new_bot()
    bot.handle_update({"update_id": 9, "message": {"chat": {"id": 600}, "sticker": {"file_id": "x"}}})
    check("الاستيكر أخد رد لطيف", len(t.sent) == 1 and sb.has_arabic(t.sent[0]["text"]))

    print("== 9. حلقة polling كاملة بتحديثات وهمية")
    updates = [{"update_id": i, "message": {"chat": {"id": 700}, "text": "رسالة رقم %d" % i}}
               for i in range(1, 6)]
    transport = FakeTransport(updates)
    bot = sb.Bot(transport, brain=sb.Brain(memory_path=None, rng=random.Random(3)))
    handled = sb.run_polling(bot, transport, max_updates=5)
    check("polling عالج 5 تحديثات", handled == 5, "handled=%d" % handled)
    check("polling بعت 5 ردود", len(transport.sent) == 5, "sent=%d" % len(transport.sent))
    offsets = [p.get("offset") for m, p in transport.calls if m == "getUpdates"]
    check("الـ offset بيتقدم صح", offsets[1:] == [2, 3, 4, 5], str(offsets))

    print("== 10. سيرفر الـ webhook (تيليجرام)")
    transport = FakeTransport()
    bot = sb.Bot(transport, brain=sb.Brain(memory_path=None, rng=random.Random(4)))
    server = sb.build_webhook_server(bot, port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.3)
    health = urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=5).read().decode()
    check("/health بيرد ok", '"ok"' in health, health)
    payload = json.dumps({"update_id": 42, "message": {"chat": {"id": 800}, "text": "ازيك"}}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/webhook" % port, data=payload,
                                 headers={"Content-Type": "application/json"})
    code = urllib.request.urlopen(req, timeout=5).status
    time.sleep(0.4)
    check("webhook استقبل 200", code == 200)
    check("webhook بعت رد", len(transport.sent) == 1, "sent=%d" % len(transport.sent))
    server.shutdown()

    print("== 11. من غير توكن البرنامج بيقول إيه")
    sb.BOT_TOKEN = ""
    check("main بيرجع 2 من غير توكن", sb.main() == 2)

    print("\n== محادثة تجريبية (عشان تشوف الطعم) ==")
    bot, t = new_bot(seed=99)
    script = ["السلام عليكم", "ازيك", "أنا زهقان شوية", "طب قولي حاجة تضحك",
              "هههههه جامدة", "عندي مقابلة شغل بكرة وخايف", "شكراً يا صاحبي",
              "اسمي كريم", "الساعة كام", "باي"]
    for line in script:
        print("مستخدم: " + line)
        print(sb.BOT_NAME + " : " + bot.answer(900, line).replace("\n", " "))
        print("")

    print("=" * 50)
    print("نجح %d، فشل %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("اللي فشل: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
