"""Pluto Control: a chat-style control panel for Pluto, served only on this laptop.

Security: listens on 127.0.0.1 only; every API call needs the secret token (cache/control_token.txt), the Host header
must be 127.0.0.1/localhost (blocks DNS-rebinding), and POSTs must be JSON. Websites cannot drive Pluto through it.

Open it:  pythonw control.py --open   (starts Pluto first if it isn't running)
"""
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import otherai

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 47830  # the usual one; if Windows has it reserved (Hyper-V, WSL and Docker reserve blocks) or another app has
PORTS = range(PORT, PORT + 10)  # it, the next free one is used, and saved in PORT_FILE so the shortcut finds it
TOKEN_FILE = os.path.join(HERE, "cache", "control_token.txt")
PORT_FILE = os.path.join(HERE, "cache", "control_port.txt")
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
    # The paths go in environment variables: a Windows user name like O'Brien would end a '...' string in the command
    env = dict(os.environ, PLUTO_LNK=startup_link(), PLUTO_PY=py, PLUTO_HERE=HERE,
               PLUTO_ARGS=f'"{os.path.join(HERE, "assistant.py")}" --supervise --delay 20',
               PLUTO_ICON=os.path.join(HERE, "pluto.ico") + ",0")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:PLUTO_LNK);$s.TargetPath=$env:PLUTO_PY;"
          "$s.Arguments=$env:PLUTO_ARGS;$s.WorkingDirectory=$env:PLUTO_HERE;$s.IconLocation=$env:PLUTO_ICON;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, creationflags=NOWIN)


def agents(p):
    """Everything that can be doing a job."""
    return [a for a in (getattr(p, "web_agent", None), getattr(p, "desk_agent", None), getattr(p, "builder", None),
                        getattr(p, "local_agent", None), *getattr(p, "extra", ())) if a is not None]


def status(p):
    import assistant as A
    import agent
    now = time.time()
    jobs = [a for a in agents(p) if a.busy]  # several can run at once
    busy = jobs[0] if jobs else None
    if not p.ready.is_set():
        state = "Starting up..."
    elif p.paused_for:
        state = f"Paused: {p.paused_for} is using the mic"
    elif not getattr(p, "device", None):
        state = "No microphone found: type to Pluto below"
    elif (getattr(p, "mouth", None) and p.mouth.playing) or (p.speaking_until > now and p.speaking_until - now < 50):
        state = "Speaking (talk over me to interrupt)" if getattr(p, "gate", None) else "Speaking"
    elif busy:
        state = "Working: " + ((busy.report().get("doing_now") if hasattr(busy, "report") else "") or busy.status_text)[:70]
    elif getattr(p, "mic_muted", False):
        state = "Your microphone is muted: type to Pluto below"
    elif getattr(p, "resting", False):
        state = "Resting: the screen is off"
    elif p.convo:
        state = "Listening"
    else:
        state = "Waiting for \"Hey Pluto\""
    s = A.settings()
    return {"state": state, "mode": s.get("mode", "auto"), "online": bool(A.gemini_available() and A.is_online()),
            "gemini": A.gemini_available(), "key_refused": A.key_refused(), "chrome": bool(agent.BRIDGE and agent.BRIDGE.connected()), "task": bool(busy),
            "hotkey": getattr(p, "hotkey", ""), "mic": getattr(p, "device", ""), "user_name": A.user_name(),
            "offline_model": A.brain_model(), "models": MODELS, "startup": os.path.exists(startup_link()),
            "brain": A._online.get("model", ""), "backup": A.backup().status(), "services": [{"name": n, "url": u} for n, u in otherai.SERVICES], "save_history": s.get("save_history", True), "dont_ask": bool(s.get("dont_ask")), "convo_quiet": A.convo_quiet(), "log_days": A.log_days(),
            "languages": A.languages(), "screen_off": A.screen_off(), "mic_muted": getattr(p, "mic_muted", False),
            "theme": s.get("theme", "system"), "version": version(),
            "task_text": ((f"{len(jobs)} jobs: " if len(jobs) > 1 else "") + "  +  ".join(getattr(a, "task_text", "") for a in jobs))[:140],
            "phone": p.phone.status() if getattr(p, "phone", None) else {"on": False},
            "doing": (busy.report().get("doing_now", "") if busy and hasattr(busy, "report") else "")[:140],
            "ears": getattr(getattr(p, "ears", None), "device", ""),
            "pull": {"model": PULL["model"], "pct": int(100 * PULL["done"] / PULL["total"]) if PULL["total"] else 0}
            if PULL["busy"] else None,  # a new offline brain downloading
            "timers": [{"kind": x["kind"], "label": x.get("text", "")[:30] if x["kind"] == "timer" else "", "due": x["due"]}
                       for x in p.timers.pending()[:5]] if getattr(p, "timers", None) else [],
            "wakes": getattr(p, "stats", {}).get("wakes", 0),  # the getting-started guide: "Hey Pluto" has worked
            "ext_dir": os.path.join(HERE, "pluto-bridge-extension")}  # where Chrome loads the Pluto Bridge extension from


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
    info = {"current": cur, "latest": cur, "update": False, "url": DOWNLOAD_PAGE, "itself": can_update_itself()}
    try:
        req = urllib.request.Request(RELEASES, headers={"User-Agent": "Pluto", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            tag = json.load(r).get("tag_name", "").lstrip("v")
        if tag:
            info["latest"] = tag
            info["update"] = cur != "dev" and _vt(tag) > _vt(cur)
    except (OSError, ValueError):
        info["error"] = "Couldn't check right now."
    # an answer is kept for 6 hours; a failed check (no internet yet) only for 10 minutes
    _update.update(t=time.time() - (6 * 3600 - 600 if "error" in info else 0), info=info)
    return info


INSTALLER = "PlutoSetup.exe"
INSTALLER_FROM = "https://github.com/vedanth-raj/Pluto/releases/download/"


def can_update_itself():
    """Is this the copy that setup installs (and would replace)? Not a copy run from some other folder."""
    here = os.path.normcase(os.path.dirname(HERE))
    return here == os.path.normcase(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Pluto"))


def install_update():
    """You pressed Update now: download the newest installer from Pluto's GitHub page, check that it's exactly the file
    GitHub lists there (its SHA-256), and open it. Returns '' when it has opened, else what went wrong."""
    try:
        req = urllib.request.Request(RELEASES, headers={"User-Agent": "Pluto", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            rel = json.load(r)
        if _vt(rel.get("tag_name", "")) <= _vt(version()):
            return "You already have the newest version."
        a = next((x for x in rel.get("assets", []) if x.get("name") == INSTALLER), None)
        want = re.fullmatch(r"sha256:([0-9a-f]{64})", str((a or {}).get("digest") or ""))
        if not a or not want or not str(a.get("browser_download_url", "")).startswith(INSTALLER_FROM):
            return "The new version can't be installed from here."
        req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "Pluto"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(100_000_000)
        if hashlib.sha256(data).hexdigest() != want.group(1):
            return "The download didn't arrive whole, so it wasn't opened."
        path = os.path.join(tempfile.mkdtemp(prefix="pluto-update-"), INSTALLER)
        with open(path, "wb") as f:
            f.write(data)
        os.startfile(path)
        return ""
    except (OSError, ValueError, AttributeError) as e:
        import assistant
        assistant.log("update failed", repr(e)[:120])
        return "The update couldn't be downloaded."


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


SIZES = {"qwen3.5:0.8b": "1.4 GB", "qwen3.5:2b": "2.7 GB", "qwen3.5:4b": "3.4 GB", "qwen3.5:9b": "6.6 GB"}
PULL = {"model": "", "done": 0, "total": 0, "error": "", "busy": False}  # an offline brain being downloaded


def have_model(m):
    """Is this offline brain downloaded in Ollama? True / False, or None if Ollama isn't running (can't tell)."""
    import assistant as A
    try:
        with urllib.request.urlopen(A.OLLAMA + "/api/tags", timeout=2) as r:
            names = {x.get("name", "") for x in json.load(r).get("models", [])}
        return m in names or m + ":latest" in names
    except (OSError, ValueError):
        return None


def start_pull(p, m):
    """A new offline brain picked in Settings that isn't on this PC yet: download it in the background, then switch to
    it. The one in use keeps answering meanwhile. Returns what Settings shows."""
    import assistant as A
    if PULL["busy"]:
        return f"Already downloading {PULL['model']}. Pick another when it's done."
    PULL.update(model=m, done=0, total=0, error="", busy=True)
    threading.Thread(target=_pull, args=(p, m), daemon=True).start()
    return f"Downloading {m} ({SIZES.get(m, 'a few GB')}) in the background. {A.brain_model()} answers until it's ready."


def _pull(p, m):
    import assistant as A
    try:
        if not A.ensure_ollama():
            raise OSError("Ollama isn't installed or didn't start")
        req = urllib.request.Request(A.OLLAMA + "/api/pull", data=json.dumps({"model": m, "stream": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            for line in r:
                st = json.loads(line or b"{}")
                if st.get("error"):
                    raise OSError(st["error"])
                if st.get("total"):
                    PULL.update(done=st.get("completed", 0), total=st["total"])
                if st.get("status") == "success":
                    break
            else:
                raise OSError("the download stopped before it finished")
        s = A.settings()
        s["offline_model"] = m
        A.save_settings(s)
        A.log("offline brain: downloaded, now using", m)
        p.event("pluto", f"Your new offline brain ({m}) is downloaded and in use.")
        A.warm_offline_brain()
    except Exception as e:
        PULL["error"] = str(e)[:120]
        A.log("offline brain: download failed", m, repr(e)[:120])
        p.event("pluto", f"I couldn't download the offline brain {m} ({str(e)[:100]}). {A.brain_model()} still answers.")
    finally:
        PULL["busy"] = False


def load_memory(c):
    """Continue an old conversation: give the brain its last few messages, so follow-up questions make sense. Not the ones
    said in offline mode (unless it's on now): they'd go to Google with your next question."""
    import assistant as A
    A.HISTORY.clear()
    offline = A.settings().get("mode", "auto") == "offline"
    for m in [m for m in c.get("messages", []) if offline or m.get("on")][-12:]:
        A.HISTORY.append(("user" if m.get("who") == "you" else "model", str(m.get("text", ""))))


def make_handler(p, tok):
    import assistant as A

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok_host(self):  # only pages served by this panel itself (another site's page can't call it)
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            # the page may only talk to Pluto itself: nothing shown in a chat can load or send anything elsewhere
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src "
                             "'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                             "form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._ok_host():
                return self._send(403, {"error": "bad host"})
            if u.path == "/api/hello":  # "is this Pluto?" for the shortcut (says nothing else, no token needed)
                return self._send(200, {"app": "pluto"})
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
            if u.path == "/api/mic":  # the mic check: sound level now, and what Pluto heard lately (memory only)
                return self._send(200, p.mic_report())
            if u.path == "/api/mics":  # the mic check's list: every microphone, the one you picked ('' = automatic)
                try:
                    names = p.voice.list_mics() if getattr(p, "voice", None) else []
                except (OSError, RuntimeError):
                    names = []
                return self._send(200, {"mics": names, "choice": A.settings().get("mic", ""),
                                        "using": getattr(p, "device", "") or ""})
            if u.path == "/api/update":
                return self._send(200, check_update(force=q.get("force", [""])[0] == "1"))
            if u.path == "/api/addons":
                import connectors
                return self._send(200, {"addons": p.addons.status() if getattr(p, "addons", None) else [], "catalog": connectors.CATALOG,
                                        "built_in": connectors.BUILT_IN})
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
                    for ag in agents(p):
                        ag.stop()
                    getattr(p, "_drop_question", lambda: None)()  # it may have been waiting for your answer
                    getattr(p, "queue", []).clear()
                    p.event("pluto", "Stopped the task.")
                elif a in ("online", "offline"):
                    s = A.settings()
                    if s.get("mode") == "offline" and a == "online":
                        A.forget_talk()  # what you said in offline mode isn't sent along with your next question
                    s["mode"] = "auto" if a == "online" else "offline"
                    A.save_settings(s)
                elif a == "quit":  # same path as saying "terminate assistant": exits cleanly, the supervisor stops too
                    threading.Thread(target=p.run_command, args=("terminate assistant", True), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/settings":
                s = A.settings()
                if str(body.get("user_name", "")).strip():
                    s["user_name"] = str(body["user_name"]).strip()[:40]
                note, warm, m = "", False, body.get("offline_model")
                if m in MODELS:
                    have = have_model(m)
                    if m != A.brain_model() and have:  # a different one that's already on this PC: used at once
                        s["offline_model"], warm = m, True
                    elif (m != A.brain_model() and not have) or have is False:  # (also the one in use, if it's missing)
                        note = start_pull(p, m)  # downloaded first, then used; until then the old one answers
                if "dont_ask" in body:  # "Don't ask" mode, like a bypass mode
                    s["dont_ask"] = bool(body["dont_ask"])
                if "save_history" in body:
                    s["save_history"] = bool(body["save_history"])
                if str(body.get("convo_quiet", "")).isdigit() and int(body["convo_quiet"]) in A.QUIET_CHOICES:
                    s["convo_quiet"] = int(body["convo_quiet"])  # seconds of quiet before a conversation ends; 0 = never
                if isinstance(body.get("languages"), list):  # besides English
                    s["languages"] = [x for x in A.tongues.NAMES if x in body["languages"]]
                if body.get("screen_off") in A.micguard.SCREEN_OFF:
                    s["screen_off"] = body["screen_off"]  # with the screen off, listen: when plugged in, always, never
                if str(body.get("log_days", "")).isdigit() and int(body["log_days"]) in A.LOG_CHOICES:
                    s["log_days"] = int(body["log_days"])  # days Pluto's log keeps what it heard and did
                key = str(body.get("gemini_key", "")).strip()
                if key:  # saved only on this PC (gemini_key.txt, never sent back to the page)
                    if not re.fullmatch(r"[A-Za-z0-9._\-]{20,200}", key):
                        return self._send(400, {"error": "That doesn't look like a Gemini key."})
                    works = check_key(key)
                    if works is False:
                        return self._send(400, {"error": "That key didn't work. Copy it again from aistudio.google.com/apikey."})
                    with open(A.KEY_FILE, "w", encoding="utf-8") as f:
                        f.write(key)
                    note = " ".join(x for x in ("Connected." if works else "Saved. I'll check it when you're online.", note) if x)
                if body.get("theme") in ("system", "light", "dark"):
                    s["theme"] = body["theme"]
                A.save_settings(s)
                if warm:  # the new offline brain loads now, so its first answer is quick
                    threading.Thread(target=A.warm_offline_brain, daemon=True).start()
                if hasattr(p, "ui"):
                    p.ui.light = A.theme_is_light()  # the "Ask Pluto" bar follows the new theme at once
                if "startup" in body and bool(body["startup"]) != os.path.exists(startup_link()):
                    set_startup(bool(body["startup"]))
                return self._send(200, {"ok": True, "note": note, "status": status(p)})
            if path == "/api/update":  # Update now: the installer opens in its own window (and closes Pluto itself)
                if not can_update_itself():
                    return self._send(409, {"error": "This copy of Pluto wasn't installed with the installer."})
                wrong = install_update()
                return self._send(502, {"error": wrong}) if wrong else self._send(200, {"ok": True})
            if path == "/api/mic":  # a mic picked in the mic check ('' = let Pluto choose the best one)
                name = str(body.get("device", "") or "")
                if not getattr(p, "voice", None):
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                try:
                    names = p.voice.list_mics()
                except (OSError, RuntimeError):
                    names = []
                if name and name not in names:
                    return self._send(400, {"error": "That microphone isn't connected now."})
                return self._send(200, {"ok": True, "using": p.use_mic(name) or ""})
            if path == "/api/phone":  # Your phone: connect your Telegram bot, a new pairing code, disconnect
                ph, a = getattr(p, "phone", None), body.get("action")
                if ph is None:
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                wrong = ph.connect(str(body.get("token", ""))[:200]) if a == "connect" else ""
                if a == "code" and not ph.paired:
                    ph.new_code()
                elif a == "disconnect":
                    ph.disconnect()
                return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "phone": ph.status()})
            if path == "/api/backup":  # Settings, Backup AI: the models it has, save it, take it away
                ai, a = A.backup(), body.get("action")
                url, key = str(body.get("url", ""))[:300], str(body.get("key", ""))[:300]
                if a == "models":
                    found = ai.models(url, key)
                    return self._send(200 if found else 400, {"models": found} if found else {"error": "It didn't list its models. Check the address and the key."})
                if a == "remove":
                    ai.remove()
                    return self._send(200, {"ok": True, "backup": ai.status()})
                if a == "save":
                    wrong = ai.save(url, str(body.get("model", ""))[:120], key, bool(body.get("first")))
                    return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "backup": ai.status()})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/addons":  # Add-ons: add one, switch it on or off, remove it
                ad, a, name = getattr(p, "addons", None), body.get("action"), str(body.get("name", ""))
                if ad is None:
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                wrong = ad.add(str(body.get("text", ""))[:15000]) if a == "add" else \
                    ad.connect(str(body.get("name") or body.get("text") or "")[:500]) if a == "connect" else ""  # (your browser opens its sign-in page)
                if a == "remove":
                    ad.remove(name)
                elif a in ("on", "off"):
                    ad.switch(name, a == "on")
                return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "addons": ad.status()})
            if path == "/api/session":  # History: continue, delete, or start a new chat
                a, sid = body.get("action"), str(body.get("id", ""))
                if a == "continue":
                    c = p.history.resume(sid)
                    if not c:
                        return self._send(404, {"error": "no such conversation"})
                    load_memory(c)
                    return self._send(200, {"ok": True, "sid": c["id"]})
                if a == "delete":
                    A.forget_talk()  # (in case it's the one going on now, or that just ended)
                    return self._send(200, {"ok": p.history.delete(sid)})
                if a == "new":
                    p.history.new()
                    A.forget_talk()
                    return self._send(200, {"ok": True})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/report":  # Report a problem: a private-details-removed file you read first (nothing is sent)
                import report
                try:
                    where = report.save(status(p), A.settings(), str(body.get("note", ""))[:1500], version())
                except OSError as e:
                    return self._send(500, {"error": f"Couldn't save the report: {e.strerror or e}"})
                try:  # show it: File Explorer with the report selected
                    subprocess.Popen(["explorer", "/select,", where], creationflags=NOWIN)
                except OSError:
                    pass
                return self._send(200, {"ok": True, "path": where, "issues": report.ISSUES})
            if path == "/api/history" and body.get("action") == "clear":
                p.history.clear()
                A.forget_talk()
                A.trim_log(days=1e-9)  # (what you said is in the log as well)
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
    return H


def start(p):
    """Called by Pluto once it is ready. Returns the panel URL (with the token), or None if the port is taken."""
    import assistant as A
    tok = token()
    for port in PORTS:
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(p, tok))
            break
        except OSError:  # reserved by Windows, or another app has it
            continue
    else:
        A.log("Pluto Control couldn't start: no free port", f"{PORTS[0]}-{PORTS[-1]}")
        return None
    if port != PORT:
        A.log("Pluto Control is on another port", port)
    try:
        with open(PORT_FILE, "w", encoding="utf-8") as f:
            f.write(str(port))
    except OSError:
        pass
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/?t={tok}"


def saved_port():
    """The port Pluto Control last started on (the usual one if it hasn't said)."""
    try:
        with open(PORT_FILE, encoding="utf-8") as f:
            port = int(f.read().strip())
        return port if port in PORTS else PORT
    except (OSError, ValueError):
        return PORT


def running(port=None):
    """Is YOUR Pluto Control answering there? (Pluto itself, with your token: another Windows user's Pluto on this PC
    answers the port too, but not to your token.)"""
    port = port or saved_port()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state?n=0", headers={"X-Pluto-Token": token(), "Host": f"127.0.0.1:{port}"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            return "status" in json.loads(r.read() or b"{}")
    except (OSError, ValueError):
        return False


def open_panel():
    """Start Pluto if needed, then open the panel as its own app window (Chrome or Edge)."""
    if not running():
        py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        subprocess.Popen([py, os.path.join(HERE, "assistant.py"), "--supervise"], cwd=HERE, creationflags=NOWIN)
        for _ in range(120):
            if running():  # (reads the saved port again each time: Pluto saves it once the panel is up)
                break
            time.sleep(1)
    url = f"http://127.0.0.1:{saved_port()}/?t={token()}"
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
