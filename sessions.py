"""Pluto's conversation history (the History list in Pluto Control).

One JSON file per conversation in history/ inside Pluto's folder. It never leaves this PC. A conversation ends when
you say bye (or press New chat), or after 15 quiet minutes; the next thing you say starts a new one. Saving can be
turned off, and everything cleared, in Pluto Control.

File: history/<YYYYMMDD-HHMMSS>.json = {"id", "started", "last", "title", "ended"?,
                                        "messages": [{"t", "who": "you"|"pluto", "text", "via": "voice"|"typed"}]}
"""
import glob
import json
import os
import re
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "history")
IDLE = 15 * 60
LONGEST = 500  # messages in one conversation; then a new one starts (each message rewrites the whole file)
ID =re.compile(r"^\d{8}-\d{6}(?:-\d{1,3})?$")  # only names Pluto made itself (no paths)


# Words that don't help find anything ("what did I tell you about the guitar?" is a search for "guitar")
_PLAIN = set("""a about again all also am an and any anything are as ask asked at be been before being but by can chat chatted
could day days did discuss discussed do does doing done earlier find for friday from had has have he her him his how i if in is
it its just know last like look me mention mentioned monday month more morning my name night of on once one or other our out
pluto previous previously remember said saturday say saying she should so some something speak spoke suggest suggested sunday
talk talked talking tell telling than that the their them then there these they thing things think this those thursday time to
today told tuesday up us was we wednesday week weeks were what when where which who why will with would yesterday you your
conversation conversations ago""".split())


def stems(text):
    """The words worth searching for, cut short so 'movies' finds 'movie' and 'learning' finds 'learned'."""
    out = set()
    for w in re.findall(r"(?:[^\W_]|[ऀ-ॣఀ-౿]){3,}", str(text or "").lower()):  # (Hindi and Telugu vowel signs too)
        if w not in _PLAIN:
            w = w.rstrip("s")
            w = re.sub(r"(?:ing|ed)$", "", w) if len(w) > 5 else w
            out.add(w[:5].rstrip("eiy") or w)
    return out


DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
NUMBER = {"a": 1, "one": 1, "two": 2, "couple of": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "few": 4}


def when(text, now=None):
    """The time a question is about: 'yesterday', 'last week', 'on Monday', 'three days ago' -> (from, to) in seconds,
    or None when it doesn't say."""
    t, now = str(text or "").lower(), now or time.time()
    d = time.localtime(now)
    midnight = time.mktime((d.tm_year, d.tm_mon, d.tm_mday, 0, 0, 0, 0, 0, -1))
    day = 86400
    if re.search(r"\byesterday\b|\blast (?:night|evening)\b", t):
        return midnight - day, midnight + (6 * 3600 if "night" in t else 0)
    if re.search(r"\b(?:today|this (?:morning|afternoon|evening)|tonight|earlier today)\b", t):
        return midnight, now
    m = re.search(r"\b(\d{1,2}|a|one|two|three|four|five|six|seven|couple of|few) (day|week|month)s? (?:ago|back)\b", t)
    if m:
        n = (int(m.group(1)) if m.group(1).isdigit() else NUMBER[m.group(1)]) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        loose = {"day": 0, "week": 3, "month": 10}[m.group(2)] + (2 if m.group(1) == "few" else 0)
        return midnight - (n + loose) * day, min(now, midnight - (n - loose - 1) * day)
    if re.search(r"\b(?:last|past|this) week\b", t):
        return midnight - 13 * day if "last week" in t else midnight - 7 * day, now
    if re.search(r"\b(?:last|past|this) month\b", t):
        return midnight - 60 * day if "last month" in t else midnight - 31 * day, now
    m = re.search(r"\b(" + "|".join(DAYS) + r")\b", t)
    if m:
        back = (d.tm_wday - DAYS.index(m.group(1))) % 7 or 7
        return midnight - back * day, midnight - (back - 1) * day
    return None


class Sessions:
    def __init__(self, folder=DIR, enabled=lambda: True, online=lambda: False):
        self.dir, self.enabled, self.lock, self.cur = folder, enabled, threading.Lock(), None
        self.online = online  # is Pluto allowed online now? (what you say in offline mode is marked by its absence)

    def _path(self, sid):
        return os.path.join(self.dir, sid + ".json")

    def _fresh(self, now):
        base = sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        n = 1
        while os.path.exists(self._path(sid)):
            sid, n = f"{base}-{n}", n + 1
        return {"id": sid, "started": now, "last": now, "title": "", "messages": []}

    def _save(self, c):
        """Write to disk, but only conversations where you said something (a stray 'Yes?' is not worth keeping)."""
        if not self.enabled() or not any(m["who"] == "you" for m in c["messages"]):
            return
        try:
            os.makedirs(self.dir, exist_ok=True)
            tmp = self._path(c["id"]) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False)
            os.replace(tmp, self._path(c["id"]))
        except OSError:
            pass

    def _load(self, sid):
        if not ID.match(str(sid or "")):
            return None
        with self.lock:
            if self.cur and self.cur["id"] == sid:
                return json.loads(json.dumps(self.cur))
        try:
            with open(self._path(sid), encoding="utf-8") as f:
                c = json.load(f)
            return c if isinstance(c, dict) and isinstance(c.get("messages"), list) else None
        except (OSError, ValueError):
            return None

    def add(self, who, text, via="voice"):
        """Record one message. Returns (conversation id, True if this message started a new conversation)."""
        now = time.time()
        with self.lock:
            c = self.cur
            new = c is None or now - c["last"] > IDLE or (c.get("ended") and who == "you") or \
                (who == "you" and len(c["messages"]) >= LONGEST)
            if new:
                c = self.cur = self._fresh(now)
            m = {"t": round(now, 1), "who": who, "text": str(text)[:4000], "via": via}
            if self.online():
                m["on"] = 1  # not said in offline mode: Pluto may look it up later with the online brain
            c["messages"].append(m)
            c["last"] = now
            if who == "you" and not c["title"]:
                c["title"] = str(text).strip()[:80]
            self._save(c)
            return c["id"], new

    def unsay(self, text):
        """That line turned out to be talk nearby (a film, other people): take its words out of the history. The line itself
        stays, empty, so Pluto Control's count of the messages it has shown still fits."""
        with self.lock:
            for m in reversed(self.cur["messages"] if self.cur else []):
                if m["who"] == "you" and m["text"] == str(text)[:4000]:
                    m["text"] = "(talk nearby)"
                    if self.cur["title"] == str(text).strip()[:80]:
                        self.cur["title"] = ""  # the next thing you say names the conversation
                    self._save(self.cur)
                    return

    def end(self):
        """You said bye: the next thing you say starts a new conversation (Pluto's own late news still joins this one)."""
        with self.lock:
            if self.cur:
                self.cur["ended"] = True
                self._save(self.cur)

    def new(self):
        """New chat: start fresh with the very next message."""
        self.end()
        with self.lock:
            self.cur = None

    def current_id(self):
        with self.lock:
            return self.cur["id"] if self.cur else None

    def current(self, start=0):
        """(id, messages from index start) of the conversation going on now."""
        with self.lock:
            if not self.cur:
                return None, []
            return self.cur["id"], list(self.cur["messages"][start:])

    def get(self, sid):
        return self._load(sid)

    def resume(self, sid):
        """Carry on an old conversation (Continue in Pluto Control). Returns it, or None."""
        c = self._load(sid)
        if not c:
            return None
        c.pop("ended", None)
        c["last"] = time.time()
        with self.lock:
            if self.cur and self.cur["id"] != sid:
                self.cur["ended"] = True
                self._save(self.cur)
            self.cur = c
        return c

    def list(self, query="", limit=200):
        """Newest first: [{id, title, started, last, count, live}]. query searches every message."""
        q, out = str(query or "").lower().strip()[:100], []
        live = self.current_id()

        def changed(path):
            try:
                return os.path.getmtime(path)
            except OSError:
                return 0.0
        # newest saved first, so without a search only the newest `limit` files are read (months of chats stay quick)
        for path in sorted(glob.glob(os.path.join(self.dir, "*.json")), key=changed, reverse=True):
            if not q and len(out) >= limit:
                break
            c = self._load(os.path.basename(path)[:-5])
            if not c:
                continue
            if q and q not in c.get("title", "").lower() and not any(q in str(m.get("text", "")).lower() for m in c["messages"]):
                continue
            first = next((m["text"] for m in c["messages"] if m.get("who") == "you"), "")
            out.append({"id": c["id"], "title": c.get("title") or first[:80] or "(no words)", "started": c.get("started", 0),
                        "last": c.get("last", 0), "count": len(c["messages"]), "live": c["id"] == live and not c.get("ended")})
        out.sort(key=lambda s: s["last"], reverse=True)
        return out[:limit]

    def recall(self, what="", since=0.0, until=None, online=True, limit=8):
        """What you and Pluto said about something in earlier conversations (not the one going on now):
        ([{'t', 'you', 'pluto'}], oldest). The best matches, oldest first; with no words, everything from that time.
        online: the answer will come from Google's AI, so only what wasn't said in offline mode. oldest: when the
        earliest thing it could look at was said (None: nothing yet)."""
        want, until, found, oldest = stems(what), until or time.time(), [], None
        live = self.current_id()
        for path in sorted(glob.glob(os.path.join(self.dir, "*.json")), reverse=True)[:1000]:  # names are times: newest first
            sid = os.path.basename(path)[:-5]
            c = self._load(sid) if sid != live else None
            msgs = c["messages"] if c else []
            for i, m in enumerate(msgs):
                text = str(m.get("text", ""))
                if m.get("who") != "you" or text == "(talk nearby)" or (online and not m.get("on")):
                    continue
                reply = []
                for x in msgs[i + 1:]:
                    if x.get("who") != "pluto":
                        break
                    if x.get("on") or not online:
                        reply.append(str(x.get("text", "")))
                t, reply = float(m.get("t") or 0), " ".join(reply)[:400]
                oldest = t if oldest is None else min(oldest, t)
                if not since <= t <= until:
                    continue
                mine, its = stems(text), stems(reply)
                score = sum(2 if w in mine else 1 if w in its else 0 for w in want)
                found.append((score, t, text[:300], reply))
        hits = [f for f in found if f[0]] or (found if since or not want else [])  # nothing about it that day: that day
        hits = sorted(sorted(hits, reverse=True)[:limit], key=lambda f: f[1])
        return [{"t": t, "you": you, "pluto": pluto} for _s, t, you, pluto in hits], oldest

    def delete(self, sid):
        if not ID.match(str(sid or "")):
            return False
        with self.lock:
            if self.cur and self.cur["id"] == sid:
                self.cur = None
            try:
                os.remove(self._path(sid))
            except OSError:
                pass
        return True

    def clear(self):
        """Delete every saved conversation (Clear all history in Pluto Control)."""
        with self.lock:
            self.cur = None
            for path in glob.glob(os.path.join(self.dir, "*.json")) + glob.glob(os.path.join(self.dir, "*.json.tmp")):
                if ID.match(os.path.basename(path).split(".json")[0]):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
