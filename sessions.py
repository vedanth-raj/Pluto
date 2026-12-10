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


class Sessions:
    def __init__(self, folder=DIR, enabled=lambda: True):
        self.dir, self.enabled, self.lock, self.cur = folder, enabled, threading.Lock(), None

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
            c["messages"].append({"t": round(now, 1), "who": who, "text": str(text)[:4000], "via": via})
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
