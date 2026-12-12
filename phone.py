"""Pluto on your phone: send it a message (or a voice note) in Telegram, from anywhere, and it does it on your laptop.

  "Read me my new mails"   "Send me a screenshot"   "Send me my resume"   "Every morning at 8, check my mail"

Off until you connect it in Pluto Control (Settings, Your phone). You make a free Telegram bot of your own and paste its
token; Pluto then shows a code, and only the phone that sends that code can talk to it. Pluto asks Telegram for new
messages (nothing on this PC is opened to the internet). What you write and what Pluto answers goes through Telegram's
servers. In offline mode it doesn't look.

Kept on this PC: cache/phone.json {"token", "bot", "chat", "who"}.
"""
import collections
import http.client
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "cache", "phone.json")
API = "https://api.telegram.org"
TOKEN = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,60}$")
CODE_LASTS, CODE_TRIES = 15 * 60, 5   # seconds a pairing code works, and wrong tries before it stops working
OLD = 5 * 60                          # a message older than this (the laptop was asleep) isn't acted on
ASK_WAIT = 300                        # seconds to answer a question Pluto asks on your phone
LONGEST_NOTE = 90                     # seconds of a voice note
BIGGEST = 45 * 1024 * 1024            # bytes of a file sent to your phone (Telegram's limit is 50 MB)


class Refused(Exception):
    """Telegram doesn't know that token (wrong, or you deleted the bot)."""


class Phone:
    def __init__(self, pluto, api=API, path=FILE, log=lambda *a: None, allowed=lambda: True):
        self.p, self.api, self.path, self.log = pluto, api, path, log
        self.allowed = allowed  # False in offline mode: Pluto doesn't go online
        self.cfg, self.lock = self._load(), threading.Lock()
        self.code, self.code_until, self.tries, self.error, self.turn = "", 0.0, 0, "", 0
        self.last_id = 0  # the number of Pluto's last message (Telegram counts them up): yours is an answer only if it's later

    # ---- what's kept ----
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                c = json.load(f)
            return c if isinstance(c, dict) and TOKEN.match(str(c.get("token", ""))) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.cfg, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError as e:
            self.log("phone: couldn't save", repr(e)[:80])

    # ---- connecting ----
    @property
    def paired(self):
        return bool(self.cfg.get("token") and self.cfg.get("chat"))

    def status(self):
        """For Pluto Control (never the token)."""
        if not self.cfg.get("token"):
            return {"on": False}
        live = self.code if time.time() < self.code_until else ""
        return {"on": True, "paired": self.paired, "bot": self.cfg.get("bot", ""), "who": self.cfg.get("who", ""),
                "code": "" if self.paired else live, "error": self.error}

    def start(self):
        if self.cfg.get("token"):
            self.turn += 1
            threading.Thread(target=self._loop, args=(self.turn,), daemon=True).start()
        return self

    def connect(self, token):
        """You pasted the token of your bot. Returns what's wrong, or '' (then a pairing code is shown)."""
        token = re.sub(r"\s", "", token or "")
        if not TOKEN.match(token):
            return "That doesn't look like a bot token. It's the long line from @BotFather, like 123456789:AAH..."
        try:
            me = self._call("getMe", 15, _token=token)
        except Refused:
            return "Telegram doesn't know that token. Copy it again from @BotFather."
        except OSError:
            return "I can't reach Telegram. Check the internet (some college and office networks block it)."
        self.cfg = {"token": token, "bot": str(me.get("username", ""))}
        self._save()
        self.error = ""
        self.new_code()
        self.start()
        return ""

    def new_code(self):
        self.code, self.code_until, self.tries = f"{secrets.randbelow(10 ** 8):08d}", time.time() + CODE_LASTS, 0
        return self.code

    def disconnect(self):
        """Forget the phone and the bot. (Nothing is left running.)"""
        self.turn += 1
        self.cfg, self.code, self.error = {}, "", ""
        try:
            os.remove(self.path)
        except OSError:
            pass
        self.log("phone: disconnected")

    # ---- talking to Telegram ----
    def _call(self, method, _wait=20, _token="", **params):
        req = urllib.request.Request(f"{self.api}/bot{_token or self.cfg.get('token', '')}/{method}", data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        return self._answer(req, _wait)

    @staticmethod
    def _answer(req, timeout):
        """(Errors never carry the address: the token is in it.)"""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r).get("result")
        except urllib.error.HTTPError as e:
            if e.code in (401, 404):
                raise Refused("Telegram refused the token") from None
            raise OSError(f"Telegram said {e.code}") from None
        except (OSError, ValueError, AttributeError, http.client.HTTPException) as e:  # (the last: the Wi-Fi dropped half way)
            raise OSError(f"can't reach Telegram ({type(e).__name__})") from None

    def _upload(self, method, field, name, data, **params):
        edge = uuid.uuid4().hex
        body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in params.items())
        safe = re.sub(r'[\r\n"\\]', "_", name)
        body += (f'--{edge}\r\nContent-Disposition: form-data; name="{field}"; filename="{safe}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + f"\r\n--{edge}--\r\n".encode()
        req = urllib.request.Request(f"{self.api}/bot{self.cfg.get('token', '')}/{method}", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
        return self._answer(req, 120)

    def send(self, text):
        """A message to your phone. False if it couldn't be sent."""
        text = str(text or "").strip()
        if not self.paired or not text or not self.allowed():  # (offline mode: nothing goes out)
            return False
        try:
            for i in range(0, min(len(text), 12000), 4000):
                got = self._call("sendMessage", 20, chat_id=self.cfg["chat"], text=text[i:i + 4000])
                self.last_id = int((got or {}).get("message_id") or 0) or self.last_id + 1
            return True
        except (OSError, Refused) as e:
            self.log("phone: couldn't send", str(e)[:80])
            return False

    def send_photo(self, png, caption=""):
        if not self.allowed():
            raise OSError("offline mode")
        self._upload("sendPhoto", "photo", "screen.png", png, chat_id=self.cfg["chat"], caption=caption)

    def send_file(self, path):
        if not self.allowed():
            raise OSError("offline mode")
        with open(path, "rb") as f:
            self._upload("sendDocument", "document", os.path.basename(path), f.read(), chat_id=self.cfg["chat"])

    # ---- listening ----
    def _loop(self, turn):
        offset, wait = 0, 2
        while self.turn == turn:
            if not self.allowed():  # offline mode: not online at all
                time.sleep(3)
                continue
            try:
                got = self._call("getUpdates", 65, offset=offset, timeout=50, allowed_updates=["message"]) or []
                wait, self.error = 2, ""
            except Refused:
                self.error = "Telegram refused the bot's token. Connect it again."
                self.log("phone: Telegram refused the token")
                return
            except Exception as e:  # noqa: BLE001  (whatever it was, it tries again: this is the only ear your phone has)
                self.error = "Can't reach Telegram just now."
                if wait == 2:
                    self.log("phone:", str(e)[:80] if isinstance(e, OSError) else type(e).__name__)
                time.sleep(wait)
                wait = min(60, wait * 2)
                continue
            for u in got if isinstance(got, list) else []:
                if not isinstance(u, dict):
                    continue
                offset = max(offset, int(u.get("update_id", 0)) + 1)
                if self.turn != turn:
                    return
                try:
                    self._message(u.get("message") or {})
                except Exception as e:  # noqa: BLE001  (one odd message must never end the listening)
                    self.log("phone: a message failed", repr(e)[:120])

    def _message(self, m):
        chat, who = m.get("chat") or {}, m.get("from") or {}
        if chat.get("type") != "private" or who.get("is_bot") or chat.get("id") != who.get("id"):
            return  # only you, in your own chat with the bot: never a group
        if not self.cfg.get("chat"):
            return self._pair(m, chat["id"], who)
        if chat["id"] != self.cfg["chat"]:
            self.log("phone: a stranger wrote to the bot: ignored")
            return
        late = time.time() - float(m.get("date") or 0)
        if late > OLD:
            self.send("I was off when you sent that, so I didn't do it: "
                      f"\"{str(m.get('text') or 'your voice note')[:80]}\". Send it again if you still want it.")
            return
        threading.Thread(target=self._do, args=(m,), daemon=True).start()

    def _pair(self, m, chat, who):
        said = re.sub(r"\D", "", re.sub(r"^/start\s*", "", str(m.get("text") or "")))
        if not self.code or time.time() > self.code_until or not said:
            return
        if not secrets.compare_digest(said, self.code):
            self.tries += 1
            if self.tries >= CODE_TRIES:
                self.code = ""
                self.log("phone: too many wrong codes")
            return
        self.code = ""
        self.cfg["chat"], self.cfg["who"] = chat, str(who.get("first_name") or "your phone")[:40]
        self._save()
        self.log("phone: connected")
        self.send("Connected! I'm Pluto, on your laptop. Tell me what to do, in writing or with a voice note. For example:\n\n"
                  "Read me my new mails\nSend me a screenshot\nSend me my resume\nRemind me at 6 to call Mom\n\n"
                  "I can only answer while your laptop is on and awake.")

    def _do(self, m):
        text = str(m.get("text") or m.get("caption") or "").strip()[:2000]
        if m.get("voice"):
            text = self._voice_note(m["voice"])
            if text is None:
                return
        if not text:
            self.send("I can read messages and listen to voice notes, but not that yet.")
            return
        self.p.from_phone(re.sub(r"^/(\w+)(?:@\w+)?", r"\1", text), int(m.get("message_id") or 0), bool(m.get("voice")))

    def _voice_note(self, v):
        """A voice note as words, heard on this PC with Pluto's own ears; None (and you're told) if it can't be."""
        if int(v.get("duration") or 0) > LONGEST_NOTE or int(v.get("file_size") or 0) > 5_000_000:
            self.send("That voice note is too long for me. Keep it under a minute and a half.")
            return None
        try:
            where = self._call("getFile", 20, file_id=str(v.get("file_id", ""))) or {}
            req = urllib.request.Request(f"{self.api}/file/bot{self.cfg['token']}/{where.get('file_path', '')}")
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(5_000_000)
        except (OSError, Refused):
            self.send("I couldn't fetch that voice note. Try again, or write it.")
            return None
        fd, path = tempfile.mkstemp(suffix=".oga")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            heard = self.p.hear_note(sound(path))
        except Exception as e:  # noqa: BLE001  (a sound file it can't read)
            self.log("phone: couldn't hear a voice note", repr(e)[:100])
            heard = ""
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if not heard:
            self.send("I couldn't make out that voice note. Try again, or write it.")
            return None
        self.send(f"I heard: \"{heard}\"")
        return heard


def sound(path):
    """A sound file as the ears want it: 16,000 numbers a second. (faster-whisper's own reader doesn't work with the
    newest PyAV, which comes with it.)"""
    import av
    import numpy as np
    out = []
    with av.open(path) as c:
        turn = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in [*c.decode(audio=0), None]:
            out += [f.to_ndarray().reshape(-1) for f in turn.resample(frame)]
    return np.concatenate(out).astype(np.float32) / 32768 if out else np.zeros(0, np.float32)


# ---- things only your phone asks for ----
SCREENSHOT = re.compile(r"(?:please )?(?:(?:send|show|give|take)(?: me)?(?: and send(?: me)?)? )?(?:a |the |my )?(?:screen ?shot|picture of (?:my|the) screen|"
                        r"screen)(?: of (?:my|the) (?:screen|laptop))?(?: please)?")
WANT_FILE = re.compile(r"(?:please )?(?:send|get|give|share) (?:me )?(?:the |my |a )?(?P<what>.{2,60}?)(?: (?P<kind>file|document|pdf|doc|photo|picture))?"
                       r"(?: (?:to my phone|here|please|from (?:my|the) (?:laptop|computer|pc)))*", re.I)
NOT_FILE = re.compile(r"\b(?:mails?|emails?|messages?|news|weather|reminders?|joke|summary|list|link|otp|code|password|whatsapp|telegram|"
                      r"to (?:mom|dad|\w+)|hi|hello|time|update|reply|money)\b", re.I)
SECRET = re.compile(r"passw|secret|credential|(?<![a-z])(?:keys?|pan|pins?|otps?|cvv)(?![a-z])|token|private|wallet|aadha?ar|passport|recovery|"
                    r"backup.?codes?|id_rsa|id_ed25519|login data|cookies|seed.?phrase|\.(?:pem|key|kdbx|pfx|env|ppk|p12)$", re.I)
KIND = re.compile(r"\b(?:files?|documents?|docs?|pdfs?|photos?|pictures?|images?|resume|cv|certificates?|marksheets?|mark sheets?|assignment|presentation|ppts?|"
                  r"spreadsheet|notes|report|invoice|ticket|syllabus|admit card|hall ticket|id card)\b|\.\w{2,4}\b", re.I)
SKIP = {"node_modules", ".git", "appdata", "__pycache__", ".venv", "venv", "site-packages", "$recycle.bin"}


def wanted_file(text):
    """'Send me my resume' -> 'resume'; None if it isn't about a file."""
    t = re.sub(r"\s+", " ", (text or "").strip().rstrip(".!?"))
    m = WANT_FILE.fullmatch(t)
    if not m or not KIND.search(t) or not re.match(r"(?:please )?(?:send|get|give|share) me\b|.*\bfile\b|.*\.\w{2,4}\b", t, re.I) or NOT_FILE.search(m.group("what")):
        return None  # ("give me the cricket score" isn't a file)
    return (m.group("what") + (" " + m.group("kind") if (m.group("kind") or "").lower() in ("pdf", "doc") else "")).strip()


def find_file(what, folders=None, seconds=6.0, only=()):
    """The file you most likely mean, in your Desktop, Documents, Downloads and Pictures: its path, or None. Files that
    look like passwords or keys are never offered. only: the endings it may have (('.pdf', '.docx'))."""
    home = os.path.expanduser("~")
    folders = folders or [x for d in ("Desktop", "Documents", "Downloads", "Pictures", r"OneDrive\Desktop", r"OneDrive\Documents")
                          for x in [os.path.join(home, d)] if os.path.isdir(x)]
    words = [w for w in re.findall(r"[a-z0-9]+", what.lower()) if w not in ("the", "my", "file", "document", "latest", "new", "last", "copy", "of")]
    best, best_at, end, mine = None, 0, time.time() + seconds, os.path.normcase(HERE)
    todo = collections.deque((top, top, 0) for top in folders) if words else ()
    while todo and time.time() < end:  # all the folders a level at a time: what people ask for is hardly ever deep down
        base, top, deep = todo.popleft()
        if best and deep > best_at + 1:
            break
        try:
            inside = list(os.scandir(base))
        except OSError:
            continue
        for e in inside:
            low = e.name.lower()
            try:
                if e.is_dir(follow_symlinks=False):
                    if low not in SKIP and not low.startswith(".") and not getattr(e, "is_junction", bool)() and os.path.normcase(e.path) != mine:  # (nor Pluto's own files)
                        todo.append((e.path, top, deep + 1))
                    continue
                if any(w not in low for w in words) or (only and not low.endswith(only)) or low.startswith("~$") or SECRET.search(e.path[len(top):]):
                    continue
                st = e.stat()
            except OSError:
                continue
            extra = len(low) - sum(map(len, words))  # 'resume.pdf' before 'my old resume draft (3).pdf'
            rank = (low.endswith((".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".jpg", ".png", ".txt")), -(min(extra, 40) // 8), st.st_mtime)
            if st.st_size <= BIGGEST and (best is None or rank > best[0]):
                best, best_at = (rank, e.path), deep if best is None else best_at
    return best[1] if best else None
