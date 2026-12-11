# Vercel serverless entry for the Telegram bots.
#  - default mode: the H,R assistant bot (see sahbi_bot.py)
#  - RELAY_MODE=1: a plain relay bot. Messages from anyone are forwarded to
#    OWNER_CHAT_ID; the owner replies to the forwarded message and the reply
#    goes back to the original sender. No storage needed: the sender id
#    travels inside the forwarded text.
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sahbi_bot as sb  # noqa: E402

RELAY = os.environ.get("RELAY_MODE", "").strip().lower() in ("1", "true", "yes", "on")
OWNER = os.environ.get("OWNER_CHAT_ID", "").strip()
ID_RE = re.compile(r"id:(-?\d+)")

# the relay bot keeps the original wording; overrides apply to the assistant bot only
if not RELAY:
    _start_override = os.environ.get("START_TEXT", "").strip()
    if _start_override:
        sb.START_TEXT = _start_override

_bot = None
_transport = None


def get_bot():
    global _bot
    if _bot is None:
        _bot = sb.Bot(sb.HttpTransport(sb.BOT_TOKEN), sb.Brain(name=sb.BOT_NAME))
    return _bot


def get_transport():
    global _transport
    if _transport is None:
        _transport = sb.HttpTransport(sb.BOT_TOKEN)
    return _transport


def _send(chat_id, text):
    try:
        get_transport().call("sendMessage", {"chat_id": chat_id, "text": text})
    except Exception as exc:
        sys.stderr.write("[relay] send failed: %r\n" % (exc,))


def handle_relay(update):
    msg = update.get("message") or update.get("edited_message") or {}
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id", "") or "")
    if not chat_id:
        return
    text = (msg.get("text") or msg.get("caption") or "").strip()
    frm = msg.get("from") or {}
    name = " ".join(p for p in (frm.get("first_name"), frm.get("last_name")) if p) or "مستخدم"
    uname = frm.get("username")

    if not OWNER:
        if text.startswith("/start"):
            _send(chat_id, sb.START_TEXT.replace("{bot}", sb.BOT_NAME))
        _send(chat_id, "chat_id: %s" % chat_id)
        return

    if chat_id == OWNER:
        reply_to = msg.get("reply_to_message") or {}
        match = ID_RE.search(reply_to.get("text") or "")
        if text.startswith("/start"):
            _send(OWNER, "أهلاً بيك. أي رسالة من حد هتوصلك هنا، وترد عليها بالـreply وهي هتتبعت لصاحبها.")
            return
        if match and text:
            target = match.group(1)
            _send(target, text)
            _send(OWNER, "تم الإرسال ✅")
            return
        _send(OWNER, "للرد على حد، اعمل reply على الرسالة اللي جاتلك منه.")
        return

    who = name + ((" (@" + uname + ")") if uname else "")
    body = "رسالة من: %s\nid:%s\n\n%s" % (who, chat_id, text or "[مرفق أو رسالة من غير نص]")
    _send(OWNER, body)
    _send(chat_id, "وصلت رسالتك ✅")


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_response(self, code, body=b"ok", ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not sb.BOT_TOKEN:
            self._send_response(500, b'{"status":"no-token"}', "application/json")
            return
        self._send_response(200, b'{"status":"ok"}', "application/json")

    def do_POST(self):
        if sb.WEBHOOK_SECRET:
            if self.headers.get("X-Telegram-Bot-Api-Secret-Token") != sb.WEBHOOK_SECRET:
                self._send_response(403, b"forbidden")
                return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            update = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_response(400, b"bad json")
            return
        try:
            # synchronous on purpose: serverless freezes the function after the response
            if RELAY:
                handle_relay(update)
            else:
                get_bot().handle_update(update)
        except Exception as exc:
            sys.stderr.write("[webhook] error: %r\n" % (exc,))
        self._send_response(200, b"ok")
