"""Instant app launcher: every Start-menu app (Get-StartApps), matched by name, opened in under a second."""
import difflib
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache", "apps.json")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Spoken names that differ from the Start-menu name, or Windows places that are not apps.
SPECIAL = {
    "settings": "ms-settings:", "windows settings": "ms-settings:", "wifi settings": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth", "sound settings": "ms-settings:sound", "display settings": "ms-settings:display",
    "file explorer": "explorer.exe", "files": "explorer.exe", "explorer": "explorer.exe", "my files": "explorer.exe",
    "downloads": os.path.join(os.path.expanduser("~"), "Downloads"), "documents": os.path.join(os.path.expanduser("~"), "Documents"),
    "task manager": "taskmgr.exe", "control panel": "control.exe", "command prompt": "cmd.exe", "terminal": "wt.exe",
}
ALIASES = {"chrome": "google chrome", "whatsapp": "whatsapp", "telegram": "telegram desktop", "vs code": "visual studio code",
           "vscode": "visual studio code", "code": "visual studio code", "word": "word", "excel": "excel", "outlook": "outlook",
           "teams": "microsoft teams", "zoom": "zoom workplace", "calculator": "calculator", "notepad": "notepad",
           "camera": "camera", "photos": "photos", "spotify": "spotify", "edge": "microsoft edge", "store": "microsoft store"}
AVOID = re.compile(r"uninstall|readme|help|manual|documentation|release notes|website|\bweb\b|beta|license", re.I)
# Common mishearings: tried first, used only if that app is really installed ("open cloud" -> Claude, not Cloud Tools)
MISHEARD = {"cloud": "claude", "clod": "claude", "claud": "claude", "cloud app": "claude", "cloud ai": "claude",
            "plod": "claude", "chat gbt": "chatgpt", "chad gpt": "chatgpt", "what s up": "whatsapp", "whats up": "whatsapp",
            "tele gram": "telegram desktop", "insta": "instagram"}


def refresh():
    """Every Start-menu app, read from Windows again. If Windows can't list them (Get-StartApps is missing on some
    editions, or PowerShell is blocked), the last list is kept: an empty one never replaces it."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN,
                             timeout=60).stdout
        data = json.loads(out or "[]")
        data = [data] if isinstance(data, dict) else data  # one app comes back on its own, not in a list
        apps = [{"name": a["Name"], "id": a["AppID"]} for a in data
                if isinstance(a, dict) and a.get("Name") and a.get("AppID")]
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        apps = []
    if not apps:
        return _cached() or []
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(apps, f, ensure_ascii=False)
        os.replace(CACHE + ".tmp", CACHE)
    except OSError:
        pass
    return apps


def _cached():
    try:
        with open(CACHE, encoding="utf-8") as f:
            apps = json.load(f)
        return apps if isinstance(apps, list) else None
    except (OSError, ValueError):
        return None


def load():
    return _cached() or refresh()


def _n(s):
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def find(spoken, apps, min_score=60):
    """Best Start-menu app for what was said, or None. Only a real name match counts (not a loose look-alike:
    'YouTube Studio' must not open OBS Studio); anything vaguer is left to Pluto's brain."""
    q = _n(spoken)
    if q in MISHEARD:
        fixed = _best(MISHEARD[q], apps, 80)
        if fixed:
            return fixed
    q = ALIASES.get(q, q)
    if not q:
        return None
    return _best(q, apps, min_score)


def _best(q, apps, min_score):
    q = ALIASES.get(q, q)
    scored = []
    for a in apps:
        n = _n(a["name"])
        if n == q:
            s = 100
        elif n.startswith(q + " ") or n.startswith(q):
            s = 80
        elif q in n.split() or f" {q} " in f" {n} ":
            s = 70
        else:
            s = int(difflib.SequenceMatcher(None, q, n).ratio() * 60)
        if AVOID.search(a["name"]) and not AVOID.search(q):
            s -= 25
        scored.append((s, -len(n), a))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return scored[0][2] if scored and scored[0][0] >= min_score else None


def open_app(spoken, apps, visible=True):
    """Open by name, on screen like a person (Windows key, type the name, Enter; it comes to the front).
    Returns the display name opened, or None if no such app is installed."""
    key = _n(spoken)
    if key in SPECIAL:
        os.startfile(SPECIAL[key])
        return spoken
    a = find(spoken, apps)
    if not a:
        return None
    if visible:
        try:
            import desktop
            desktop.open_visibly(a["name"], a)
            return a["name"]
        except Exception:
            pass  # keyboard or window trouble: start it directly instead
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{a['id']}"], creationflags=NOWIN)
    return a["name"]
