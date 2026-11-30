"""Minimal Telegram bot client: send messages and files to ONE chat, read new messages from it."""
import html
import requests

API = "https://api.telegram.org/bot{token}/{method}"


def esc(text):
    return html.escape(str(text or ""), quote=False)


class Bot:
    def __init__(self, token, chat_id):
        self.token, self.chat_id = token, str(chat_id)

    def _call(self, method, files=None, **data):
        r = requests.post(API.format(token=self.token, method=method), data=data, files=files, timeout=60)
        js = r.json()
        if not js.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {js.get('description')}")
        return js["result"]

    def send(self, text, preview=False):
        """Send HTML-formatted text, split into Telegram-sized chunks."""
        chunks, cur = [], ""
        for line in str(text).split("\n"):
            if len(cur) + len(line) + 1 > 3900:
                chunks.append(cur)
                cur = ""
            cur += line + "\n"
        if cur.strip():
            chunks.append(cur)
        for c in chunks:
            self._call("sendMessage", chat_id=self.chat_id, text=c, parse_mode="HTML",
                       disable_web_page_preview=str(not preview).lower())

    def send_file(self, path, caption=""):
        with open(path, "rb") as f:
            self._call("sendDocument", files={"document": f}, chat_id=self.chat_id,
                       caption=caption[:1000], parse_mode="HTML")

    def updates(self, offset=0):
        return self._call("getUpdates", offset=offset, timeout=0, allowed_updates='["message"]')


def find_chat_id(token):
    """After the user sends any message to the bot, return that chat's id."""
    res = requests.get(API.format(token=token, method="getUpdates"), timeout=30).json()
    for u in reversed(res.get("result", [])):
        msg = u.get("message") or {}
        if msg.get("chat", {}).get("id"):
            return msg["chat"]["id"], msg["chat"].get("first_name", "")
    return None, None
