#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
نفس بوت «صاحبي» على WhatsApp Cloud API (Meta).
نفس المخ والردود اللي في sahbi_bot.py، بس المدخل والمخرج واتساب.

المطلوب منك قبل التشغيل (كلها من لوحة Meta، مش من الكود):
    WHATSAPP_TOKEN             توكن وصول (System User token دائم أو مؤقت)
    WHATSAPP_PHONE_NUMBER_ID   Phone number ID من WhatsApp > API Setup
    WHATSAPP_VERIFY_TOKEN      كلمة سر من عندك، بتتحط في إعدادات الـ webhook
    WHATSAPP_APP_SECRET        (اختياري بس مهم) سر التطبيق، بيتحقق من إن الرسالة من Meta

التشغيل:
    WHATSAPP_TOKEN=... WHATSAPP_PHONE_NUMBER_ID=... WHATSAPP_VERIFY_TOKEN=... \
    WHATSAPP_APP_SECRET=... python3 sahbi_whatsapp.py

اختبار محلي من غير إنترنت:
    python3 test_whatsapp.py
"""

import hashlib
import hmac
import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sahbi_bot as sb

GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v26.0").strip()
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "").strip()
PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "sahbi-verify").strip()
APP_SECRET = os.environ.get("WHATSAPP_APP_SECRET", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
WA_TEXT_LIMIT = 4000

NON_TEXT_REPLIES = [
    "وصلت، بس أنا بفهم في الكلام المكتوب بس. اكتبلي وأنا أرد عليك.",
    "ابعتلي رسالة مكتوبة وأنا معاك على طول.",
]


class WhatsAppSender(object):
    """إرسال رسالة نصية عن طريق Graph API."""

    def __init__(self, token=None, phone_number_id=None, version=None):
        self.token = token if token is not None else WHATSAPP_TOKEN
        self.phone_number_id = phone_number_id if phone_number_id is not None else PHONE_NUMBER_ID
        self.version = version or GRAPH_VERSION
        self.sent = []

    def send_text(self, to, body):
        url = "https://graph.facebook.com/%s/%s/messages" % (self.version, self.phone_number_id)
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": False, "body": body[:WA_TEXT_LIMIT]},
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.token,
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        self.sent.append({"to": to, "body": body})
        return out


class WhatsAppBot(object):
    """بيربط رسائل واتساب بالمخ بتاع البوت."""

    def __init__(self, brain=None, sender=None, name=sb.BOT_NAME):
        self.brain = brain or sb.Brain(name=name)
        self.sender = sender or WhatsAppSender()
        self.seen = []
        self.seen_set = set()
        self.replies = []      # آخر الردود، مفيدة في الاختبار

    def _seen(self, msg_id):
        if not msg_id:
            return False
        if msg_id in self.seen_set:
            return True
        self.seen.append(msg_id)
        if len(self.seen) > 500:
            drop = self.seen.pop(0)
            self.seen_set.discard(drop)
        self.seen_set.add(msg_id)
        return False

    # ------------------------- استقبال تحديث Meta -------------------------
    def handle_payload(self, payload):
        """بيرجّع قائمة الردود اللي اتبعتت. بيرفض التحديثات المكررة."""
        replies = []
        if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
            return replies
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for msg in value.get("messages") or []:
                    if self._seen(msg.get("id")):
                        continue
                    try:
                        reply = self.handle_message(msg)
                    except Exception:
                        sys.stderr.write("[whatsapp] خطأ في رسالة:\n%s\n" % traceback.format_exc())
                        continue
                    if reply:
                        replies.append(reply)
        return replies

    def handle_message(self, msg):
        sender_id = msg.get("from")
        if not sender_id:
            return None
        mtype = msg.get("type")
        if mtype == "text":
            text = ((msg.get("text") or {}).get("body") or "").strip()
            if not text:
                return None
        elif mtype in ("button", "interactive"):
            text = json.dumps(msg.get(mtype), ensure_ascii=False)
            text = "اختيار"
        else:
            reply = self.brain.rng.choice(NON_TEXT_REPLIES)
            self.sender.send_text(sender_id, reply)
            self.replies.append(reply)
            return reply
        reply = self.brain.reply_smart(sender_id, text)
        self.sender.send_text(sender_id, reply)
        self.replies.append(reply)
        return reply


def valid_signature(raw_body, header_value, app_secret):
    """التحقق من X-Hub-Signature-256 اللي Meta بتبعته."""
    if not app_secret:
        return True
    if not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value.split("=", 1)[1])


def build_server(bot, port=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[whatsapp] %s\n" % (fmt % args))

        def _reply(self, code, body=b"ok", ctype="text/plain; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path in ("/", "/health", "/healthz"):
                self._reply(200, '{"status":"ok"}', "application/json")
                return
            if parsed.path.startswith("/webhook"):
                mode = (qs.get("hub.mode") or [""])[0]
                token = (qs.get("hub.verify_token") or [""])[0]
                challenge = (qs.get("hub.challenge") or [""])[0]
                if mode == "subscribe" and token == VERIFY_TOKEN:
                    self._reply(200, challenge)
                else:
                    self._reply(403, "forbidden")
                return
            self._reply(404, "not found")

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            if not parsed.path.startswith("/webhook"):
                self._reply(404, "not found")
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            if not valid_signature(raw, self.headers.get("X-Hub-Signature-256"), APP_SECRET):
                self._reply(403, "bad signature")
                return
            self._reply(200, "EVENT_RECEIVED")
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                return
            threading.Thread(target=bot.handle_payload, args=(payload,), daemon=True).start()

    return ThreadingHTTPServer(("0.0.0.0", PORT if port is None else port), Handler)


def main():
    missing = [n for n, v in (("WHATSAPP_TOKEN", WHATSAPP_TOKEN),
                              ("WHATSAPP_PHONE_NUMBER_ID", PHONE_NUMBER_ID)) if not v]
    if missing:
        sys.stderr.write(
            "ناقص: %s\n"
            "هاتهم من developers.facebook.com > تطبيقك > WhatsApp > API Setup.\n"
            "وبعدين شغّل: WHATSAPP_TOKEN=... WHATSAPP_PHONE_NUMBER_ID=... "
            "WHATSAPP_VERIFY_TOKEN=sahbi-verify python3 sahbi_whatsapp.py\n" % ", ".join(missing)
        )
        return 2
    if not APP_SECRET:
        sys.stderr.write("[whatsapp] تحذير: مفيش WHATSAPP_APP_SECRET، يعني مش بنتحقق "
                         "إن الرسالة جاية من Meta فعلاً.\n")
    bot = WhatsAppBot(brain=sb.Brain(name=sb.BOT_NAME))
    server = build_server(bot)
    sys.stderr.write("[whatsapp] شغال على بورت %s، الـ webhook على /webhook\n"
                     % server.server_address[1])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
