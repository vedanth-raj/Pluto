"""Pluto's eyes that need no internet: the buttons, boxes, lists and switches in a window, read through Windows UI
Automation (what screen readers use). Exact positions, real names, on/off states, in a fraction of a second.

Used by the offline task helper (local_agent.py) and the instant commands (quick.py). Nothing is saved anywhere.
A small PowerShell helper (built into Windows, no extra packages) stays running and answers each request.
"""
import ctypes
import ctypes.wintypes as wt
import json
import queue
import subprocess
import threading
import time

user32 = ctypes.windll.user32

SERVER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TogglePattern]::ToggleStateProperty
$cr = New-Object System.Windows.Automation.CacheRequest
foreach ($p in @($A::NameProperty, $A::ControlTypeProperty, $A::BoundingRectangleProperty, $A::IsEnabledProperty,
                 $A::IsPasswordProperty, $A::IsTogglePatternAvailableProperty, $TS)) { $cr.Add($p) }
$cr.AutomationElementMode = [System.Windows.Automation.AutomationElementMode]::None
$cond = New-Object System.Windows.Automation.PropertyCondition($A::IsOffscreenProperty, $false)
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  try {
    if ($line -eq 'focus') {
      $c = $A::FocusedElement.Current
      [Console]::Out.WriteLine((ConvertTo-Json -Compress @{ok = $true; name = [string]$c.Name; secret = [bool]$c.IsPassword}))
      [Console]::Out.Flush()
      continue
    }
    $root = $A::FromHandle([IntPtr][long]$line)
    $h = $cr.Activate()
    try { $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond) } finally { $h.Dispose() }
    $out = New-Object System.Collections.Generic.List[object]
    foreach ($e in $all) {
      try {
        $c = $e.Cached
        $r = $c.BoundingRectangle
        if ($r.IsEmpty -or [double]::IsInfinity($r.X) -or [double]::IsInfinity($r.Width) -or $r.Width -lt 2 -or $r.Height -lt 2) { continue }
        $state = ''  # (not $t: PowerShell names ignore case, and $T is the toggle pattern)
        if ($e.GetCachedPropertyValue($A::IsTogglePatternAvailableProperty)) {
          try { $state = [string]$e.GetCachedPropertyValue($TS) } catch {} }
        $out.Add(@($c.ControlType.ProgrammaticName.Substring(12), [string]$c.Name, [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height,
                   [bool]$c.IsEnabled, $state, [bool]$c.IsPassword))
      } catch {}
      if ($out.Count -ge 600) { break }
    }
    [Console]::Out.WriteLine((ConvertTo-Json -Compress -Depth 3 @{ok = $true; items = $out}))
  } catch {
    [Console]::Out.WriteLine((ConvertTo-Json -Compress @{ok = $false; error = $_.Exception.Message}))
  }
  [Console]::Out.Flush()
}
"""
assert '"' not in SERVER  # it is passed as one command-line argument: single quotes only

# Things a person clicks or types into. Text, panes and groups are left out (they'd only crowd the list).
CLICKABLE = {"Button", "Edit", "ListItem", "MenuItem", "TabItem", "Hyperlink", "CheckBox", "RadioButton", "ComboBox", "TreeItem",
             "Slider", "SplitButton", "DataItem", "Document", "Spinner", "Custom"}


class _Reader:
    """The PowerShell helper: started on first use, restarted if it dies or hangs."""

    def __init__(self):
        self.lock, self.proc, self.lines = threading.Lock(), None, queue.Queue()

    def _start(self):
        self.proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", SERVER],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines, out = queue.Queue(), self.proc.stdout
        self.lines = lines

        def pump():
            for line in out:
                lines.put(line)
            lines.put(None)
        threading.Thread(target=pump, daemon=True).start()

    def read(self, hwnd, timeout=8.0):
        with self.lock:
            for attempt in (0, 1):
                if self.proc is None or self.proc.poll() is not None:
                    self._start()
                try:
                    self.proc.stdin.write(f"{int(hwnd)}\n")
                    self.proc.stdin.flush()
                    line = self.lines.get(timeout=timeout + (6 if attempt == 0 and self.proc else 0))
                except (OSError, ValueError, queue.Empty):
                    line = None
                if line:
                    try:
                        return json.loads(line)
                    except ValueError:
                        return {"ok": False, "error": "unreadable answer"}
                self.stop()  # hung or died: start a fresh helper and try once more
            return {"ok": False, "error": "the window didn't answer"}

    def focus(self, timeout=1.5):
        """The box the cursor is in: {'name': ..., 'secret': True for a password box}; {} if it can't be told quickly
        (or the helper isn't running: it starts with the first look at a window)."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                return {}
            try:
                self.proc.stdin.write("focus\n")
                self.proc.stdin.flush()
                return json.loads(self.lines.get(timeout=timeout) or "{}")
            except (OSError, ValueError, queue.Empty):
                self.stop()  # a late answer would be taken for the next one
                return {}

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass


READER = _Reader()


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


_IID_IACC = _GUID(0x618736E0, 0x3C3D, 0x11CF, (ctypes.c_ubyte * 8)(0x81, 0x0C, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71))
_WOKEN = {}  # window -> when it was asked to build its accessibility tree
_ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _wake(hwnd):
    """Chrome, Edge, WhatsApp, Teams, VS Code... (Chromium inside) only list their page contents after a screen reader
    asks for them. Ask once, like a screen reader does. Returns True if it was the first time."""
    if time.time() - _WOKEN.get(hwnd, 0) < 600:
        return False
    _WOKEN[hwnd] = time.time()
    kids = []

    def each(h, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, buf, 64)
        if buf.value.startswith("Chrome_RenderWidgetHostHWND"):
            kids.append(h)
        return True
    user32.EnumChildWindows(wt.HWND(hwnd), _ENUM(each), 0)
    ctypes.windll.ole32.CoInitialize(None)
    for h in kids + [hwnd]:
        ptr = ctypes.c_void_p()
        try:
            if ctypes.windll.oleacc.AccessibleObjectFromWindow(wt.HWND(h), ctypes.c_long(-4), ctypes.byref(_IID_IACC),
                                                               ctypes.byref(ptr)) == 0 and ptr.value:
                vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(ptr)  # Release
        except OSError:
            pass
    return True


def window_rect(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def controls(hwnd, limit=90):
    """What you can click or type into in this window, top to bottom, left to right:
    [{'n': 1, 'kind': 'Button', 'name': 'STME group', 'x': 252, 'y': 549, 'w': 273, 'h': 63, 'state': 'On'}, ...]
    (screen pixels; 'state' is On/Off for switches and check boxes)."""
    if not hwnd:
        return []
    first = _wake(hwnd)
    res = READER.read(hwnd)
    if first:  # the app is building its tree now: look again in a moment
        time.sleep(0.7)
        res = READER.read(hwnd)
    if not res.get("ok"):
        return []
    left, top, right, bottom = window_rect(hwnd)
    W, H = user32.GetSystemMetrics(78) or user32.GetSystemMetrics(0), user32.GetSystemMetrics(79) or user32.GetSystemMetrics(1)  # all the monitors
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    out = []
    for kind, name, x, y, w, h, enabled, state, *secret in res.get("items") or []:
        name =" ".join(str(name or "").split())[:60]
        if kind not in CLICKABLE or not enabled:
            continue
        if not name and kind != "Edit":
            continue  # an unnamed button can't be told apart from the others
        if kind in ("Document", "Custom") and not state:
            continue  # the whole page: its contents are listed one by one
        cx, cy = x + w / 2, y + h / 2
        if not (max(left, vx) <= cx <= min(right, vx + W) and max(top, vy) <= cy <= min(bottom, vy + H)):
            continue  # off the window or off the screen
        out.append({"kind": kind, "name": name or "text box", "x": x, "y": y, "w": w, "h": h,
                    "state": {"On": "on", "Off": "off", "Indeterminate": ""}.get(state, ""),
                    "secret": bool(secret and secret[0])})  # a password box: Windows itself says so
    # A list row and the button inside it with the same name: keep the smaller (more exact) one
    keep = []
    for c in sorted(out, key=lambda c: c["w"] * c["h"]):
        if any(k["name"] == c["name"] and abs(k["x"] + k["w"] / 2 - c["x"] - c["w"] / 2) < c["w"] / 2 + 1 and
               abs(k["y"] + k["h"] / 2 - c["y"] - c["h"] / 2) < c["h"] / 2 + 1 for k in keep):
            continue
        keep.append(c)
    keep.sort(key=lambda c: (round(c["y"] / 25), c["x"]))
    for i, c in enumerate(keep[:limit], 1):
        c["n"] = i
    return keep[:limit]


def window_items(hwnd, limit=60):
    """controls(), without the window's own minimise / maximise / close buttons (there's a safer way to do those)."""
    items = controls(hwnd, limit=limit + 10)
    left, top, right, _b = window_rect(hwnd) if items else (0, 0, 0, 0)
    items = [c for c in items if not (c["name"] in ("Minimize", "Maximize", "Restore", "Close", "Minimise", "Maximise")
                                      and c["y"] - top < 160 and c["x"] > right - 700)][:limit]
    for i, c in enumerate(items, 1):
        c["n"] = i
    return items


def at(items, x, y):
    """The smallest control under this point of the screen, or None."""
    under = [c for c in items if c["x"] <= x <= c["x"] + c["w"] and c["y"] <= y <= c["y"] + c["h"]]
    return min(under, key=lambda c: c["w"] * c["h"]) if under else None


def typing_secret():
    """Is the cursor in a password box? Windows knows, whatever the box is called. False if it can't be told."""
    return bool(READER.focus().get("secret"))


def describe(items):
    """The list as the offline model reads it: one line each, '[12] Button "STME group"'."""
    lines = []
    for c in items:
        kind = {"Edit": "Box", "ListItem": "Item", "TabItem": "Tab", "Hyperlink": "Link", "CheckBox": "Checkbox"}.get(c["kind"], c["kind"])
        lines.append(f'[{c["n"]}] {kind} "{c["name"]}"' + (f' ({c["state"]})' if c["state"] else ""))
    return "\n".join(lines)


def centre(c):
    return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2


def find(items, words, kinds=None):
    """The control whose name best matches `words` (e.g. 'bluetooth'), or None."""
    want = words.lower().strip()
    best, score = None, 0.0
    for c in items:
        if kinds and c["kind"] not in kinds:
            continue
        name = c["name"].lower()
        s = 1.0 if name == want else 0.8 if name.startswith(want) else 0.6 if want in name else 0.0
        if s > score:
            best, score = c, s
    return best
