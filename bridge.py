"""Pluto's side of the Pluto Bridge Chrome extension: control a tab in YOUR Chrome (your logins).

Pluto runs a WebSocket server on 127.0.0.1 only. The extension connects with a secret token (stored in the
extension's config.js, git-ignored), and must come from a chrome-extension:// origin, so websites cannot use it.
ExtPage has the same methods as cdp.Page, so the browser agent works unchanged.
"""
import itertools
import json
import os
import secrets
import site
import sys
import threading
import time

try:
    from websockets.sync.server import serve
except ImportError:  # Pluto's voice environment: borrow 'websockets' from the main Python install
    for p in (os.path.join(sys.base_prefix, "Lib", "site-packages"), site.getusersitepackages()):
        if os.path.isdir(os.path.join(p, "websockets")) and p not in sys.path:
            sys.path.append(p)
    from websockets.sync.server import serve

import cdp

HERE = os.path.dirname(os.path.abspath(__file__))
EXT = os.path.join(HERE, "pluto-bridge-extension")
PORT = 47820


def token():
    """The shared secret, created once and written into the extension's config.js."""
    cfg = os.path.join(EXT, "config.js")
    if os.path.exists(cfg):
        txt = open(cfg, encoding="utf-8").read()
        if '"token": "' in txt:
            return txt.split('"token": "')[1].split('"')[0]
    tok = secrets.token_urlsafe(32)
    os.makedirs(EXT, exist_ok=True)
    with open(cfg, "w", encoding="utf-8") as f:
        f.write("// Created by Pluto. Secret: keep private (git-ignored). Change it by deleting this file and restarting Pluto,\n"
                "// then reload the extension in chrome://extensions.\n"
                f'const PLUTO = {{"port": {PORT}, "token": "{tok}"}};\n')
    return tok


class Bridge:
    def __init__(self, log=lambda *a: None):
        self.log, self.tok = log, token()
        self.conn, self.waiting, self.ids, self.lock = None, {}, itertools.count(1), threading.Lock()

    def start(self):
        threading.Thread(target=self._serve, daemon=True).start()
        threading.Thread(target=self._keepalive, daemon=True).start()
        return self

    def _serve(self):
        try:
            with serve(self._handler, "127.0.0.1", PORT, max_size=32 * 1024 * 1024) as server:
                server.serve_forever()
        except OSError as e:
            self.log("bridge: cannot listen", repr(e)[:100])

    def _handler(self, ws):
        path, origin = ws.request.path or "", ws.request.headers.get("Origin", "")
        if f"token={self.tok}" not in path or not origin.startswith("chrome-extension://"):
            self.log("bridge: refused a connection", origin[:60])
            ws.close(1008, "not allowed")
            return
        self.conn = ws
        self.log("bridge: your Chrome is connected")
        try:
            for raw in ws:
                m = json.loads(raw)
                w = self.waiting.get(m.get("id"))
                if w:
                    w["reply"] = m
                    w["event"].set()
        except Exception:
            pass
        finally:
            if self.conn is ws:
                self.conn = None
                self.log("bridge: Chrome disconnected")

    def _keepalive(self):  # also keeps the extension's background worker awake
        while True:
            time.sleep(20)
            if self.conn:
                try:
                    self.request({"op": "ping"}, timeout=10)
                except Exception:
                    pass

    def connected(self):
        return self.conn is not None

    def request(self, payload, timeout=60):
        conn = self.conn
        if not conn:
            raise RuntimeError("the Pluto Bridge extension is not connected")
        i = next(self.ids)
        w = {"event": threading.Event()}
        self.waiting[i] = w
        try:
            with self.lock:
                conn.send(json.dumps({"id": i, **payload}))
            if not w["event"].wait(timeout):
                raise RuntimeError("Chrome did not answer in time")
        finally:
            self.waiting.pop(i, None)
        r = w["reply"]
        if "error" in r:
            raise RuntimeError(r["error"])
        return r.get("result")

    def open_tab(self, url="about:blank"):
        return ExtPage(self, self.request({"op": "open", "url": url})["tabId"])


class ExtPage(cdp.Page):
    """A tab in the user's own Chrome, driven through the extension (same API as cdp.Page)."""

    def __init__(self, bridge, tab_id):  # no websocket of its own
        self.bridge, self.tab_id = bridge, tab_id

    def call(self, method, **params):
        return self.bridge.request({"op": "cdp", "tabId": self.tab_id, "method": method, "params": params}) or {}

    def release(self):
        try:
            self.bridge.request({"op": "release", "tabId": self.tab_id}, timeout=10)
        except Exception:
            pass

    def close(self):
        self.release()
