"""Minimal Telegram bot client: send messages, files and buttons to ONE chat, read new messages/button taps."""
import html
import json
import time

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def esc(text):
    return html.escape(str(text or ""), quote=False)


def buttons(rows):
    """rows = [[(label, callback_data), ...], ...] -> Telegram inline keyboard JSON."""
    return json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]})


class Bot:
    def __init__(self, token, chat_id):
        self.token, self.chat_id = token, str(chat_id)

    def _call(self, method, files=None, **data):
        r = requests.post(API.format(token=self.token, method=method), data=data, files=files, timeout=60)
        js = r.json()
        if not js.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {js.get('description')}")
        return js["result"]

    def send(self, text, preview=False, markup=None):
        """Send HTML-formatted text, split into Telegram-sized chunks (buttons go on the last chunk)."""
        chunks, cur = [], ""
        for line in str(text).split("\n"):
            if len(cur) + len(line) + 1 > 3900:
                chunks.append(cur)
                cur = ""
            cur += line + "\n"
        if cur.strip():
            chunks.append(cur)
        for i, c in enumerate(chunks):
            extra = {"reply_markup": markup} if markup and i == len(chunks) - 1 else {}
            self._call("sendMessage", chat_id=self.chat_id, text=c, parse_mode="HTML",
                       disable_web_page_preview=str(not preview).lower(), **extra)
            time.sleep(0.4)  # stay well under Telegram's per-chat rate limit

    def send_file(self, path, caption=""):
        with open(path, "rb") as f:
            self._call("sendDocument", files={"document": f}, chat_id=self.chat_id,
                       caption=caption[:1000], parse_mode="HTML")

    def edit(self, message_id, text, markup=None):
        """Replace a message's text (plain) and buttons (None = remove them)."""
        self._call("editMessageText", chat_id=self.chat_id, message_id=message_id, text=text[:4000],
                   disable_web_page_preview="true",
                   reply_markup=markup or json.dumps({"inline_keyboard": []}))

    def answer(self, callback_id, text=""):
        try:
            self._call("answerCallbackQuery", callback_query_id=callback_id, text=text[:180])
        except Exception:
            pass  # too old to answer - harmless

    def updates(self, offset=0):
        return self._call("getUpdates", offset=offset, timeout=0,
                          allowed_updates='["message","callback_query"]')


def find_chat_id(token):
    """After the user sends any message to the bot, return that chat's id."""
    res = requests.get(API.format(token=token, method="getUpdates"), timeout=30).json()
    for u in reversed(res.get("result", [])):
        msg = u.get("message") or {}
        if msg.get("chat", {}).get("id"):
            return msg["chat"]["id"], msg["chat"].get("first_name", "")
    return None, None
