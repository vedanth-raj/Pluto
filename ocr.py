"""Read the text on part of the screen with Windows' own OCR (Windows.Media.Ocr): offline, free, nothing leaves the PC,
and nothing is saved to disk (the picture goes to the helper through a pipe, in memory).

For apps that don't tell Windows what's in them (the new WhatsApp is a web page in a WebView2 window: UI Automation
sees only its title-bar buttons), Pluto reads the screen like a person does. About 0.3 s a read once the helper runs.

lines = ocr.read((left, top, right, bottom))  ->  [{"text": "Search or start a new chat", "x": .., "y": .., "w": .., "h": ..,
                                                  "words": [{"text": .., "x": .., "y": .., "w": .., "h": ..}, ...]}, ...]
Boxes are in screen pixels, the same ones desktop.click() takes.
"""
import base64
import ctypes
import json
import queue
import subprocess
import threading

import numpy as np

import desktop

SERVER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$task = $asTask.MakeGenericMethod([Windows.Media.Ocr.OcrResult])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
function Esc($s) { ($s -replace '\\', '\\' -replace '"', '\"' -replace "[\x00-\x1f]", ' ') }
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($line -eq $null) { break }
    try {
        if ($eng -eq $null) { throw 'no OCR language installed' }
        $p = $line.Split(' ')
        $bytes = [Convert]::FromBase64String($p[2])
        $buf = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes)
        $bmp = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer($buf,
            [Windows.Graphics.Imaging.BitmapPixelFormat]::Gray8, [int]$p[0], [int]$p[1])
        $t = $task.Invoke($null, @($eng.RecognizeAsync($bmp))); $t.Wait(-1) | Out-Null
        $out = New-Object System.Text.StringBuilder
        [void]$out.Append('{"ok":true,"lines":[')
        $first = $true
        foreach ($l in $t.Result.Lines) {
            if (-not $first) { [void]$out.Append(',') }; $first = $false
            [void]$out.Append('{"t":"' + (Esc $l.Text) + '","w":[')
            $fw = $true
            foreach ($w in $l.Words) {
                if (-not $fw) { [void]$out.Append(',') }; $fw = $false
                $r = $w.BoundingRect
                [void]$out.Append('["' + (Esc $w.Text) + '",' + [int]$r.X + ',' + [int]$r.Y + ',' + [int]$r.Width + ',' + [int]$r.Height + ']')
            }
            [void]$out.Append(']}')
        }
        [void]$out.Append(']}')
        $bmp.Dispose()
        [Console]::Out.WriteLine($out.ToString())
    } catch {
        [Console]::Out.WriteLine('{"ok":false,"error":"' + (Esc "$_") + '"}')
    }
}
"""


class _Reader:
    """The PowerShell helper: started on first use, restarted if it dies or hangs (like uia's)."""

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

    def read(self, gray, timeout=8.0):
        h, w = gray.shape
        msg = f"{w} {h} {base64.b64encode(np.ascontiguousarray(gray).tobytes()).decode()}\n"
        with self.lock:
            for attempt in (0, 1):
                fresh = self.proc is None or self.proc.poll() is not None
                if fresh:
                    self._start()
                try:
                    self.proc.stdin.write(msg)
                    self.proc.stdin.flush()
                    line = self.lines.get(timeout=timeout + (8 if fresh else 0))  # the first read loads Windows' OCR
                except (OSError, ValueError, queue.Empty):
                    line = None
                if line:
                    try:
                        return json.loads(line)
                    except ValueError:
                        return {"ok": False, "error": "unreadable answer"}
                self.stop()  # hung or died: a fresh helper, once more
            return {"ok": False, "error": "the OCR helper didn't answer"}

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass


READER = _Reader()


def grab(rect):
    """The screen inside rect (left, top, right, bottom), as grey pixels (rows x columns, 0-255)."""
    vx, vy, vw, vh = desktop.virtual_screen()  # any monitor (WhatsApp may be on a second one), not just the main one
    left, top = max(vx, int(rect[0])), max(vy, int(rect[1]))
    right, bottom = min(vx + vw, int(rect[2])), min(vy + vh, int(rect[3]))
    w, h = right - left, bottom - top
    if w < 8 or h < 8:
        return None
    u32, g32 = desktop.user32, desktop.gdi32
    sdc = u32.GetDC(None)
    mdc = g32.CreateCompatibleDC(sdc)
    bits = ctypes.c_void_p()
    bmi = desktop.BMIH(biSize=ctypes.sizeof(desktop.BMIH), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
    bmp = g32.CreateDIBSection(mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    try:
        g32.SelectObject(mdc, bmp)
        g32.BitBlt(mdc, 0, 0, w, h, sdc, left, top, 0x00CC0020)  # SRCCOPY
        img = np.ctypeslib.as_array((ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)).reshape(h, w, 4)
        grey = (img[..., 2] * 0.299 + img[..., 1] * 0.587 + img[..., 0] * 0.114).astype(np.uint8)
    finally:
        g32.DeleteObject(bmp)
        g32.DeleteDC(mdc)
        u32.ReleaseDC(None, sdc)
    return grey


def read(rect, timeout=8.0):
    """The text lines inside rect, top to bottom, with boxes in screen pixels. [] if there's nothing (or OCR failed)."""
    grey = grab(rect)
    if grey is None:
        return []
    if grey.mean() < 110:  # dark mode: light text on dark works less well, so flip it
        grey = 255 - grey
    ans = READER.read(grey, timeout)
    if not ans.get("ok"):
        raise OSError(ans.get("error") or "OCR failed")
    vx, vy, _w, _h = desktop.virtual_screen()  # (where grab() started: below zero on a monitor to the left of the main one, or above)
    left, top = max(vx, int(rect[0])), max(vy, int(rect[1]))
    out = []
    for ln in ans.get("lines", []):
        words = [{"text": t, "x": x + left, "y": y + top, "w": w, "h": h} for t, x, y, w, h in ln["w"]]
        if not words:
            continue
        x0, y0 = min(w["x"] for w in words), min(w["y"] for w in words)
        x1, y1 = max(w["x"] + w["w"] for w in words), max(w["y"] + w["h"] for w in words)
        out.append({"text": ln["t"], "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "words": words})
    return sorted(out, key=lambda ln: (ln["y"], ln["x"]))


def centre(line):
    return line["x"] + line["w"] / 2, line["y"] + line["h"] / 2
