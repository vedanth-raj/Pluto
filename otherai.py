"""A backup AI of your own choosing (Pluto Control, Settings, Brain): it answers when Google's free AI is busy or at its
daily limit, or, if you like, all the time. Any service that speaks the usual "OpenAI" way works: OpenRouter (many free
models), Groq, OpenAI, DeepSeek, Mistral, or LM Studio on this PC.

Off until you add one. What you ask then goes to that service (with your own key), as it goes to Google otherwise: your
words, the last few lines of the conversation and what Pluto is told about you. Tasks on the screen still use Gemini or
the offline brain. In offline mode only one on this PC (LM Studio) is used.

Kept on this PC: cache/other_ai.json {"url", "model", "key", "first"}. The key goes only to that service: never to the
page, the log, or anywhere a link might lead (no redirects are followed).
"""
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "cache", "other_ai.json")
SERVICES = [("OpenRouter (many free models)", "https://openrouter.ai/api/v1"), ("Groq (free, fast)", "https://api.groq.com/openai/v1"),
            ("OpenAI", "https://api.openai.com/v1"), ("DeepSeek", "https://api.deepseek.com/v1"), ("Mistral", "https://api.mistral.ai/v1"),
            ("LM Studio on this PC", "http://127.0.0.1:1234/v1")]
LOCAL = re.compile(r"^http://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:/|$)", re.I)
REST = {429: 60, 500: 20, 502: 20, 503: 30, 504: 20}  # seconds it's left alone after these
REFUSED_FOR = 3600


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # (the key would go along to wherever it points)
        return None


def tidy_url(url):
    """'https://api.groq.com/openai/v1/chat/completions/' -> 'https://api.groq.com/openai/v1'; '' if it isn't one Pluto
    may use (only https, or http on this PC)."""
    u = (url or "").strip().rstrip("/")
    u = re.sub(r"/(?:chat/completions|completions|models)$", "", u)
    p = urllib.parse.urlparse(u)
    if not p.netloc or p.username or p.password or not (p.scheme == "https" or LOCAL.match(u)):
        return ""
    return u


def service_name(url):
    return next((name for name, u in SERVICES if u == url), urllib.parse.urlparse(url).netloc if url else "")


def text_of(answer):
    """The words of a chat answer: plain text or a list of parts; a reasoning model's <think> part left out."""
    msg = ((answer.get("choices") or [{}])[0].get("message") or {}) if isinstance(answer, dict) else {}
    c = msg.get("content")
    if isinstance(c, list):
        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return re.sub(r"<think>.*?</think>", "", c or "", flags=re.S).strip()


class Other:
    def __init__(self, path=FILE, log=lambda *a: None, opener=None):
        self.path, self.log = path, log
        self.open = (opener or urllib.request.build_opener(_NoRedirect)).open
        self.lock = threading.Lock()
        self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""

    # ---- what's saved ----
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) and tidy_url(d.get("url")) and d.get("model") else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)

    def status(self):
        """For Pluto Control: never the key itself."""
        d = self.load()
        refused = self.refused_at and time.time() - self.refused_at < REFUSED_FOR
        return {"on": bool(d), "url": d.get("url", ""), "model": d.get("model", ""), "first": bool(d.get("first")), "key": bool(d.get("key")),
                "service": service_name(d.get("url", "")), "problem": "it refused the key" if refused else self.problem}

    def save(self, url, model, key="", first=False, check=True):
        """Add it, or change it. '' when it worked, else what's wrong (said to you)."""
        u, model, key = tidy_url(url), str(model or "").strip()[:120], str(key or "").strip()
        if not u:
            return "That address won't do: it must start with https:// (or be on this PC)."
        if not model or re.search(r"\s", model):
            return "Type the model's name (press Find models to see them)."
        old = self.load()
        same_place = old and urllib.parse.urlparse(old["url"]).netloc == urllib.parse.urlparse(u).netloc
        if not key and same_place:
            key = old.get("key", "")  # (the saved key stays, for the same service only)
        if not key and not LOCAL.match(u):
            return "Paste the API key from that service."
        if key and not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
            return "That doesn't look like an API key."
        d = {"url": u, "model": model, "key": key, "first": bool(first)}
        if check:
            self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""
            got = self._ask(d, [{"role": "user", "content": "Say OK."}], 20, 30)
            if got is None:
                return self.problem or "It didn't answer. Check the model's name and the key."
        with self.lock:
            self._write(d)
        self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""
        self.log("backup AI added", service_name(u), model)
        return ""

    def remove(self):
        with self.lock:
            try:
                os.remove(self.path)
            except OSError:
                pass

    def models(self, url, key=""):
        """The models the service has (for the list to pick from): [] if it won't say."""
        u, old = tidy_url(url), self.load()
        if not u:
            return []
        if not key and old and urllib.parse.urlparse(old["url"]).netloc == urllib.parse.urlparse(u).netloc:
            key = old.get("key", "")
        req = urllib.request.Request(u + "/models", headers={"Authorization": f"Bearer {key}"} if key else {})
        try:
            with self.open(req, timeout=15) as r:
                data = json.loads(r.read(4_000_000) or b"{}")
        except (OSError, ValueError, urllib.error.URLError):
            return []
        items = data.get("data") if isinstance(data, dict) else data
        names = [str(x.get("id", "")) for x in items or [] if isinstance(x, dict) and x.get("id")]
        free = [n for n in names if n.endswith(":free")]  # (OpenRouter's free ones first)
        return (free + [n for n in names if n not in free])[:400]

    # ---- asking it ----
    def first(self):
        return bool(self.load().get("first"))

    def ready(self, offline=False):
        """Can it be asked now? (added, not resting after a failure, its key not refused, and in offline mode only on this PC)"""
        d = self.load()
        if not d or time.time() < self.rest_until or (self.refused_at and time.time() - self.refused_at < REFUSED_FOR):
            return False
        return not offline or bool(LOCAL.match(d["url"]))

    def ask(self, system, history, question, most=300, wait=15):
        """Its answer, or None. history: [(role 'user' or 'model', text)]."""
        d = self.load()
        if not d:
            return None
        msgs = [{"role": "system", "content": system}] + [{"role": "assistant" if r == "model" else "user", "content": t} for r, t in history]
        return self._ask(d, msgs + [{"role": "user", "content": question}], most, wait)

    def _ask(self, d, msgs, most, wait):
        body = {"model": d["model"], "messages": msgs, "max_tokens": most, "temperature": 0.6}
        headers = {"Content-Type": "application/json"}
        if d.get("key"):
            headers["Authorization"] = f"Bearer {d['key']}"
        if "openrouter.ai" in d["url"]:
            headers.update({"HTTP-Referer": "https://github.com/vedanth-raj/Pluto", "X-Title": "Pluto"})
        for tries in range(2):
            req = urllib.request.Request(d["url"] + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
            try:
                with self.open(req, timeout=wait) as r:
                    text = text_of(json.loads(r.read(2_000_000) or b"{}"))
                if text:
                    self.problem = ""
                    return text
                self.problem = "it gave an empty answer"
                return None
            except urllib.error.HTTPError as e:
                if e.code == 400 and tries == 0:  # some newer models refuse max_tokens or temperature: once more without them
                    body = {"model": d["model"], "messages": msgs}
                    continue
                self._failed(e.code)
                return None
            except (OSError, ValueError) as e:
                self.log("backup AI", type(e).__name__)
                self.problem, self.rest_until = "it didn't answer in time", time.time() + 20
                return None
        return None

    def _failed(self, code):
        self.log("backup AI", "http", code)
        if code in (401, 403):
            self.refused_at, self.problem = time.time(), "it refused the key"
        elif code == 402:
            self.problem, self.rest_until = "it says there's no credit left on that account", time.time() + 600
        elif code == 404:
            self.problem, self.rest_until = "it doesn't have that model", time.time() + 600
        else:
            self.problem, self.rest_until = "it's busy" if code == 429 else "it failed", time.time() + REST.get(code, 20)
