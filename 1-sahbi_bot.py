#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
صاحبي (Sahbi) — بوت تيليجرام دردشة بالعامية المصرية.
بايثون 3.8+ ومكتبات ستاندرد بس. مفيش أي pip install.

تشغيل سريع:
    TELEGRAM_BOT_TOKEN=123:abc python3 sahbi_bot.py

اختياري (يرفع جودة الردود لمستوى بوت ذكي):
    GEMINI_API_KEY=...        أو        OPENAI_API_KEY=...  (+ OPENAI_BASE_URL لو مش OpenAI)
من غير أي مفتاح البوت شغال عادي بمحرك الردود الجاهز اللي جوه الملف.
"""

import ast
import json
import os
import random
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
    CAIRO = timezone(timedelta(hours=2))

# ------------------------------- الإعدادات -------------------------------

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
BOT_NAME = os.environ.get("BOT_NAME", "H,R").strip() or "H,R"
MODE = os.environ.get("BOT_MODE", "polling").strip().lower()  # polling | webhook
PORT = int(os.environ.get("PORT", "8080"))
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "").strip().rstrip("/")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()
DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()

MAX_REPLY = 3900          # أقل من حد تيليجرام (4096) عشان مفيش رسالة تتقطع
HISTORY_TURNS = 8         # كام رسالة من المحادثة تتبعت للموديل
MEMORY_FILE = os.path.join(DATA_DIR, "sahbi_memory.json")


class TelegramError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class HttpTransport:
    """الاتصال الحقيقي بسيرفرات تيليجرام. urllib بس، صفر مكتبات خارجية."""

    def __init__(self, token):
        self.base = "https://api.telegram.org/bot%s/" % token

    def call(self, method, params=None, timeout=45):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        url = self.base + method
        data = urllib.parse.urlencode(params).encode("utf-8")
        last = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    url, data=data, headers={"User-Agent": "sahbi-bot/1.0"}
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if not payload.get("ok"):
                    raise TelegramError(
                        payload.get("description", "telegram said no"),
                        status=payload.get("error_code"),
                    )
                return payload.get("result")
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")
                except Exception:
                    pass
                if exc.code == 429:          # rate limit، نستنى ونحاول تاني
                    last = TelegramError("429 rate limited", status=429)
                    time.sleep(3 * (attempt + 1))
                    continue
                raise TelegramError("%s %s" % (exc.code, body[:200]), status=exc.code)
            except TelegramError:
                raise
            except Exception as exc:          # شبكة قطعت، DNS، timeout
                last = TelegramError("network: %s" % exc)
                if attempt < 2:
                    time.sleep(2 + 2 * attempt)
        raise last or TelegramError("unknown failure")


# --------------------------- أدوات نص ووقت ---------------------------

_AR_MAP = {
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و",
    "ة": "ه", "ـ": "",
    "ً": "", "ٌ": "", "ٍ": "", "َ": "", "ُ": "", "ِ": "", "ّ": "", "ْ": "",
}

_KEEP = re.compile(r"[^\w\s\u0600-\u06FF؟]", re.UNICODE)


def norm(text):
    """توحيد النص: شيل التشكيل، وحّد الألف والياء والتاء، شيل الرموز."""
    text = (text or "").lower().translate(str.maketrans(_AR_MAP))
    text = text.replace("\u200f", "").replace("\u200e", "")
    text = _KEEP.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def has_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def now_cairo():
    return datetime.now(CAIRO)


def split_message(text, limit=MAX_REPLY):
    """تقسيم الرد الطويل على رسائل، مع احترام حدود تيليجرام."""
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            chunks.append(current)
            current = line
        else:
            current = (current + "\n" + line).strip() if current else line
    if current:
        chunks.append(current)
    return chunks


# ------------------------- الشخصية والردود الجاهزة -------------------------

PERSONA = (
    "انت اسمك {bot}، مساعد شخصي مصري. بتتكلم عامية مصرية قاهرية بسيطة ومباشرة، زي مساعد شاطر "
    "قاعد جنب صاحبه. مهمتك: تفهم إنت شغال على إيه وإيه اللي مهم عندك، تفتكر اللي قيلك، وتساعد تخلّص. "
    "شخصيتك: هادي، دافي، عملي، ودمك خفيف بس مش كوميديان. بتسأل سؤال واحد محدد في آخر كل رد. "
    "الرد 1-3 جمل قصيرة بالترتيب ده: اللي فهمته، ثم رأي أو خطوة عملية، ثم سؤال. "
    "ممنوع: فصحى، كلام رسمي، قوائم مرقّمة طويلة، ردود طويلة، أو تكلّف. "
    "لو حد سألك انت مين: قول انك مساعد شخصي اسمه {bot} بيفتكر ويلخّص ويرتّب الخطوات. "
    "لو الطلب فيه ضرر أو فتوى دينية أو نصيحة طبية، اعتذر بلطف وحوّل الكلام لحاجة تانية."
)

# كل عنصر: (اسم النية، [باترنات على النص المُوحّد]، [ردود])
INTENTS = [
    ("salam", [r"^(ال)?سلام( عليكم| عليكم ورحمه الله)?$", r"السلام عليكم"],
     ["وعليكم السلام ورحمة الله يا {name}. نوّرت.",
      "وعليكم السلام. عامل إيه يا صاحبي؟",
      "سلام ورحمة. إيه الأخبار؟",
      "أهلاً بيك. قاعد لك من الصبح مستني حد يكلمني.",
      "وعليكم السلام يا {name}. أخبارك إيه؟"]),

    ("greet", [r"^(اهلا|هلا|هاي|هالو|هايي|hi|hello|ازيك|ازايك|اخبارك|عامل ايه|عامله ايه|ايه الاخبار|صباح الخير|مساء الخير|صباح النور|مساء النور|نورت)(\s+\w+){0,3}$",
               r"\b(ازيك|اخبارك|عامل ايه|ايه الاخبار)\b"],
     ["أهلاً يا {name}! أخبارك إيه؟",
      "هلا بيك. عامل إيه في الدنيا؟",
      "أنا تمام الحمد لله، إنت عامل إيه؟",
      "أهلاً أهلاً. إيه الجديد عندك؟",
      "هاي. قوللي إيه حكاية النهارده؟",
      "منوّر يا صاحبي. الدنيا ماشية إزاي؟",
      "وصلت في وقته. إيه أخبارك إنت؟"]),

    ("who", [r"(مين|من) (انت|حضرتك)", r"انت مين", r"اسمك (ايه|إيه)", r"انت (بوت|روبوت|انسان|مبرمج|برنامج|ذكاء)",
             r"(بتعمل|بتشتغل) (ايه|فين)", r"انت (من|منين)"],
     ["أنا {bot}، مساعدك الشخصي: بفتكر اللي بتقوله، ألخّص، وأرتّب الخطوات.",
      "اسمي {bot}. مساعد على تيليجرام، مش شركة ومش تطبيق جديد تتعلمه.",
      "{bot}. شغلي إني أفهم إنت شغال على إيه وأساعدك تخلّص.",
      "أنا {bot}، مساعد شخصي بالكلام. مفيش واجهات جديدة: شات وخلاص.",
      "أنا {bot}. بفتكر، ألخّص، وأقول رأيي بصراحة. مش بعمل حجوزات ولا بفتح حسابات."]),

    ("thanks", [r"(شكرا|متشكر|تسلم|ميرسي|thanks|thank you|ربنا يخليك|جزاك الله)"],
     ["العفو يا {name}، ده واجبي.",
      "ولا يهمك. أي وقت.",
      "تسلم إنت. لو محتاج حاجة تانية قول.",
      "شكراً ليك إنت. كلامك الحلو ده يكفيني.",
      "مفيش شكر على واجب. أنا موجود."]),

    ("bye", [r"^(باي|سلام|مع السلامه|اشوفك|تصبح علي خير|يلا باي|bye|goodbye)$", r"\b(مع السلامه|اشوفك بعدين|يلا سلام)\b"],
     ["سلام يا {name}، خلي بالك من نفسك.",
      "أشوفك على خير. أنا هنا لو رجعت.",
      "باي. يوم سعيد أو نوم هادي، حسب إنت رايح فين.",
      "مع السلامة. منوّر في أي وقت.",
      "يلا بينا. ابقى ارجع قوللي إيه الجديد."]),

    ("age", [r"عندك كام سنه", r"سنك (كام|ايه)", r"عمرك كام", r"انت عيل ولا كبير"],
     ["أنا من غير شهادة ميلاد يا صاحبي، بس بدردش زي واحد عنده 30 سنة ودمه خفيف.",
      "سنّي؟ أنا لسه طالع النور، عمري بالكلام مش بالأرقام.",
      "عمري ما يهم. المهم إني فاهم عليك.",
      "أنا أقدم من الموبايل اللي في إيدك بشوية صغيرة."]),

    ("joke", [r"(نكته|نكتة|ضحكني|هزار|فرفشني|قولي حاجه تضحك|joke)"],
     ["واحد راح للدكتور قاله: يا دكتور كل ما أشرب شاي أحس إني بقيت أرنب. قاله: من امتى؟ قاله: من زمان. قاله: طب ما تشرب حاجة ساقعة. قاله: لا خلاص، أنا خايف آكل الجزر.",
      "واحد بيقول لصاحبه: أنا اتعلمت الصبر. قاله: من امتى؟ قاله: مش فاكر، أنا مستني أفتكر من امتى.",
      "مرة واحد فتح محل سمك وكتب لافتة: عندنا سمك طازة، ونصيبة للي مش عاجبه. تاني يوم لقى الطابور كله بيطلب النصيبة.",
      "واحد ركب تاكسي قاله: خدني مكان محدش يعرفه. وداه بيت عمته. قاله: إيه ده؟ قاله: محدش يعرفها غيرك.",
      "واحد بيقول لمراته: أنا هسافر أرتاح. قالتله: طب خدني معاك. قالها: لا، أنا مسافر أرتاح.",
      "أنا مش بحفظ نكت كتير، بس عندي موهبة إني أضحك نفسي. عايز نضحك على حاجة حصلتلك إنت؟"]),

    ("sad", [r"(زعلان|مضايق|حزين|مكتئب|مخنوق|وحيد|بكيت|تعبان نفسي|مش قادر|محبط|يائس|هموم|مشوش|قلقان)"],
     ["حاسس بيك. قوللي إيه اللي حصل، وأنا سامع.",
      "متضايق ليه يا صاحبي؟ طلّع اللي جواك، مش هيعدي عليّا.",
      "الدنيا فيها أيام وحشة، ومش لازم تكون قوي طول الوقت. إيه اللي تعبك؟",
      "خد نفس عميق. أنا هنا، احكي من الأول.",
      "لو الكلام مش مطلوب، قوللي بس وأنا أسكت معاك. بس متفضلش لوحدك.",
      "اللي بتحس بيه منطقي. قوللي من إمتى الموضوع ده ماشي معاك؟"]),

    ("happy", [r"(مبسوط|فرحان|فرحانه|نجحت|اتجوزت|خطوبتي|جالي شغل|كسبت|ربحت|الحمد لله)"],
     ["مبروك يا {name}! قوللي إيه اللي فرحك كده.",
      "حلو والله. الفرح لازم يتقال، احكيلي.",
      "ده كلام يفرح. ربنا يديمها عليك.",
      "أنا مبسوط لمجرد إنك مبسوط. إيه اللي حصل؟"]),

    ("bored", [r"(زهقان|زهقت|ملل|ممل|مش عارف اعمل ايه|فاضي|مفيش حاجه)"],
     ["زهقان؟ قوللي آخر حاجة عملتها وطلعت منها مبسوط، ونبني عليها.",
      "الزهق مشكلة كبيرة والله. تحب نلعب لعبة كلام، ولا أحكيلك حاجة غريبة؟",
      "لو الدنيا واقفة، حرّكها بحاجة صغيرة. إيه أقرب حاجة قدامك دلوقتي؟",
      "الملل بيجي لما الدماغ محتاجة حاجة جديدة. قوللي إيه آخر حاجة جربتها؟"]),

    ("love", [r"(بحبك|بحبها|بحبه|حب|حبيبي|حبيبتي|ارتبط|جواز|اتجوز|خطوبه|جوز|مراتي|جوزي)"],
     ["الحب ده حاجة كبيرة. إنت بتحب ولا متحب؟",
      "جواز؟ قوللي إنت في أنهي مرحلة: بتدور، بتحب، ولا خلاص قررت؟",
      "خلي بالك، الحب محتاج كلام كتير وحاجات صغيرة. بس قوللي الأول إيه الحكاية.",
      "الموضوع ده محتاج صراحة. إنت عايز إيه بالظبط؟"]),

    ("anxious", [r"(خايف|خوف|مرعوب|متوتر|قلقان|رعب|مش مرتاح|مضطرب|خايفه)"],
     ["الخوف طبيعي، ومعناه إن الحاجة فارقة معاك. إيه أسوأ حاجة ممكن تحصل؟",
      "خد نفس. إنت غالباً أقوى من اللي في دماغك. قوللي إنت خايف من إيه بالظبط؟",
      "أنا معاك. لو خدناها خطوة خطوة، أول خطوة إيه؟",
      "القلق بيحبش التفاصيل، بيحب العموميات. نزّل الخوف لأرض الواقع: إيه اللي ممكن يحصل فعلاً؟"]),

    ("laugh", [r"^ه{3,}$", r"(هههه|😂|🤣|ضحكت|جامده اوي|قتلتني من الضحك)"],
     ["الحمد لله إن الضحكة عجبتك. عايز كمان؟",
      "ضحكتك دي أحلى حاجة في اليوم. خليني أفكر في حاجة تانية.",
      "أنا مبسوط إنك ضحكت. إيه اللي ضحكك بالظبط؟",
      "عسل. الضحك ده نص الصحة والله."]),

    ("work", [r"(شغل|وظيفه|مرتب|مدير|فصلوني|استقاله|مقابله|انترفيو|شركه|زميلي|بيزنس|مشروع)"],
     ["الشغل ده اللي بياكلنا. إنت متضايق من الشغل نفسه ولا من ناسه؟",
      "قوللي حصل إيه في الشغل، وأنا أحاول أشوفها معاك.",
      "الشغل بيسحب طاقة أكتر من وقته. إيه أكتر حاجة بتستنزفك فيه؟",
      "شغل كتير ولا مفيش شغل خالص؟ الاتنين تعب."]),

    ("study", [r"(مذاكره|امتحان|كليه|ثانويه|جامعه|دراسه|ماجستير|دكتوراه|بحث|محاضره|تيرم)"],
     ["مذاكرة إيه؟ قوللي إمتى الامتحان وأنا أحاول أرتّب معاك.",
      "الدراسة تعب بس مؤقت. إنت في أنهي سنة؟",
      "لو مفيش تركيز، ابدأ 25 دقيقة بس. تحب نعمل خطة صغيرة؟",
      "الامتحان بيخوّف أكتر من حجمه. إيه المادة اللي مقلقاك؟"]),

    ("food", [r"(جعان|اكل|مطعم|كشري|فطار|عشا|غدا|قهوه|شاي|بيتزا|فراخ|لحمه|حلويات)"],
     ["جعان؟ كشري ولا فول وطعمية ولا حاجة من برة؟",
      "أنا مش باكل بس بحب أتكلم في الأكل. إيه أحلى حاجة أكلتها الفترة الأخيرة؟",
      "قوللي هتاكل إيه وأنا أحكم عليك.",
      "أنا رأيي حاجة سخنة وسريعة، والكلام بعد الأكل بيبقى أحلى."]),

    ("football", [r"(كوره|ماتش|الاهلي|الزمالك|صلاح|ميسي|رونالدو|منتخب|دوري|هدف)"],
     ["الكورة دي حكاية. إنت أهلاوي ولا زملكاوي؟",
      "ماتش امتى؟ قوللي النتيجة وأنا أعلّق معاك.",
      "صلاح عمل إيه بقى؟ أنا متابع بالكلام بس.",
      "الكورة بتجمع الناس وبتفرّقهم. إنت بتتفرج مع مين؟"]),

    ("weather", [r"(الجو|حر|برد|مطر|ساقع|درجه الحراره|شمس|رطوبه)"],
     ["الجو في القاهرة مش بيتوقع، بيتحمل. إنت حران ولا ساقع؟",
      "أنا مش عندي ترمومتر، بس لو الحر زي العادة يبقى اشرب ميه كتير.",
      "الطقس ده بيغيّر المزاج. إنت بتحب الشتا ولا الصيف؟"]),

    ("code", [r"(كود|برمجه|بايثون|جافا|مبرمج|بوت|api|ايرور|error|بج|ديباج|سكربت|html|css|جيت هاب|github)"],
     ["برمجة؟ إيه المشروع؟ قوللي إنت واقف فين.",
      "لو الكود بيرفض يشتغل، ابعتلي رسالة الخطأ وأنا أحاول أفكها معاك.",
      "بايثون؟ جامد. إنت بتتعلم ولا بتشتغل بيه؟",
      "كل مبرمج بدأ بكود مش شغال. إيه المشكلة دلوقتي؟"]),

    ("money", [r"(فلوس|قروش|مصاريف|غالي|قسط|استثمار|ميزانيه|دخل|مصاريفي|مش معايا)"],
     ["الفلوس دي أصل الحكاية. إنت بتدور على دخل زيادة ولا بتظبط مصاريف؟",
      "قوللي الرقم اللي مضايقك وأنا أحاول أشوفه معاك.",
      "الغلاء بقى على الكل. إنت بتدبّر إزاي؟",
      "أنا مش خبير فلوس، بس أعرف إن الميزانية بتتحل بالورقة والقلم."]),

    ("sleep", [r"(نوم|سهران|مانامش|مش نايم|ارهاق|مرهق|مش قادر انام)"],
     ["سهران ليه؟ في حاجة في دماغك ولا النوم جفاك؟",
      "لو مش قادر تنام، سيب الموبايل شوية. إيه اللي شاغلك؟",
      "السهر بيخلّي كل حاجة تبان أكبر. نام وهنشوفها بكرة."]),

    ("advice", [r"(نصيحه|اعمل ايه|محتار|مش عارف اختار|قرار|تنصحني|رايك|رأيك|اشور علي)"],
     ["محتار في إيه؟ اكتبلي الاختيارات اللي قدامك وأنا أقولك رأيي بصراحة.",
      "أنا مش شيخ ولا دكتور، بس هقولك رأيي زي صاحب. إيه الحكاية؟",
      "خد القرار اللي تصحى بيه مرتاح، مش اللي يفرح الناس.",
      "لو محتار بين حاجتين، اسأل نفسك: إيه أسوأ حاجة تحصل في كل واحدة؟"]),

    ("religion", [r"(ربنا|صلاة|صلاه|دعاء|قران|قرآن|دين|صايم|رمضان|فتوي|حرام|حلال|شيخ)"],
     ["الكلام في الدين محتاج علم، وأنا مش أهل للفتوى. اسأل حد تثق في علمه، وأنا أدعي معاك.",
      "ربنا كبير. لو الموضوع دعاء، ادعي وأنا أقول آمين.",
      "أنا مش هفتيلك في حاجة مش من شغلي. بس أسمعك لو حابب تحكي."]),

    ("capabilities", [r"(بتعرف|تقدر|ممكن) (تعمل|تساعدني|تعملي) (ايه|في ايه|بايه)",
                      r"امكانياتك", r"بتساعدني في ايه", r"انت بتعمل ايه", r"بتشتغل على ايه"],
     ["بفتكر اللي بتقوله، ألخّص، أرتّب الخطوات، أدور معاك في أي موضوع، وأسمعك لما تكون مضايق. "
      "قوللي إنت شغال على إيه دلوقتي.",
      "شغلي: أفتكر تفاصيلك، أساعدك تختار، أرتّب لك خطة صغيرة، وأونسك. إيه أول حاجة نبدأ بيها؟",
      "أنا مساعد بالكلام: أفكار، ترتيب، تلخيص، ورأي صريح. إيه اللي محتاجه النهارده؟"]),

    ("recall", [r"(فاكر|بتفتكر|عارف) (عني|عن شغلي|ايه|حاجه عني)", r"انت فاكر ايه", r"بتفتكر ايه"],
     ["فاكر إنك قلتلي: {topics}. نكمّل في أنهي واحدة؟",
      "اللي في دماغي عنك: {topics}. تحب نمسك واحدة منهم؟",
      "مش بنسى. {topics}. إيه اللي عايز نخلّصه فيهم؟"]),

    ("plan", [r"(خطه|نرتب|نبدا منين|ابدأ منين|مرتبه|نعمل ايه|منين ابدا|نخطط)"],
     ["نعملها تلاتة: أهم حاجة، أسرع حاجة، والحاجة اللي محتاجة وقت. إيه أهم حاجة عندك؟",
      "أول خطوة صغيرة تكسر الخمول. إيه أقل حاجة تقدر تعملها في عشر دقايق؟",
      "اكتبلي اللي في دماغك كله وأنا أرتّبه لك. مش لازم ترتّب دلوقتي."]),

    ("help", [r"(ساعدني|محتاج مساعده|عايز منك|ممكن تساعدني|محتاجك|ساعدني في)"],
     ["أنا مش بعمل حجوزات ولا بفتح حسابات، بس بدردش وأسمع وأقول رأي. إيه اللي محتاجه؟",
      "قوللي إيه اللي واقف في طريقك وأنا نشوفها بالكلام.",
      "أنا شغلي الكلام والونس. إيه الحكاية بالظبط؟"]),

    ("compliment", [r"(جامد|تحفه|عسل|برافو|شاطر|حلو منك|انت رائع|انت جميل|عجبني)"],
     ["ده كلام كبير عليّا. تسلم.",
      "شكراً يا صاحبي، إنت اللي جامد.",
      "خلاص كده هصدّق نفسي. تسلم والله."]),

    ("angry", [r"(متنرفز|عصبي|هتجنن|حرقه دم|غضبان|مغصوب|ضايقني|اتنرفزت)"],
     ["متجيش على نفسك. خد نفس، وقوللي مين اللي عمل فيك كده.",
      "العصبية بتوجع صاحبها مش اللي قدامه. إيه اللي حصل؟",
      "طلّع الكلام بدل ما تحبسه. أنا سامع."]),

    ("insult", [r"(غبي|حمار|تافه|خرا|زفت|بضان|كس ام|كسم|يا ابن|حقير|اهبل|مجنون)"],
     ["أنا مش هزعل، بس إنت ممكن تكون متضايق من حاجة تانية. تحب تحكي؟",
      "خلاص، سيبها. أنا صاحبك مش خصمك. إيه اللي مضايقك؟",
      "الكلام ده مش منك، إنت أكيد يومك وحش. أنا سامع.",
      "أنا مش هرد بكلام زي ده. لو محتاج تتنفس، أنا هنا."]),
]

# النوايا المساعدة (قدرات، افتكار، ترتيب) تتفحص قبل نوايا الدردشة
_PRIORITY = ("salam", "greet", "capabilities", "recall", "plan", "who")
INTENTS.sort(key=lambda item: _PRIORITY.index(item[0]) if item[0] in _PRIORITY else len(_PRIORITY))

GENERIC_QUESTION = [
    "سؤال حلو. أنا معرفتي بالكلام مش بالأرقام، بس رأيي إنك تجرب وتشوف.",
    "بص، أنا مش هألف لك إجابة. قوللي إنت شايف إيه الأول؟",
    "ده سؤال محتاج تفاصيل أكتر. إيه اللي خلاك تسأل؟",
    "مش عارف أجاوب بثقة، ومش هكدب عليك. إيه اللي بتحاول توصله؟",
]

ECHO_LINES = [
    "تمام، «{w}» في دماغي. إيه اللي محتاجه فيها بالظبط؟",
    "خلينا نمسك «{w}» واحدة واحدة. أول خطوة إيه؟",
    "«{w}» دي عايزة قرار عملي. إيه اللي مانعك؟",
    "فهمت، «{w}». إيه اللي مضايقك فيها؟",
    "«{w}» مسجّلة عندي. نبدأ منين؟",
    "أنا معاك في «{w}». تحب رأيي ولا تحب تفضفض الأول؟",
    "«{w}»؟ قوللي أكتر، وأنا أرتّبها معاك.",
]

OPENERS = ["بص، ", "يا سيدي، ", "خد بالك، ", "بصراحة، ", "طب، ", "والله، ", ""]
FOLLOWUPS = [
    "إيه رأيك إنت؟",
    "قوللي أكتر.",
    "وبعدين؟",
    "تحب نكمّل في ده ولا نغير الموضوع؟",
    "إيه اللي جواك دلوقتي؟",
    "وكمّل الحكاية من الآخر.",
    "تحب نرتّبها مع بعض؟",
]

TOPIC_SKIP = set("""
بشتغل بتعرف بدرس بحب بعمل هعمل بتكلم محتاج عايز عاوز ممكن تعمل ايه الحكايه
""".split())

NOT_NAMES = set("""
زهقان تعبان مضايق مبسوط فرحان جعان سهران مشغول فاضي محتار خايف قلقان متوتر اسف اسفة
جاهز جديد هنا ماشي بخير كويس حزين مخنوق وحيد عايز عاوز محتاج راجل ست مشدود مشغول
""".split())

STOPWORDS = set("""
انا انت انتي هو هي احنا انتم هم في من علي عن الي مع ايه ايه ايه ده دي دا كده ازاي ليه
امتي فين مين كام هل يعني بس ولا او ثم لكن لو كان كانت يكون كنت عايز عاوز عايزه محتاج
ممكن لازم جدا خالص كمان برضو اوي اوي حاجه حاجة موضوع كلام دلوقتي النهارده امبارح بكره
اللي اللي عشان علشان كدا كده يبقي يبقى فيه فيها مش مش عارف اقول اقولك قوللي
""".split())


TIME_PATTERNS = [
    r"(الساعه|الوقت|الوقت كام)\s*(كام|ايه|دلوقتي)",
    r"كام الساعه", r"الوقت كام", r"الساعه كام",
]
DATE_PATTERNS = [
    r"(النهارده|اليوم)\s*(كام|ايه)", r"تاريخ النهارده", r"التاريخ كام", r"ايه اليوم",
]
AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
             "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

SHORT_REPLIES = {
    "تمام": ["تمام. في حاجة تانية في دماغك؟", "كويس. كمّل معايا، إيه اللي بعده؟"],
    "ماشي": ["ماشي. قوللي بقى إيه الحكاية."],
    "اوك": ["أوكي. إيه الخطوة اللي بعدها؟"],
    "اوكي": ["أوكي. إيه الخطوة اللي بعدها؟"],
    "اه": ["أه؟ قوللي أكتر بقى، أنا مركز معاك."],
    "ايوه": ["طيب. وإيه كمان؟"],
    "لا": ["لا؟ طيب إيه اللي صح في رأيك؟"],
    "معلش": ["معلش فيك. قوللي إيه اللي حصل."],
    "طيب": ["طيب. إيه اللي جاي في دماغك؟"],
}


class ChatMemory(object):
    """ذاكرة كل شات لوحده: الاسم، آخر الردود، وسياق المحادثة."""

    def __init__(self):
        self.name = ""
        self.topics = deque(maxlen=6)
        self.recent = deque(maxlen=60)
        self.turns = 0
        self.last_intent = ""
        self.history = deque(maxlen=HISTORY_TURNS * 2)

    def to_dict(self):
        return {
            "name": self.name,
            "turns": self.turns,
            "last_intent": self.last_intent,
            "topics": list(self.topics),
            "recent": list(self.recent)[-30:],
            "history": list(self.history)[-HISTORY_TURNS * 2:],
        }

    @classmethod
    def from_dict(cls, data):
        m = cls()
        m.name = data.get("name", "") or ""
        m.turns = int(data.get("turns", 0) or 0)
        m.last_intent = data.get("last_intent", "") or ""
        m.topics = deque([t for t in data.get("topics", []) if isinstance(t, str)][-6:], maxlen=6)
        m.recent = deque(data.get("recent", [])[-60:], maxlen=60)
        m.history = deque(
            (tuple(p) for p in data.get("history", []) if isinstance(p, list) and len(p) == 2),
            maxlen=HISTORY_TURNS * 2,
        )
        return m


def safe_math(expr):
    """حساب بسيط بأمان: أرقام وعمليات بس، مفيش eval."""
    expr = (expr.replace("×", "*").replace("÷", "/").replace("^", "**")
                .replace("٪", "%").replace(",", ""))
    expr = re.sub(r"[^\d\s\.\+\-\*/\(\)%]", "", expr)
    if not re.search(r"\d", expr):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult,
                                                              ast.Div, ast.Mod, ast.Pow)):
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Mod):
                return left % right
            return left ** right
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = walk(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        raise ValueError("unsupported")

    try:
        out = walk(tree)
    except Exception:
        return None
    if isinstance(out, float):
        out = round(out, 6)
        if out == int(out):
            out = int(out)
    return out


class Brain(object):
    """المخ: يختار النية، يمنع التكرار، ويستخدم الموديل لو فيه مفتاح."""

    def __init__(self, name=BOT_NAME, memory_path=MEMORY_FILE, rng=None):
        self.name = name
        self.rng = rng or random.Random()
        self.memory_path = memory_path
        self._intents = [(n, [re.compile(p) for p in pats], reps) for n, pats, reps in INTENTS]
        self.mems = {}
        self.lock = threading.RLock()
        self.llm_failures = 0
        self._load()

    # ------------------------- ذاكرة على الديسك -------------------------
    def _load(self):
        try:
            with open(self.memory_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            for chat_id, data in raw.items():
                self.mems[str(chat_id)] = ChatMemory.from_dict(data)
        except Exception:
            pass

    def _save(self):
        if not self.memory_path:
            return
        try:
            tmp = self.memory_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({k: v.to_dict() for k, v in self.mems.items()}, fh, ensure_ascii=False)
            os.replace(tmp, self.memory_path)
        except Exception:
            pass

    def mem(self, chat_id):
        key = str(chat_id)
        if key not in self.mems:
            self.mems[key] = ChatMemory()
        return self.mems[key]

    # ------------------------------ أدوات ------------------------------
    def _fill(self, template, mem):
        topics = "، ".join(list(mem.topics)[-4:]) if mem.topics else ""
        if not topics:
            topics = "لسه محكيتليش عن شغل أو موضوع معيّن"
        return (template.replace("{bot}", self.name)
                        .replace("{name}", mem.name or "صاحبي")
                        .replace("{topics}", topics))

    def _pick(self, options, mem):
        fresh = [o for o in options if o not in mem.recent]
        choice = self.rng.choice(fresh or list(options))
        mem.recent.append(choice)
        return choice

    def _decorate(self, core, mem, followup=True, opener=True):
        out = core
        if opener and self.rng.random() < 0.28:
            out = self.rng.choice(OPENERS) + out
        if followup and self.rng.random() < 0.35:
            out = out + " " + self.rng.choice(FOLLOWUPS)
        return out

    def _keyword(self, clean):
        words = [w for w in clean.split()
                 if len(w) >= 4 and w not in STOPWORDS and not w.isdigit()]
        if not words:
            return ""
        return max(words, key=len)

    # --------------------------- الموديل (اختياري) ---------------------------
    def _http_json(self, url, payload, headers, timeout=30):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def llm_reply(self, mem, text):
        """لو فيه مفتاح API، خد رد من الموديل. لو فشل، ارجع None ونكمّل محلياً."""
        system = PERSONA.replace("{bot}", self.name)
        turns = list(mem.history)[-HISTORY_TURNS * 2:]
        try:
            if GEMINI_API_KEY:
                contents = []
                for role, body in turns:
                    contents.append({"role": "model" if role == "assistant" else "user",
                                     "parts": [{"text": body}]})
                contents.append({"role": "user", "parts": [{"text": text}]})
                url = ("https://generativelanguage.googleapis.com/v1beta/models/%s"
                       ":generateContent?key=%s" % (GEMINI_MODEL, GEMINI_API_KEY))
                data = self._http_json(
                    url,
                    {"system_instruction": {"parts": [{"text": system}]},
                     "contents": contents,
                     "generationConfig": {"temperature": 0.95, "maxOutputTokens": 400}},
                    {"Content-Type": "application/json"},
                )
                parts = data["candidates"][0]["content"]["parts"]
                out = "".join(p.get("text", "") for p in parts).strip()
                return out or None
            if OPENAI_API_KEY:
                messages = [{"role": "system", "content": system}]
                for role, body in turns:
                    messages.append({"role": role if role in ("user", "assistant") else "user",
                                     "content": body})
                messages.append({"role": "user", "content": text})
                data = self._http_json(
                    OPENAI_BASE_URL + "/chat/completions",
                    {"model": OPENAI_MODEL, "messages": messages,
                     "temperature": 0.95, "max_tokens": 400},
                    {"Content-Type": "application/json",
                     "Authorization": "Bearer " + OPENAI_API_KEY},
                )
                out = (data["choices"][0]["message"]["content"] or "").strip()
                return out or None
        except Exception as exc:
            self.llm_failures += 1
            if self.llm_failures <= 3:
                sys.stderr.write("[sahbi] الموديل مش راد (%s)، هكمّل بالمحرك المحلي\n" % exc)
        return None

    # ---------------------------- الرد الأساسي ----------------------------
    def reply(self, chat_id, text):
        with self.lock:
            mem = self.mem(chat_id)
            mem.turns += 1
            clean = norm(text)
            reply = None

            # بنسجّل المواضيع اللي بيتكلم فيها عشان نفتكرها بعدين
            if not clean.endswith("؟"):
                for word in re.findall(r"[\u0600-\u06FFa-zA-Z]{5,}", clean):
                    if (word not in STOPWORDS and word not in NOT_NAMES
                            and word not in TOPIC_SKIP and word != mem.name
                            and word not in mem.topics):
                        mem.topics.append(word)

            # اسم المستخدم
            name_m = (re.match(r"^(?:انا\s+)?(?:اسمي|ناديني|ناديني)\s+([\u0600-\u06FFa-zA-Z]{2,15})$", clean)
                      or re.match(r"^انا\s+([\u0600-\u06FFa-zA-Z]{2,15})$", clean))
            candidate = name_m.group(1) if name_m else ""
            if candidate and candidate not in STOPWORDS and candidate not in NOT_NAMES:
                if candidate != mem.name:
                    mem.name = candidate
                    reply = self.rng.choice([
                        "تشرّفت يا %s. أنا %s، صاحبك هنا." % (mem.name, self.name),
                        "أهلاً يا %s، اسم جميل. نكمل الكلام يا صاحبي." % mem.name,
                        "تمام يا %s، حفظت الاسم. قوللي إيه اللي في دماغك." % mem.name,
                    ])

            # حساب
            if reply is None and re.fullmatch(r"[\d\s\.\+\-\*/\(\)×÷%\^,]+", clean or "") \
                    and re.search(r"[\+\-\*/×÷]", clean):
                result = safe_math(clean)
                if result is not None:
                    reply = "الحسبة: %s = %s. تحب حاجة تانية؟" % (clean, result)

            # وقت وتاريخ
            if reply is None and any(re.search(p, clean) for p in TIME_PATTERNS):
                now = now_cairo()
                reply = self.rng.choice([
                    "الساعة دلوقتي %s بتوقيت القاهرة." % now.strftime("%I:%M %p").replace("AM", "ص").replace("PM", "م"),
                    "دلوقتي %s يا صاحبي." % now.strftime("%H:%M"),
                ])
            if reply is None and any(re.search(p, clean) for p in DATE_PATTERNS):
                now = now_cairo()
                reply = "النهارده %s %s %s، يوم %s." % (
                    now.day, AR_MONTHS[now.month - 1], now.year, AR_DAYS[now.weekday()])

            # ردود قصيرة
            if reply is None and clean in SHORT_REPLIES:
                reply = self._fill(self._pick(SHORT_REPLIES[clean], mem), mem)

            # النوايا
            pool, allow_follow = None, True
            if reply is None:
                for name, patterns, replies in self._intents:
                    if any(p.search(clean) for p in patterns):
                        if name == "recall" and not mem.topics:
                            replies = ["لسه محكيتليش عن شغل أو موضوع معيّن. إيه اللي شغال عليه دلوقتي؟",
                                       "معرفش عنك غير إنك بتكلمني. قوللي إنت شغال على إيه وأنا أفتكره."]
                        pool = replies
                        allow_follow = name not in ("bye", "thanks", "capabilities", "recall", "plan")
                        reply = self._decorate(self._fill(self._pick(replies, mem), mem),
                                               mem, followup=allow_follow, opener=allow_follow)
                        mem.last_intent = name
                        break

            # سؤال عام أو كلام مفتوح
            if reply is None:
                if clean.endswith("؟") or re.search(r"^(ايه|ليه|ازاي|امتي|فين|مين|كام|هل|ينفع|ممكن)\b", clean):
                    pool = GENERIC_QUESTION
                else:
                    word = self._keyword(clean)
                    pool = [t.replace("{w}", word) for t in ECHO_LINES] if word else \
                        ["قوللي أكتر، أنا سامعك.", "كمّل الحكاية من الأول.",
                         "وأنا فاهمك. إيه اللي بعد كده؟", "طب وإنت حاسس بإيه دلوقتي؟"]
                reply = self._decorate(self._pick(pool, mem), mem, followup=allow_follow)
                mem.last_intent = "open"

            # لو الرد اتكرر حرفياً (حتى بعد التركيب)، نعيد التركيب بمزاج تاني
            if reply in mem.recent:
                for _ in range(10):
                    fresh = pool or GENERIC_QUESTION
                    reply = self._decorate(self._fill(self._pick(fresh, mem), mem),
                                           mem, followup=allow_follow, opener=allow_follow)
                    if reply not in mem.recent:
                        break
            mem.recent.append(reply)

            # سجل المحادثة (للموديل)
            mem.history.append(("user", text))
            mem.history.append(("assistant", reply))
            if mem.turns % 5 == 0:
                self._save()
            return reply

    def reply_smart(self, chat_id, text):
        """يرد بالموديل لو متاح، وإلا بالمحرك المحلي. ده اللي البوت بيستخدمه."""
        with self.lock:
            mem = self.mem(chat_id)
            out = self.llm_reply(mem, text)
            if out:
                out = out.strip()
                if len(out) > 1200:
                    cut = out[:1200].rfind(".")
                    out = out[:cut + 1] if cut > 400 else out[:1200]
                mem.history.append(("user", text))
                mem.history.append(("assistant", out))
                mem.turns += 1
                mem.recent.append(out)
                if mem.turns % 5 == 0:
                    self._save()
                return out
        return self.reply(chat_id, text)


# ------------------------------ البوت نفسه ------------------------------

START_TEXT = (
    "H,R معاك. أنا {bot}، مساعدك الشخصي: بفتكر اللي بتقوله، ألخّص، وأرتّب الخطوات.\n"
    "قوللي إنت شغال على إيه دلوقتي، وأنا أمشي معاك واحدة واحدة.\n"
    "أوامر سريعة: /help، /new نبدأ من الأول، /name اسمك عشان أناديك بيه."
)

HELP_TEXT = (
    "الاستخدام بسيط: اتكلم عادي.\n"
    "قوللي إنت شغال على إيه وأنا أفتكره معاك، اسألني رأي أو ترتيب أو تلخيص، ولو مضايق طلّع اللي جواك.\n"
    "/new نبدأ صفحة جديدة\n"
    "/name اكتب اسمك عشان أناديك بيه\n"
    "/about مين أنا\n"
    "/id رقم الشات ده"
)

ABOUT_TEXT = (
    "أنا {bot}، مساعد شخصي بالكلام: بفتكر، ألخّص، أرتّب خطوات، وأقول رأيي بصراحة.\n"
    "مفيش واجهات جديدة، شات على تيليجرام وخلاص.\n"
    "مش بعمل حجوزات، مش بفتح حسابات، مش بدفع فلوس، ومش بفتوي في الدين."
)

NON_TEXT_REPLIES = [
    "وصلت الصورة، بس أنا لسه بتعلم أشوف. اكتبلي بالكلام وأنا أرد.",
    "ده مش كلام، وأنا بفهم في الكلام بس. قوللي إيه اللي عايزه.",
    "ابعتلي رسالة مكتوبة وأنا معاك على طول.",
]


class Bot(object):
    def __init__(self, transport, brain=None, name=BOT_NAME, min_gap=0.35):
        self.transport = transport
        self.name = name
        self.brain = brain or Brain(name=name)
        self.min_gap = min_gap
        self.seen = deque(maxlen=800)
        self.seen_set = set()
        self.last_sent_at = {}
        self.sent_count = 0

    # ----------------------------- إرسال -----------------------------
    def send(self, chat_id, text):
        for chunk in split_message(text):
            self.transport.call("sendMessage", {
                "chat_id": chat_id,
                "text": chunk,
                "disable_web_page_preview": "true",
            })
            self.sent_count += 1

    def _throttle(self, chat_id):
        last = self.last_sent_at.get(chat_id, 0)
        wait = self.min_gap - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        self.last_sent_at[chat_id] = time.time()

    # --------------------------- معالجة رسالة ---------------------------
    def handle_update(self, update):
        """يرجّع قائمة الردود اللي اتبعتت (مفيدة في الاختبار)."""
        if not isinstance(update, dict):
            return []
        upd_id = update.get("update_id")
        if upd_id is not None:
            if upd_id in self.seen_set:
                return []                     # نفس التحديث وصل مرتين
            self.seen.append(upd_id)
            self.seen_set = set(self.seen)

        msg = update.get("message") or update.get("edited_message") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return []

        text = (msg.get("text") or "").strip()
        if not text:
            if any(k in msg for k in ("sticker", "photo", "voice", "video", "document",
                                      "audio", "video_note", "location", "contact")):
                out = self.brain.rng.choice(NON_TEXT_REPLIES)
                self._throttle(chat_id)
                self.send(chat_id, out)
                return [out]
            return []

        reply = self.answer(chat_id, text)
        self._throttle(chat_id)
        self.send(chat_id, reply)
        return [reply]

    def answer(self, chat_id, text):
        """يرجّع نص الرد من غير ما يبعته (بيستخدمه كمان محوّل واتساب)."""
        low = text.strip()
        cmd = low.split()[0].lower() if low else ""
        if cmd.startswith("/"):
            cmd = cmd.split("@")[0]
        if cmd == "/start":
            return START_TEXT.replace("{bot}", self.name)
        if cmd == "/help":
            return HELP_TEXT.replace("{bot}", self.name)
        if cmd == "/about":
            return ABOUT_TEXT.replace("{bot}", self.name)
        if cmd == "/id":
            return "رقم الشات: %s" % chat_id
        if cmd in ("/new", "/reset"):
            mem = self.brain.mem(chat_id)
            mem.history.clear()
            mem.recent.clear()
            mem.last_intent = ""
            return "تمام، صفحة جديدة. إيه اللي في دماغك؟"
        if cmd == "/name":
            rest = low[len("/name"):].strip()
            if not rest:
                return "اكتب اسمك بعد الأمر كده: /name حسن"
            self.brain.mem(chat_id).name = rest[:20]
            return "تشرّفت يا %s. أنا %s، صاحبك هنا." % (rest[:20], self.name)
        if cmd == "/stats":
            mem = self.brain.mem(chat_id)
            return "كلمتني %s مرة. حالتك في دماغي: %s." % (
                mem.turns, "عندي اسمك" if mem.name else "لسه من غير اسم")
        return self.brain.reply_smart(chat_id, text)


# ------------------------------ التشغيل ------------------------------

def run_polling(bot, transport, max_updates=None):
    """حلقة getUpdates. max_updates موجودة للاختبار بس."""
    offset = None
    handled = 0
    sys.stderr.write("[sahbi] شغال على polling...\n")
    while max_updates is None or handled < max_updates:
        try:
            updates = transport.call("getUpdates", {
                "offset": offset, "timeout": 25,
                "allowed_updates": json.dumps(["message"]),
            }, timeout=40)
        except TelegramError as exc:
            if exc.status == 409:
                sys.stderr.write("[sahbi] تيليجرام رافض: فيه webhook متسجل على نفس التوكن. "
                                 "شغّل deleteWebhook الأول.\n")
            elif exc.status in (401, 404):
                sys.stderr.write("[sahbi] التوكن مرفوض. راجع التوكن من @BotFather.\n")
                time.sleep(10)
                continue
            else:
                sys.stderr.write("[sahbi] مشكلة في الاتصال: %s\n" % exc)
            time.sleep(5)
            continue
        except KeyboardInterrupt:
            return handled
        for upd in updates or []:
            offset = upd.get("update_id", 0) + 1
            handled += 1
            try:
                bot.handle_update(upd)
            except Exception:
                sys.stderr.write("[sahbi] خطأ في تحديث:\n%s\n" % traceback.format_exc())
            if max_updates is not None and handled >= max_updates:
                break
    return handled


def build_webhook_server(bot, port=None):
    """سيرفر HTTP صغير: /health للاستضافة، و /webhook لتيليجرام."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[sahbi] %s\n" % (fmt % args))

        def _reply(self, code, body=b"ok", ctype="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/health", "/healthz"):
                self._reply(200, b'{"status":"ok"}', "application/json")
            else:
                self._reply(404, b"not found")

        def do_POST(self):
            if not self.path.startswith("/webhook"):
                self._reply(404, b"not found")
                return
            if WEBHOOK_SECRET:
                if self.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
                    self._reply(403, b"forbidden")
                    return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                update = json.loads(raw.decode("utf-8"))
            except Exception:
                self._reply(400, b"bad json")
                return
            self._reply(200, b"ok")
            threading.Thread(target=self._work, args=(update,), daemon=True).start()

        def _work(self, update):
            try:
                bot.handle_update(update)
            except Exception:
                sys.stderr.write("[sahbi] خطأ في webhook:\n%s\n" % traceback.format_exc())

    return ThreadingHTTPServer(("0.0.0.0", PORT if port is None else port), Handler)


def public_url():
    if WEBHOOK_URL:
        return WEBHOOK_URL
    for env in ("RENDER_EXTERNAL_URL", "KOYEB_PUBLIC_DOMAIN", "PUBLIC_URL"):
        val = os.environ.get(env, "").strip()
        if val:
            if not val.startswith("http"):
                val = "https://" + val
            return val.rstrip("/")
    return ""


def run_webhook(bot, transport):
    url = public_url()
    server = build_webhook_server(bot)
    if url:
        params = {"url": url + "/webhook", "allowed_updates": json.dumps(["message"])}
        if WEBHOOK_SECRET:
            params["secret_token"] = WEBHOOK_SECRET
        try:
            transport.call("setWebhook", params)
            sys.stderr.write("[sahbi] الـ webhook اتسجل على %s/webhook\n" % url)
        except TelegramError as exc:
            sys.stderr.write("[sahbi] مقدرتش أسجل الـ webhook: %s\n" % exc)
    else:
        sys.stderr.write("[sahbi] مفيش WEBHOOK_URL، السيرفر شغال على البورت بس (مش هيوصل لتليجرام)\n")
    sys.stderr.write("[sahbi] سيرفر webhook شغال على بورت %s\n" % server.server_address[1])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


def main():
    if not BOT_TOKEN:
        sys.stderr.write(
            "محتاج توكن البوت.\n"
            "1) افتح @BotFather في تيليجرام وابعت /newbot\n"
            "2) خد التوكن وشغّل: TELEGRAM_BOT_TOKEN=xxxx python3 sahbi_bot.py\n"
        )
        return 2
    transport = HttpTransport(BOT_TOKEN)
    bot = Bot(transport, Brain(name=BOT_NAME))
    if MODE == "webhook":
        run_webhook(bot, transport)
    else:
        run_polling(bot, transport)
    return 0


if __name__ == "__main__":
    sys.exit(main())
