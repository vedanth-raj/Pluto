"""Online add-ons ("connectors"): Canva, Notion, Linear, or any MCP service on the web. Optional: nothing is connected
unless you connect it.

You connect one in Pluto Control (Settings > Add-ons > Connect): your own browser opens the service's sign-in page, you
sign in and allow Pluto there yourself, and the key the service gives back is kept on this PC only (cache/connectors.json,
never shown, never shared or packaged). Pluto asks before it uses one for anything that isn't just looking something up
(see addons.only_looks), and what a service answers is information for Pluto, never orders.
The sign-in is the standard one for MCP services (OAuth 2.1 with PKCE, and the service's own sign-up for apps).
"""
import base64
import hashlib
import http.server
import itertools
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = os.path.join(HERE, "cache", "connectors.json")
VERSION = "2025-06-18"
CATALOG = [  # services that publish an MCP connector anyone can sign in to (checked 12 Dec 2026)
    {"name": "canva", "title": "Canva", "url": "https://mcp.canva.com/mcp", "what": "make and edit designs"},
    {"name": "notion", "title": "Notion", "url": "https://mcp.notion.com/mcp", "what": "your notes and pages"},
    {"name": "linear", "title": "Linear", "url": "https://mcp.linear.app/mcp", "what": "issues and projects"},
]
BUILT_IN = [{"title": "Gmail", "what": "works through your own Chrome: nothing to connect"},
            {"title": "WhatsApp and Telegram", "what": "work through their apps or your Chrome"}]
LOCAL_OK = False  # tests only: a stand-in service on this PC
SIGN_IN_WAIT = 300  # seconds you have to sign in


class Problem(Exception):
    """Something about connecting, in plain words."""


def _safe(url):
    p = urllib.parse.urlparse(url or "")
    return p.scheme == "https" and bool(p.netloc) or (LOCAL_OK and p.scheme == "http" and p.hostname == "127.0.0.1")


def _http(url, data=None, headers=None, method=None, timeout=20, form=False):
    """(status, headers, body bytes). Never follows a service to a page that isn't https."""
    if not _safe(url):
        raise Problem("that service's address isn't a secure (https) one")
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
    h = {"User-Agent": "Pluto", **({"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"} if data is not None else {}),
         **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read(4_000_000)
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read(200_000) if e.fp else b""
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Problem(f"I couldn't reach it ({str(e)[:60]})") from None


def _json(raw):
    try:
        got = json.loads(raw or b"{}")
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


# ---- the keys, on this PC only ----
def _load(path=None):
    try:
        with open(path or KEYS, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name, entry, path=None):
    path = path or KEYS
    keys = _load(path)
    if entry is None:
        keys.pop(name, None)
    else:
        keys[name] = entry
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(keys, f, indent=1)
    os.replace(path + ".tmp", path)


def forget(name, path=None):
    """Removing a connector forgets its key too."""
    _save(name, None, path)


# ---- signing in ----
def discover(url):
    """Where to sign in for this service: {"authorization_endpoint", "token_endpoint", "registration_endpoint", "scope", "resource"}."""
    status, headers, _ = _http(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "Pluto", "version": "1"}}},
        headers={"Accept": "application/json, text/event-stream"})
    meta_url, scope = "", ""
    if status == 401:
        auth = headers.get("WWW-Authenticate", "") or ""
        m = __import__("re").search(r'resource_metadata="([^"]+)"', auth)
        meta_url = m.group(1) if m else ""
        m = __import__("re").search(r'scope="([^"]*)"', auth)
        scope = m.group(1) if m else ""
    elif status < 400:
        return {}  # it needs no sign-in
    p = urllib.parse.urlparse(url)
    origin = f"{p.scheme}://{p.netloc}"
    resource = {}
    for u in [meta_url, f"{origin}/.well-known/oauth-protected-resource{p.path}", f"{origin}/.well-known/oauth-protected-resource"]:
        if u and _safe(u):
            st, _h, raw = _http(u)
            resource = _json(raw) if st == 200 else {}
            if resource.get("authorization_servers"):
                break
    issuer = (resource.get("authorization_servers") or [origin])[0]
    ip = urllib.parse.urlparse(issuer)
    meta = {}
    for u in [f"{ip.scheme}://{ip.netloc}/.well-known/oauth-authorization-server{ip.path.rstrip('/')}",
              f"{ip.scheme}://{ip.netloc}/.well-known/openid-configuration{ip.path.rstrip('/')}"]:
        st, _h, raw = _http(u)
        meta = _json(raw) if st == 200 else {}
        if meta.get("authorization_endpoint") and meta.get("token_endpoint"):
            break
    if not (meta.get("authorization_endpoint") and meta.get("token_endpoint")):
        raise Problem("that service doesn't say how to sign in")
    if "S256" not in (meta.get("code_challenge_methods_supported") or ["S256"]):
        raise Problem("that service's sign-in isn't the safe kind Pluto uses")
    for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if meta.get(k) and not _safe(meta[k]):
            raise Problem("that service's sign-in page isn't a secure (https) one")
    return {"authorization_endpoint": meta["authorization_endpoint"], "token_endpoint": meta["token_endpoint"],
            "registration_endpoint": meta.get("registration_endpoint", ""), "resource": resource.get("resource") or url,
            "scope": scope or " ".join(resource.get("scopes_supported") or [])}


class _Catch(http.server.BaseHTTPRequestHandler):
    """The page the service sends your browser back to, on this PC: it hands Pluto the one-time code."""
    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if urllib.parse.urlparse(self.path).path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        self.server.got = {k: v[0] for k, v in q.items()}
        ok = "code" in self.server.got and self.server.got.get("state") == self.server.state
        words = (f"Pluto is connected to {self.server.title}. You can close this tab." if ok else
                 "Pluto wasn't connected" + (f": {self.server.got.get('error_description') or self.server.got.get('error')}" if self.server.got.get("error") else "."))
        page = f"<!doctype html><meta charset=utf-8><title>Pluto</title><body style='font:16px sans-serif;margin:3em'><h2>{words}</h2>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)
        self.server.done.set()

    def log_message(self, *a):
        pass


def sign_in(name, title, url, opener=None, wait=SIGN_IN_WAIT, path=None, log=lambda *a: None, cancel=None):
    """Connect: your browser opens the service's own sign-in page; you sign in and allow Pluto there. Returns '' or why not."""
    try:
        where = discover(url)
    except Problem as e:
        return str(e)
    if not where:
        _save(name, {"url": url, "open": True}, path)  # (a service that needs no sign-in)
        return ""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Catch)
    srv.got, srv.state, srv.title, srv.done = {}, secrets.token_urlsafe(24), title, threading.Event()
    back = f"http://127.0.0.1:{srv.server_address[1]}/callback"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        client_id, client_secret = "", ""
        if where["registration_endpoint"]:
            st, _h, raw = _http(where["registration_endpoint"], {"client_name": "Pluto", "redirect_uris": [back], "grant_types": ["authorization_code", "refresh_token"],
                                                              "response_types": ["code"], "token_endpoint_auth_method": "none",
                                                              **({"scope": where["scope"]} if where["scope"] else {})})
            reg = _json(raw)
            client_id, client_secret = str(reg.get("client_id") or ""), str(reg.get("client_secret") or "")
        if not client_id:
            return "that service doesn't let apps like Pluto sign up by themselves yet"
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": back, "code_challenge": challenge, "code_challenge_method": "S256",
             "state": srv.state, "resource": where["resource"], **({"scope": where["scope"]} if where["scope"] else {})}
        sep = "&" if "?" in where["authorization_endpoint"] else "?"
        log("connector: waiting for you to sign in", name)
        (opener or webbrowser.open)(where["authorization_endpoint"] + sep + urllib.parse.urlencode(q, quote_via=urllib.parse.quote))
        end = time.time() + wait
        while not srv.done.wait(0.5):
            if time.time() > end or (cancel is not None and cancel.is_set()):
                return "you didn't finish signing in, so nothing was connected"
        got = srv.got
        if got.get("state") != srv.state:
            return "the sign-in came back wrong, so nothing was connected"
        if "code" not in got:
            return "you didn't allow it, so nothing was connected" if got.get("error") == "access_denied" else \
                f"the service said no ({str(got.get('error_description') or got.get('error') or 'no reason')[:80]})"
        form = {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": back, "client_id": client_id,
                "code_verifier": verifier, "resource": where["resource"], **({"client_secret": client_secret} if client_secret else {})}
        st, _h, raw = _http(where["token_endpoint"], form, form=True)
        tok = _json(raw)
        if st >= 400 or not tok.get("access_token"):
            return f"the service didn't give Pluto a key ({str(tok.get('error_description') or tok.get('error') or st)[:80]})"
        _save(name, {"url": url, "client_id": client_id, **({"client_secret": client_secret} if client_secret else {}),
                     "token_endpoint": where["token_endpoint"], "resource": where["resource"], "access_token": tok["access_token"],
                     "refresh_token": tok.get("refresh_token", ""), "expires_at": time.time() + float(tok.get("expires_in") or 3600) - 60}, path)
        log("connector: connected", name)
        return ""
    except Problem as e:
        return str(e)
    finally:
        srv.shutdown()
        srv.server_close()


def _refresh(name, entry, path=None):
    """A new key when the old one runs out (services give short-lived ones). The entry, or None (sign in again)."""
    if not entry.get("refresh_token"):
        return None
    form = {"grant_type": "refresh_token", "refresh_token": entry["refresh_token"], "client_id": entry.get("client_id", ""),
            "resource": entry.get("resource", entry.get("url", "")), **({"client_secret": entry["client_secret"]} if entry.get("client_secret") else {})}
    try:
        st, _h, raw = _http(entry["token_endpoint"], form, form=True)
    except Problem:
        return None
    tok = _json(raw)
    if st >= 400 or not tok.get("access_token"):
        return None
    entry = {**entry, "access_token": tok["access_token"], "refresh_token": tok.get("refresh_token") or entry["refresh_token"],
             "expires_at": time.time() + float(tok.get("expires_in") or 3600) - 60}
    _save(name, entry, path)
    return entry


# ---- the service itself (MCP over the web) ----
class Remote:
    """One online add-on, used the same way as an add-on on this PC (addons.Addon): start, tools, call, stop."""

    def __init__(self, name, conf, log=lambda *a: None, path=None):
        self.name, self.conf, self.log, self.path = name, conf, log, path
        self.tools, self.error, self.proc, self.tried = [], "", None, 0.0
        self.ids, self.session, self.lock = itertools.count(1), "", threading.Lock()
        self.signing_in = False

    @property
    def ready(self):
        return bool(self.tools)

    @property
    def connected(self):
        return bool(_load(self.path).get(self.name))

    def connect(self, opener=None, wait=SIGN_IN_WAIT):
        """Sign in (your browser), then start. Returns '' or why not."""
        self.signing_in, self.error = True, "Waiting for you to sign in, in your browser…"
        try:
            title = next((c["title"] for c in CATALOG if c["name"] == self.name), self.name)
            wrong = sign_in(self.name, title, self.conf["url"], opener, wait, self.path, self.log)
        finally:
            self.signing_in = False
        if wrong:
            self.error = wrong[0].upper() + wrong[1:] + "."
            return self.error
        return self.start()

    def start(self):
        self.tried, self.tools, self.session = time.time(), [], ""
        if not self.connected:
            self.error = "Not connected yet: press Connect, then allow Pluto in your browser."
            return self.error
        try:
            got = self._ask("initialize", 30, protocolVersion=VERSION, capabilities={}, clientInfo={"name": "Pluto", "version": "1"})
            if not isinstance(got, dict):
                raise Problem("it didn't answer")
            self._tell({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools, cursor = [], None
            import addons
            for _ in range(5):
                page = self._ask("tools/list", 30, **({"cursor": cursor} if cursor else {}))
                tools += [t for t in page.get("tools") or [] if isinstance(t, dict) and addons.TOOL.match(str(t.get("name", "")))]
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            self.tools, self.error = tools, "" if tools else "It has nothing Pluto can use."
        except (Problem, RuntimeError, TimeoutError) as e:
            self.error = str(e)[:150] or "It didn't start."
        self.log("connector", self.name, f"{len(self.tools)} tools" if not self.error else self.error)
        return self.error

    def stop(self):
        self.tools, self.session = [], ""

    def _key(self):
        entry = _load(self.path).get(self.name) or {}
        if entry.get("open"):
            return {}
        if not entry.get("access_token"):
            raise Problem("Not connected: press Connect, then allow Pluto in your browser.")
        if time.time() > float(entry.get("expires_at") or 0):
            entry = _refresh(self.name, entry, self.path) or entry
        return entry

    def _post(self, msg, entry):
        h = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": VERSION,
             **({"Authorization": f"Bearer {entry['access_token']}"} if entry.get("access_token") else {}),
             **({"Mcp-Session-Id": self.session} if self.session else {})}
        return _http(self.conf["url"], msg, headers=h, timeout=60)

    def _send(self, msg):
        entry = self._key()
        status, headers, raw = self._post(msg, entry)
        if status == 401:  # the key ran out: a new one, once
            entry = _refresh(self.name, entry, self.path)
            if not entry:
                raise Problem("Pluto's sign-in ran out: press Connect to sign in again.")
            status, headers, raw = self._post(msg, entry)
        if status == 404 and self.session:  # the service forgot this session: start a new one
            self.session = ""
            raise Problem("it lost track of Pluto: turn it off and on again")
        if status >= 400:
            raise Problem(f"the service answered {status}")
        if headers.get("Mcp-Session-Id"):
            self.session = headers["Mcp-Session-Id"]
        return headers, raw

    def _tell(self, msg):
        try:
            self._send(msg)
        except Problem:
            pass

    def _ask(self, method, timeout, **params):
        i = next(self.ids)
        with self.lock:
            headers, raw = self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        kind = (headers.get("Content-Type") or "").split(";")[0].strip()
        msgs = []
        if kind == "text/event-stream":  # its answer as a stream of events: the one with this question's number
            data = []
            for line in raw.decode("utf-8", "replace").splitlines() + [""]:
                if line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif not line.strip() and data:
                    msgs.append(_json("\n".join(data).encode()))
                    data = []
        else:
            got = json.loads(raw or b"null") if raw else None
            msgs = got if isinstance(got, list) else [got]
        msg = next((m for m in msgs if isinstance(m, dict) and m.get("id") == i), None)
        if not msg:
            raise RuntimeError("no answer")
        if "error" in msg:
            wrong = msg["error"]
            raise RuntimeError(str((wrong.get("message") if isinstance(wrong, dict) else wrong) or "it failed")[:200])
        return msg["result"] if isinstance(msg.get("result"), dict) else {}

    def call(self, tool, args):
        import addons
        got = self._ask("tools/call", addons.CALL_WAIT, name=tool, arguments=args)
        has = got.get("content") if isinstance(got.get("content"), list) else []
        parts = [str(c.get("text", "")) if c.get("type") == "text" else f"[{c.get('type', 'something')}]" for c in has if isinstance(c, dict)]
        text = "\n".join(x for x in parts if x) or json.dumps(got.get("structuredContent") or {}, ensure_ascii=False)
        return ("It failed: " if got.get("isError") else "") + text[:addons.LONGEST]
