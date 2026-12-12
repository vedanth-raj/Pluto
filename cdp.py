"""Minimal Chrome DevTools Protocol client (no installs: uses websocket-client, already on this PC).

Chrome runs with its own profile folder, so it never touches your normal Chrome sign-ins,
and the debugging port only listens on this computer (127.0.0.1).
"""
import base64
import itertools
import json
import os
import socket
import subprocess
import time
import urllib.parse
import urllib.request
import zlib

try:
    import websocket
except ImportError:  # e.g. Pluto's voice environment: borrow websocket-client (pure Python) from the main Python install
    import site
    import sys
    for p in (os.path.join(sys.base_prefix, "Lib", "site-packages"), site.getusersitepackages()):
        if os.path.isdir(os.path.join(p, "websocket")) and p not in sys.path:
            sys.path.append(p)
    import websocket

def find_chrome(exists=os.path.exists, local=None):
    """Chrome (for everyone, or just this user), else Edge (every Windows PC has it; it speaks the same protocol)."""
    local = os.environ.get("LOCALAPPDATA", "") if local is None else local
    for exe in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                os.path.join(local, r"Google\Chrome\Application\chrome.exe") if local else "",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if exe and exists(exe):
            return exe
    return None


CHROME = find_chrome() or r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _port_open(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _json(port, path, method="GET"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode())


class Browser:
    def __init__(self, profile_dir, port=None, headless=False, chrome=None):
        # each Windows user's own (12 Dec: with one port for everyone, a second user's Pluto drove the first user's Chrome)
        port = port or 9333 + zlib.crc32(os.environ.get("USERNAME", "").lower().encode()) % 400
        self.port, self.proc = port, None
        if not _port_open(port):
            chrome = chrome or find_chrome()
            if not chrome or not os.path.exists(chrome):
                raise RuntimeError("Neither Chrome nor Edge is installed, so there's no browser to use")
            os.makedirs(profile_dir, exist_ok=True)
            args = [chrome, f"--remote-debugging-port={port}", f"--user-data-dir={profile_dir}",
                    "--no-first-run", "--no-default-browser-check"]
            if headless:
                args += ["--headless=new", "--disable-gpu"]
            self.proc = subprocess.Popen(args + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(80):
                if _port_open(port):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("Chrome did not start its debugging port")
            time.sleep(0.5)

    def tabs(self):
        """Web pages, most recently used first (Chrome's own order)."""
        return [t for t in _json(self.port, "/json/list")
                if t.get("type") == "page" and not t.get("url", "").startswith(("devtools://", "chrome-extension://"))]

    def open(self, url):
        t = _json(self.port, "/json/new?" + urllib.parse.quote(url, safe=":/?&=%#"), method="PUT")
        page = Page(t["webSocketDebuggerUrl"])
        page.wait_loaded()
        return page

    def current(self):
        tabs = [t for t in self.tabs() if t.get("url", "").startswith(("http://", "https://", "file://"))]
        if not tabs:
            raise RuntimeError("No web page is open in the operator's Chrome window")
        return Page(tabs[0]["webSocketDebuggerUrl"]), tabs[0]["url"]

    def quit(self):
        if self.proc:
            self.proc.terminate()


class Page:
    def __init__(self, ws_url):
        # suppress_origin: Chrome accepts local clients without an Origin header, so no
        # --remote-allow-origins flag is needed and web pages cannot reach the port.
        self.ws = websocket.create_connection(ws_url, timeout=60, suppress_origin=True)
        self.ids = itertools.count(1)

    def call(self, method, **params):
        i = next(self.ids)
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})

    def eval(self, js):
        r = self.call("Runtime.evaluate", expression=js, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError("page script failed: " + (d.get("exception", {}).get("description") or d.get("text", "")))
        return r.get("result", {}).get("value")

    def wait_loaded(self, wait=15):
        end = time.time() + wait
        while time.time() < end:
            try:
                if self.eval("document.readyState === 'complete' && location.href !== 'about:blank'"):
                    return
            except RuntimeError:
                pass
            time.sleep(0.25)

    def goto(self, url, wait=15):
        self.call("Page.navigate", url=url)
        time.sleep(0.3)
        self.wait_loaded(wait)

    def screenshot(self, path):
        data = self.call("Page.captureScreenshot", format="png")["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))
        return path

    def close(self):
        self.ws.close()
