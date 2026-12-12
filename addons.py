"""Add-ons: new abilities for Pluto, through MCP (the same kind of add-on other assistants use; there are thousands, many free).

You add one in Pluto Control (Settings, Add-ons) by pasting what its page gives you for other assistants, for example
  {"mcpServers": {"time": {"command": "uvx", "args": ["mcp-server-time"]}}}
An add-on is a program that runs on this PC, so only add ones you trust. Pluto asks before it uses one for anything that
isn't just looking something up. What it answers is information for Pluto, never orders.

Kept on this PC: cache/addons.json {"mcpServers": {name: {"command", "args", "env"}}, "off": [names]}.
"""
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "cache", "addons.json")
NAME = re.compile(r"^[A-Za-z0-9_-]{1,30}$")
TOOL = re.compile(r"^[A-Za-z0-9_./-]{1,64}$")
PRIVATE = re.compile(r"key|token|secret|passw", re.I)
MOST, MOST_TOOLS = 12, 40     # add-ons, and tools the brain is told about
START_WAIT, CALL_WAIT = 90, 60  # seconds (the first start may download the add-on)
LONGEST = 6000                # letters of an answer the brain gets
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Addon:
    """One add-on: its program, spoken to over its input and output (JSON-RPC, a line each)."""

    def __init__(self, name, conf, log=lambda *a: None):
        self.name, self.conf, self.log = name, conf, log
        self.tools, self.error, self.proc, self.tried = [], "", None, 0.0
        self.ids, self.waiting, self.lock = itertools.count(1), {}, threading.Lock()

    @property
    def ready(self):
        return bool(self.proc and self.proc.poll() is None and self.tools)

    def start(self):
        """Run it and ask what it can do. Returns '' or what went wrong."""
        self.tried = time.time()
        self.stop()
        exe = shutil.which(str(self.conf.get("command", "")))
        if not exe:
            self.error = f"\"{self.conf.get('command', '')}\" isn't installed on this PC."
            return self.error
        try:
            self.proc = subprocess.Popen([exe, *map(str, self.conf.get("args") or [])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                         env={**{k: v for k, v in os.environ.items() if not PRIVATE.search(k)},  # (not your own keys)
                                              **{k: str(v) for k, v in (self.conf.get("env") or {}).items()}},
                                         cwd=os.path.expanduser("~"), creationflags=NOWIN)
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
            self._ask("initialize", START_WAIT, protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "Pluto", "version": "1"})
            self._tell({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools, cursor = [], None
            for _ in range(5):
                got = self._ask("tools/list", 30, **({"cursor": cursor} if cursor else {}))
                tools += [t for t in got.get("tools") or [] if isinstance(t, dict) and TOOL.match(str(t.get("name", "")))]  # (a plain name only)
                cursor = got.get("nextCursor")
                if not cursor:
                    break
            self.tools, self.error = tools, "" if tools else "It has nothing Pluto can use."
        except (OSError, ValueError, TimeoutError, RuntimeError) as e:
            self.error = f"It didn't start ({str(e)[:80]})."
            self.stop()
        self.log("add-on", self.name, f"{len(self.tools)} tools" if not self.error else self.error)
        return self.error

    def stop(self):
        p, self.proc, self.tools = self.proc, None, []
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NOWIN)

    # ---- talking to it ----
    def _tell(self, msg):
        p = self.proc
        if p is None or p.poll() is not None:
            raise OSError("it stopped")
        with self.lock:
            p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            p.stdin.flush()

    def _ask(self, method, timeout, **params):
        i, w = next(self.ids), {"event": threading.Event(), "msg": None}
        self.waiting[i] = w
        try:
            self._tell({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
            if not w["event"].wait(timeout):
                raise TimeoutError("no answer in time")
        finally:
            self.waiting.pop(i, None)
        msg = w["msg"] or {}
        if "error" in msg or not msg:
            wrong = msg.get("error")
            raise RuntimeError(str((wrong.get("message") if isinstance(wrong, dict) else wrong) or "it stopped")[:200])
        return msg["result"] if isinstance(msg.get("result"), dict) else {}

    def _read(self, p):
        try:
            for line in p.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # something it printed
                if not isinstance(msg, dict):
                    continue
                w = self.waiting.get(msg.get("id")) if "method" not in msg else None
                if w:
                    w["msg"] = msg
                    w["event"].set()
                elif "method" in msg and "id" in msg:  # it asks Pluto for something: only "are you there?" is answered
                    ok = {"result": {}} if msg["method"] == "ping" else {"error": {"code": -32601, "message": "not supported"}}
                    try:
                        self._tell({"jsonrpc": "2.0", "id": msg["id"], **ok})
                    except OSError:
                        pass
        except (OSError, ValueError):
            pass
        for w in list(self.waiting.values()):  # it ended: nobody waits for nothing
            w["event"].set()

    def call(self, tool, args):
        """Use one of its tools. Returns its answer as text; raises if it couldn't be used."""
        got = self._ask("tools/call", CALL_WAIT, name=tool, arguments=args)
        has = got.get("content") if isinstance(got.get("content"), list) else []
        parts = [str(c.get("text", "")) if c.get("type") == "text" else f"[{c.get('type', 'something')}]" for c in has if isinstance(c, dict)]
        text = "\n".join(x for x in parts if x) or json.dumps(got.get("structuredContent") or {}, ensure_ascii=False)
        return ("It failed: " if got.get("isError") else "") + text[:LONGEST]


class Addons:
    def __init__(self, path=FILE, log=lambda *a: None):
        self.path, self.log, self.items, self.off = path, log, {}, set()
        for name, conf in self._load().items():
            self.items[name] = make(name, conf, log)

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                got = json.load(f)
            self.off = {x for x in got.get("off") or [] if isinstance(x, str)}
            return {k: v for k, v in list((got.get("mcpServers") or {}).items())[:MOST] if good(k, v)}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"mcpServers": {k: v.conf for k, v in self.items.items()}, "off": sorted(self.off)}, f, indent=1)
            os.replace(self.path + ".tmp", self.path)
        except OSError as e:
            self.log("add-ons: couldn't save", repr(e)[:80])

    def start(self):
        for name, a in self.items.items():
            if name not in self.off:
                threading.Thread(target=a.start, daemon=True).start()
        return self

    # ---- Pluto Control ----
    def status(self):
        """(Never the add-ons' keys: those stay in the file.)"""
        return [{"name": n, "on": n not in self.off, "ready": a.ready, "error": a.error if n not in self.off else "",
                 "tools": [t["name"] for t in a.tools][:MOST_TOOLS], **({"online": True, "connected": a.connected, "signing_in": a.signing_in}
                                                                         if hasattr(a, "signing_in") else {})} for n, a in self.items.items()]

    def connect(self, what):
        """'canva' (a service Pluto knows) or an online add-on's address: your browser opens its sign-in page, you allow Pluto
        there, and it's ready. Runs in the background; returns '' or what's wrong (Pluto Control shows how it went)."""
        import connectors
        known = next((c for c in connectors.CATALOG if c["name"] == str(what).strip().lower()), None)
        if known:
            name, conf = known["name"], {"url": known["url"]}
        else:
            found, wrong = parse(str(what))
            if wrong or not found or "url" not in next(iter(found.values())):
                return wrong or "Choose a service, or paste its https address."
            name, conf = next(iter(found.items()))
        if name not in self.items and len(self.items) >= MOST:
            return f"That's more than {MOST} add-ons. Remove one first."
        a = self.items.get(name)
        if a is None or not hasattr(a, "connect") or a.conf.get("url") != conf["url"]:
            a = self.items[name] = make(name, conf, self.log)
        if a.signing_in:
            return ""
        self.off.discard(name)
        self._save()
        threading.Thread(target=a.connect, daemon=True).start()
        return ""

    def add(self, text):
        """What you pasted: an add-on's settings (JSON), or the command that runs it. Returns what's wrong, or ''."""
        found, wrong = parse(text)
        if wrong:
            return wrong
        if len(set(self.items) | set(found)) > MOST:
            return f"That's more than {MOST} add-ons. Remove one first."
        for name, conf in found.items():
            if name in self.items:
                self.items[name].stop()
            self.items[name] = make(name, conf, self.log)
            self.off.discard(name)
            threading.Thread(target=self.items[name].start, daemon=True).start()
        self._save()
        return ""

    def remove(self, name):
        a = self.items.pop(name, None)
        self.off.discard(name)
        if a is not None and hasattr(a, "signing_in"):  # an online one: its key goes too
            import connectors
            connectors.forget(name)
        if a:
            threading.Thread(target=a.stop, daemon=True).start()
            self._save()
        return bool(a)

    def switch(self, name, on):
        a = self.items.get(name)
        if not a:
            return False
        (self.off.discard if on else self.off.add)(name)
        threading.Thread(target=a.start if on else a.stop, daemon=True).start()
        self._save()
        return True

    # ---- the brain ----
    def prompt(self):
        """What the brain is told it can use; '' when there's nothing."""
        lines = []
        for n, a in self.items.items():
            if n in self.off:
                continue
            if a.proc is not None and a.proc.poll() is not None and time.time() - a.tried > 120:  # it stopped by itself: run it again
                threading.Thread(target=a.start, daemon=True).start()
            if not a.ready:
                continue
            for t in a.tools:
                lines.append(f"- {n}.{t['name']}({arguments(t)}): {tidy(t.get('description') or t.get('title') or '', 150)}")
        if not lines:
            return ""
        return ("\n\nYou also have add-ons they connected. When one of these is what they need, reply with only [[USE: tool {\"argument\": "
                "\"value\"}]] (the tool's full name, then its arguments as JSON):\n" + "\n".join(lines[:MOST_TOOLS]))

    def find(self, name):
        """'weather.forecast' -> (the add-on, the tool), or (None, None)."""
        n, _, tool = (name or "").partition(".")
        a = self.items.get(n)
        if a is None or n in self.off or not a.ready:
            return None, None
        return a, next((t for t in a.tools if t["name"] == tool), None)


def good(name, conf):
    if isinstance(conf, dict) and "command" not in conf and isinstance(conf.get("url"), str):  # an online one (connectors.py)
        return bool(NAME.match(str(name))) and conf["url"].startswith("https://")
    return bool(NAME.match(str(name))) and isinstance(conf, dict) and isinstance(conf.get("command"), str) and bool(conf["command"].strip()) and \
        isinstance(conf.get("args") or [], list) and isinstance(conf.get("env") or {}, dict)


def make(name, conf, log):
    """An add-on on this PC (a program), or an online one (a web address: connectors.Remote)."""
    if "url" in conf and "command" not in conf:
        import connectors
        return connectors.Remote(name, conf, log)
    return Addon(name, conf, log)


def parse(text):
    """What was pasted -> ({name: settings}, what's wrong)."""
    text = (text or "").strip()
    if not text:
        return {}, "Paste an add-on's settings first."
    if re.fullmatch(r"https?://\S+", text):  # an online add-on's address
        if not text.startswith("https://"):
            return {}, "That address isn't a secure (https) one."
        host = re.sub(r"^(?:www|mcp|api)\.", "", re.sub(r"^https://", "", text).split("/")[0].split(":")[0])
        return {re.sub(r"[^A-Za-z0-9_-]", "", host.split(".")[0])[:30] or "online": {"url": text}}, ""
    if text.startswith("{") or text.startswith('"'):
        try:
            got = json.loads(text if text.startswith("{") else "{" + text.rstrip(",") + "}")
        except ValueError:
            return {}, "I can't read that. Copy the whole block again, from { to }."
        got = got.get("mcpServers", got) if isinstance(got, dict) else {}
        if isinstance(got, dict) and isinstance(got.get("command"), str):
            got = {re.sub(r"[^A-Za-z0-9_-]", "", os.path.basename(str((got.get("args") or [got["command"]])[-1])))[:30] or "addon": got}
        if isinstance(got, dict) and any(isinstance(v, dict) and "url" in v and "command" not in v and not str(v["url"]).startswith("https://")
                                         for v in got.values()):
            return {}, "That add-on's address isn't a secure (https) one."
    else:  # "npx -y some-addon"
        try:
            words = [w.strip('"') for w in shlex.split(text, posix=False)]
        except ValueError:
            words = []
        if not words or len(text.splitlines()) > 1:
            return {}, "I can't read that. Paste the add-on's settings, or the one line that runs it."
        name = next((w for w in reversed(words[1:]) if not w.startswith("-")), words[0])
        got = {re.sub(r"[^A-Za-z0-9_-]", "", os.path.basename(name).replace("mcp-server-", "").replace("server-", ""))[:30] or "addon":
               {"command": words[0], "args": words[1:]}}
    bad = [k for k, v in got.items() if not good(k, v)] if isinstance(got, dict) and got else ["?"]
    if bad:
        return {}, "That isn't an add-on I can use: it needs a name and a command."
    return {k: {x: v[x] for x in ("command", "args", "env", "url") if x in v} for k, v in got.items()}, ""


def tidy(s, most):
    return re.sub(r"[\[\]]{2,}", "", re.sub(r"\s+", " ", str(s)))[:most].strip()


def arguments(tool):
    """'city: string, days?: integer'"""
    shape = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
    need = shape.get("required") if isinstance(shape.get("required"), list) else []
    has = shape.get("properties") if isinstance(shape.get("properties"), dict) else {}
    return ", ".join(f"{tidy(k, 30)}{'' if k in need else '?'}: {tidy(v.get('type', 'any') if isinstance(v, dict) else 'any', 20)}"
                     for k, v in list(has.items())[:8])


def only_looks(tool):
    """Does this tool only look something up? (Its maker says so; otherwise you're asked first.)"""
    hints = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
    return hints.get("readOnlyHint") is True and hints.get("destructiveHint") is not True


def wanted(reply):
    """The brain's "[[USE: weather.forecast {"city": "Delhi"}]]" -> ('weather.forecast', {'city': 'Delhi'}), or None."""
    m = re.search(r"\[\[\s*USE\s*:?\s*([A-Za-z0-9_-]+\.[\w./-]+)\s*", reply or "", re.I)
    if not m:
        return None
    rest = reply[m.end():]
    if rest.startswith("{"):
        try:
            args, _ = json.JSONDecoder().raw_decode(rest)
        except ValueError:
            return None
        return (m.group(1), args) if isinstance(args, dict) else None
    return m.group(1), {}
