#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
اختبار محوّل واتساب محلياً: من غير توكن ومن غير إنترنت.
بيقلّد شكل التحديث اللي Meta بتبعته بالظبط.

    python3 test_whatsapp.py
"""

import hashlib
import hmac
import json
import random
import sys
import threading
import time
import urllib.error
import urllib.request

import sahbi_bot as sb
import sahbi_whatsapp as wa

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (("  -> " + extra) if (extra and not cond) else ""))


class FakeSender(object):
    def __init__(self):
        self.sent = []

    def send_text(self, to, body):
        self.sent.append({"to": to, "body": body})
        return {"messages": [{"id": "wamid.TEST"}]}


def payload_for(text, msg_id="wamid.1", sender="201038330322", mtype="text"):
    msg = {"from": sender, "id": msg_id, "timestamp": "1765400000", "type": mtype}
    if mtype == "text":
        msg["text"] = {"body": text}
    elif mtype == "image":
        msg["image"] = {"id": "media1", "mime_type": "image/jpeg"}
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "1234567890",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "201038330322",
                                 "phone_number_id": "PHONE_ID_TEST"},
                    "contacts": [{"profile": {"name": "حسن"}, "wa_id": sender}],
                    "messages": [msg],
                },
            }],
        }],
    }


def post(url, body, headers=None):
    data = json.dumps(body).encode("utf-8") if not isinstance(body, bytes) else body
    req = urllib.request.Request(url, data=data,
                                 headers=headers or {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def main():
    print("== 1. المنطق من غير سيرفر (زي ما Meta بتبعت)")
    sender = FakeSender()
    bot = wa.WhatsAppBot(brain=sb.Brain(memory_path=None, rng=random.Random(5)), sender=sender)
    replies = bot.handle_payload(payload_for("السلام عليكم"))
    check("رسالة نصية اترد عليها", len(replies) == 1 and sb.has_arabic(replies[0]), str(replies))
    check("الرد اتبعت لنفس الرقم", sender.sent and sender.sent[0]["to"] == "201038330322")

    dup = bot.handle_payload(payload_for("السلام عليكم"))       # نفس الـ id
    check("نفس الرسالة مرتين مايتكررش الرد", dup == [], str(dup))

    sender2 = FakeSender()
    bot2 = wa.WhatsAppBot(brain=sb.Brain(memory_path=None, rng=random.Random(6)), sender=sender2)
    out = bot2.handle_payload(payload_for("", mtype="image", msg_id="wamid.img"))
    check("صورة: رد لطيف", len(out) == 1 and sb.has_arabic(out[0]))

    status_only = {"object": "whatsapp_business_account",
                   "entry": [{"changes": [{"field": "messages", "value": {
                       "statuses": [{"id": "wamid.x", "status": "read"}]}}]}]}
    check("تحديث حالة (مش رسالة) مايردش", bot2.handle_payload(status_only) == [])
    check("payload غريب مايكسرش", bot2.handle_payload({"object": "page"}) == [])

    print("== 2. سيرفر الـ webhook")
    wa.VERIFY_TOKEN = "sahbi-verify"
    wa.APP_SECRET = "test-secret"
    sender3 = FakeSender()
    bot3 = wa.WhatsAppBot(brain=sb.Brain(memory_path=None, rng=random.Random(8)), sender=sender3)
    server = wa.build_server(bot3, port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.3)
    base = "http://127.0.0.1:%d" % port

    code, body = 0, ""
    with urllib.request.urlopen(base + "/health", timeout=5) as r:
        code, body = r.status, r.read().decode()
    check("/health شغال", code == 200 and "ok" in body, body)

    with urllib.request.urlopen(base + "/webhook?hub.mode=subscribe&hub.verify_token=sahbi-verify"
                                "&hub.challenge=12345", timeout=5) as r:
        code, body = r.status, r.read().decode()
    check("التحقق من الـ webhook بيرجّع الـ challenge", code == 200 and body == "12345", body)

    try:
        urllib.request.urlopen(base + "/webhook?hub.mode=subscribe&hub.verify_token=wrong-token"
                               "&hub.challenge=12345", timeout=5)
        wrong = 200
    except urllib.error.HTTPError as exc:
        wrong = exc.code
    check("توكن تحقق غلط مرفوض", wrong == 403, str(wrong))

    body_obj = payload_for("ازيك يا صاحبي", msg_id="wamid.srv")
    raw = json.dumps(body_obj).encode("utf-8")
    sig = "sha256=" + hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
    code, _ = post(base + "/webhook", raw, {"Content-Type": "application/json",
                                            "X-Hub-Signature-256": sig})
    time.sleep(0.4)
    check("رسالة موقعة صح اتقبلت", code == 200, str(code))
    check("الرد اتبعت من السيرفر", len(sender3.sent) == 1, str(sender3.sent))

    code, _ = post(base + "/webhook", raw, {"Content-Type": "application/json",
                                            "X-Hub-Signature-256": "sha256=bad"})
    check("توقيع غلط مرفوض", code == 403, str(code))

    server.shutdown()

    print("== 3. من غير بيانات اعتماد")
    wa.WHATSAPP_TOKEN = ""
    wa.PHONE_NUMBER_ID = ""
    check("main بيرجع 2 من غير توكن", wa.main() == 2)

    print("\n== محادثة واتساب تجريبية ==")
    sender4 = FakeSender()
    bot4 = wa.WhatsAppBot(brain=sb.Brain(memory_path=None, rng=random.Random(12)), sender=sender4)
    for i, line in enumerate(["السلام عليكم", "اسمي حسن", "أنا زهقان النهارده",
                              "قولي نكتة", "شكراً يا صاحبي"], start=1):
        bot4.handle_payload(payload_for(line, msg_id="wamid.chat%d" % i))
    for item in sender4.sent:
        print("→ %s: %s" % (item["to"], item["body"].replace("\n", " ")))

    print("\n" + "=" * 50)
    print("نجح %d، فشل %d" % (len(PASS), len(FAIL)))
    if FAIL:
        print("اللي فشل: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
