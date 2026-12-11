# Vercel serverless entry for the H,R Telegram bot (webhook mode).
# Telegram -> https://<app>.vercel.app/api/webhook
import json
import os
import sys
from http.server import BaseHTTPRequestHandler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sahbi_bot as sb  # noqa: E402

_start_override = os.environ.get("START_TEXT", "").strip()
if _start_override:
    sb.START_TEXT = _start_override

_bot = None


def get_bot():
    global _bot
    if _bot is None:
        _bot = sb.Bot(sb.HttpTransport(sb.BOT_TOKEN), sb.Brain(name=sb.BOT_NAME))
    return _bot


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, body=b"ok", ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not sb.BOT_TOKEN:
            self._send(500, b'{"status":"no-token"}', "application/json")
            return
        self._send(200, b'{"status":"ok"}', "application/json")

    def do_POST(self):
        if sb.WEBHOOK_SECRET:
            if self.headers.get("X-Telegram-Bot-Api-Secret-Token") != sb.WEBHOOK_SECRET:
                self._send(403, b"forbidden")
                return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            update = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send(400, b"bad json")
            return
        try:
            # synchronous on purpose: serverless freezes the function after the response
            get_bot().handle_update(update)
        except Exception as exc:  # never let Telegram see a 500
            sys.stderr.write("[sahbi] webhook error: %r\n" % (exc,))
        self._send(200, b"ok")
