"""Pluto Control: a chat-style control panel for Pluto, served only on this laptop.

Security: listens on 127.0.0.1 only; every API call needs the secret token (cache/control_token.txt), the Host header
must be 127.0.0.1/localhost (blocks DNS-rebinding), and POSTs must be JSON. Websites cannot drive Pluto through it.

Open it:  pythonw control.py --open   (starts Pluto first if it isn't running)
"""
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 47830
TOKEN_FILE = os.path.join(HERE, "cache", "control_token.txt")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODELS = ["qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b"]


def token():
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    if not os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(24))
    with open(TOKEN_FILE, encoding="utf-8") as f:
        return f.read().strip()


def startup_link():
    return os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup", "Pluto.lnk")


def set_startup(on):
    if not on:
        if os.path.exists(startup_link()):
            os.remove(startup_link())
        return
    py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{startup_link()}');$s.TargetPath='{py}';"
          f"$s.Arguments='\"{os.path.join(HERE, 'assistant.py')}\" --supervise --delay 20';$s.WorkingDirectory='{HERE}';"
          f"$s.IconLocation='{os.path.join(HERE, 'pluto.ico')},0';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=NOWIN)


def status(p):
    import assistant as A
    import agent
    now = time.time()
    busy = next((a for a in (getattr(p, "web_agent", None), getattr(p, "desk_agent", None), getattr(p, "builder", None),
                             getattr(p, "local_agent", None)) if a and a.busy), None)
    if not p.ready.is_set():
        state = "Starting up..."
    elif p.paused_for:
        state = f"Paused: {p.paused_for} is using the mic"
    elif (getattr(p, "mouth", None) and p.mouth.playing) or (p.speaking_until > now and p.speaking_until - now < 50):
        state = "Speaking (talk over me to interrupt)" if getattr(p, "gate", None) else "Speaking"
    elif busy:
        state = "Working: " + ((busy.report().get("doing_now") if hasattr(busy, "report") else "") or busy.status_text)[:70]
    elif p.convo:
        state = "Listening"
    else:
        state = "Waiting for \"Hey Pluto\""
    s = A.settings()
    return {"state": state, "mode": s.get("mode", "auto"), "online": bool(A.gemini_available() and A.is_online()),
            "gemini": A.gemini_available(), "chrome": bool(agent.BRIDGE and agent.BRIDGE.connected()), "task": bool(busy),
            "hotkey": getattr(p, "hotkey", ""), "mic": getattr(p, "device", ""), "user_name": A.user_name(),
            "offline_model": A.brain_model(), "models": MODELS, "startup": os.path.exists(startup_link()),
            "brain": A._online.get("model", ""), "save_history": s.get("save_history", True),
            "theme": s.get("theme", "system"), "version": version(),
            "task_text": getattr(busy, "task_text", "")[:140] if busy else "",
            "doing": (busy.report().get("doing_now", "") if busy and hasattr(busy, "report") else "")[:140],
            "ears": getattr(getattr(p, "ears", None), "device", "")}


RELEASES = "https://api.github.com/repos/vedanth-raj/Pluto/releases/latest"
DOWNLOAD_PAGE = "https://main.dawsg4yjdurrr.amplifyapp.com"
_update = {"t": 0.0, "info": None}


def version():
    for p in (os.path.join(HERE, "VERSION"),):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip() or "dev"
        except OSError:
            pass
    return "dev"


def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def check_update(force=False):
    """Is a newer Pluto on GitHub? Checked at most every 6 hours (no personal data is sent)."""
    if _update["info"] and not force and time.time() - _update["t"] < 6 * 3600:
        return _update["info"]
    cur = version()
    info = {"current": cur, "latest": cur, "update": False, "url": DOWNLOAD_PAGE}
    try:
        req = urllib.request.Request(RELEASES, headers={"User-Agent": "Pluto", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            tag = json.load(r).get("tag_name", "").lstrip("v")
        if tag:
            info["latest"] = tag
            info["update"] = cur != "dev" and _vt(tag) > _vt(cur)
    except (OSError, ValueError):
        info["error"] = "Couldn't check right now."
    _update.update(t=time.time(), info=info)
    return info


def check_key(key):
    """Does this Gemini key work? True, False (refused), or None (couldn't check, e.g. no internet)."""
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": key})
    try:
        urllib.request.urlopen(req, timeout=8).close()
        return True
    except urllib.error.HTTPError as e:
        return False if e.code in (400, 401, 403) else None
    except OSError:
        return None


def load_memory(c):
    """Continue an old conversation: give the brain its last few messages, so follow-up questions make sense."""
    import assistant as A
    A.HISTORY.clear()
    for m in c.get("messages", [])[-12:]:
        A.HISTORY.append(("user" if m.get("who") == "you" else "model", str(m.get("text", ""))))


def make_handler(p, tok):
    import assistant as A

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok_host(self):
            return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._ok_host():
                return self._send(403, {"error": "bad host"})
            if u.path == "/":
                if not secrets.compare_digest(q.get("t", [""])[0], tok):
                    return self._send(403, b"Open Pluto Control from its desktop shortcut.", "text/plain")
                return self._send(200, PAGE.replace("__TOKEN__", tok).encode(), "text/html; charset=utf-8")
            if not secrets.compare_digest(self.headers.get("X-Pluto-Token", ""), tok):
                return self._send(403, {"error": "token"})
            if u.path == "/api/state":  # the conversation going on now: messages from index n (all of them if it changed)
                try:
                    n = max(0, int(q.get("n", ["0"])[0] or 0))
                except ValueError:
                    n = 0
                sid = p.history.current_id()
                if sid != q.get("sid", [""])[0]:
                    n = 0
                sid, msgs = p.history.current(n)
                return self._send(200, {"status": status(p), "sid": sid, "from": n, "messages": msgs})
            if u.path == "/api/update":
                return self._send(200, check_update(force=q.get("force", [""])[0] == "1"))
            if u.path == "/api/sessions":
                return self._send(200, {"sessions": p.history.list(q.get("q", [""])[0])})
            if u.path == "/api/session":
                c = p.history.get(q.get("id", [""])[0])
                return self._send(200, {"session": c}) if c else self._send(404, {"error": "no such conversation"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._ok_host() or not secrets.compare_digest(self.headers.get("X-Pluto-Token", ""), tok) or \
                    not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._send(403, {"error": "not allowed"})
            try:
                n = min(int(self.headers.get("Content-Length", 0) or 0), 20000)
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/command":
                text = str(body.get("text", "")).strip()[:2000]
                if text:  # typed, not spoken: the reply shows here and the mic conversation is not opened
                    threading.Thread(target=p.run_command, args=(text, True), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/action":
                a = body.get("action")
                if a == "talk":  # also stops Pluto if it is talking
                    p.interrupt()
                elif a == "dismiss":
                    threading.Thread(target=p.end_convo, args=("",), daemon=True).start()
                elif a == "stop_task":
                    for ag in (p.web_agent, p.desk_agent, getattr(p, "builder", None)):
                        if ag is not None:
                            ag.stop()
                    getattr(p, "queue", []).clear()
                    p.event("pluto", "Stopped the task.")
                elif a in ("online", "offline"):
                    s = A.settings()
                    s["mode"] = "auto" if a == "online" else "offline"
                    A.save_settings(s)
                elif a == "quit":  # same path as saying "terminate assistant": exits cleanly, the supervisor stops too
                    threading.Thread(target=p.run_command, args=("terminate assistant", True), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/settings":
                s = A.settings()
                if str(body.get("user_name", "")).strip():
                    s["user_name"] = str(body["user_name"]).strip()[:40]
                if body.get("offline_model") in MODELS:
                    s["offline_model"] = body["offline_model"]
                if "save_history" in body:
                    s["save_history"] = bool(body["save_history"])
                note = ""
                key = str(body.get("gemini_key", "")).strip()
                if key:  # saved only on this PC (gemini_key.txt, never sent back to the page)
                    if not re.fullmatch(r"[A-Za-z0-9._\-]{20,200}", key):
                        return self._send(400, {"error": "That doesn't look like a Gemini key."})
                    works = check_key(key)
                    if works is False:
                        return self._send(400, {"error": "That key didn't work. Copy it again from aistudio.google.com/apikey."})
                    with open(A.KEY_FILE, "w", encoding="utf-8") as f:
                        f.write(key)
                    note = "Connected." if works else "Saved. I'll check it when you're online."
                if body.get("theme") in ("system", "light", "dark"):
                    s["theme"] = body["theme"]
                A.save_settings(s)
                if hasattr(p, "ui"):
                    p.ui.light = A.theme_is_light()  # the "Ask Pluto" bar follows the new theme at once
                if "startup" in body and bool(body["startup"]) != os.path.exists(startup_link()):
                    set_startup(bool(body["startup"]))
                return self._send(200, {"ok": True, "note": note, "status": status(p)})
            if path == "/api/session":  # History: continue, delete, or start a new chat
                a, sid = body.get("action"), str(body.get("id", ""))
                if a == "continue":
                    c = p.history.resume(sid)
                    if not c:
                        return self._send(404, {"error": "no such conversation"})
                    load_memory(c)
                    return self._send(200, {"ok": True, "sid": c["id"]})
                if a == "delete":
                    return self._send(200, {"ok": p.history.delete(sid)})
                if a == "new":
                    p.history.new()
                    A.HISTORY.clear()
                    return self._send(200, {"ok": True})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/history" and body.get("action") == "clear":
                p.history.clear()
                A.HISTORY.clear()
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
    return H


def start(p):
    """Called by Pluto once it is ready. Returns the panel URL (with the token), or None if the port is taken."""
    tok = token()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(p, tok))
    except OSError:
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{PORT}/?t={tok}"


def running():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=1)
    except urllib.error.HTTPError:
        return True  # 403 without the token: the panel server is there
    except OSError:
        return False
    return True


def open_panel():
    """Start Pluto if needed, then open the panel as its own app window (Chrome or Edge)."""
    if not running():
        py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        subprocess.Popen([py, os.path.join(HERE, "assistant.py"), "--supervise"], cwd=HERE, creationflags=NOWIN)
        for _ in range(120):
            if running():
                break
            time.sleep(1)
    url = f"http://127.0.0.1:{PORT}/?t={token()}"
    for exe in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=480,760"], creationflags=NOWIN)
            return
    import webbrowser
    webbrowser.open(url)


def _page():
    """The panel's page (control.html, next to this file)."""
    try:
        with open(os.path.join(HERE, "control.html"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "<!doctype html><title>Pluto</title><p>Pluto Control's page (control.html) is missing. Please reinstall Pluto."


PAGE = _page()

if __name__ == "__main__":
    if "--open" in sys.argv:
        open_panel()
