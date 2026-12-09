"""Pluto's on-screen look: a glowing animated screen edge and an "Ask Pluto" pill at the top.

Drawn with per-pixel-alpha layered windows (smooth, see-through). Clicks pass through and they never take
keyboard focus. Nothing is drawn (and no CPU is used) while hidden.

Demo:  python overlay.py
"""
import ctypes
import ctypes.wintypes as wt
import math
import queue
import threading
import time

import numpy as np

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels on a 125% scaled screen
except Exception:
    user32.SetProcessDPIAware()

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte), ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]


kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
                                       ctypes.POINTER(wt.POINT), wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]

# Gemini-style flowing colours (RGB): blue, purple, pink, orange, sky, back to blue
PALETTE = np.array([(66, 133, 244), (155, 114, 203), (217, 101, 112), (255, 166, 70), (90, 200, 250), (66, 133, 244)], np.float32) / 255
WHITE = np.array([0.93, 0.95, 1.0], np.float32)


def palette(u):
    u = np.mod(u, 1.0) * (len(PALETTE) - 1)
    i = np.floor(u).astype(int)
    f = (u - i)[..., None]
    return PALETTE[i] * (1 - f) + PALETTE[np.minimum(i + 1, len(PALETTE) - 1)] * f


class Surface:
    """One click-through, always-on-top layered window with a 32-bit premultiplied-alpha buffer."""
    _cls = None

    def __init__(self, x, y, w, h):
        if Surface._cls is None:
            Surface._proc = WNDPROC(lambda h_, m, wp, lp: user32.DefWindowProcW(h_, m, wp, lp))
            wc = WNDCLASSW(lpfnWndProc=Surface._proc, hInstance=kernel32.GetModuleHandleW(None), lpszClassName="PlutoOverlay")
            user32.RegisterClassW(ctypes.byref(wc))
            Surface._cls = "PlutoOverlay"
        ex = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # LAYERED | TRANSPARENT (click-through) | TOPMOST | TOOLWINDOW | NOACTIVATE
        self.hwnd = user32.CreateWindowExW(ex, Surface._cls, "Pluto", 0x80000000, x, y, w, h, None, None,
                                           kernel32.GetModuleHandleW(None), None)
        self.x, self.y, self.w, self.h = x, y, w, h
        try:  # WDA_EXCLUDEFROMCAPTURE: Pluto's own glow never appears in screenshots Pluto takes (or screen shares)
            user32.SetWindowDisplayAffinity(wt.HWND(self.hwnd), 0x11)
        except Exception:
            pass
        self.screen = user32.GetDC(None)
        self.dc = gdi32.CreateCompatibleDC(self.screen)
        bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
        self.bits = ctypes.c_void_p()
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.dc, self.bmp)
        # numpy view straight onto the bitmap's pixels (B, G, R, A rows, top to bottom)
        self.view = np.ctypeslib.as_array((ctypes.c_ubyte * (w * h * 4)).from_address(self.bits.value)).reshape(h, w, 4)
        self.shown = False

    def push(self, rgba_premul, x=None, y=None):
        """rgba_premul: float32 (h, w, 4), colour already multiplied by alpha, 0..1."""
        if x is not None:
            self.x, self.y = x, y
        np.clip(rgba_premul[..., [2, 1, 0, 3]] * 255, 0, 255, out=self.view, casting="unsafe")
        user32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(wt.POINT(self.x, self.y)), ctypes.byref(wt.SIZE(self.w, self.h)),
                                   self.dc, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(BLENDFUNCTION(0, 0, 255, 1)), 2)
        if not self.shown:
            user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self.shown = True

    def push_edge(self, across, along_rgb, k, horizontal, wave=None):
        """Fast glow strip: alpha 'across' the strip times colour 'along' it, written straight into the bitmap.
        wave (W,): brightness along the strip, so the glow moves like a wave with the voice."""
        if horizontal:  # (T, W): across is (T,), along is (W, 3)
            A = across[:, None] * (255.0 * k) if wave is None else np.minimum(across[:, None] * (255.0 * k * wave[None, :]), 255.0)
            cols = [along_rgb[None, :, c] for c in (2, 1, 0)]
        else:  # (H', T): across is (T,), along is (H', 3)
            A = across[None, :] * (255.0 * k)
            cols = [along_rgb[:, c:c + 1] for c in (2, 1, 0)]
        for ch, c in enumerate(cols):
            np.copyto(self.view[..., ch], A * c, casting="unsafe")
        np.copyto(self.view[..., 3], np.broadcast_to(A, self.view.shape[:2]), casting="unsafe")
        user32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(wt.POINT(self.x, self.y)), ctypes.byref(wt.SIZE(self.w, self.h)),
                                   self.dc, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(BLENDFUNCTION(0, 0, 255, 1)), 2)
        if not self.shown:
            user32.ShowWindow(self.hwnd, 4)
            self.shown = True

    def hide(self):
        if self.shown:
            user32.ShowWindow(self.hwnd, 0)
            self.shown = False

    def close(self):
        """Gone for good (the screen changed size: new ones are made). Only from the thread that made it."""
        self.hide()
        user32.DestroyWindow(wt.HWND(self.hwnd))
        gdi32.DeleteObject(self.bmp)
        gdi32.DeleteDC(self.dc)
        user32.ReleaseDC(None, self.screen)


def text_mask(text, w, h, px, font="Segoe UI Variable Display", weight=500, center=False):
    """Anti-aliased white text rendered by Windows, returned as an alpha mask (h, w) 0..1."""
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
    bits = ctypes.c_void_p()
    bmp = gdi32.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    gdi32.SelectObject(dc, bmp)
    hfont = gdi32.CreateFontW(-px, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, font)  # 4 = ANTIALIASED_QUALITY: grey, no colour fringes
    gdi32.SelectObject(dc, hfont)
    gdi32.SetTextColor(dc, 0xFFFFFF)
    gdi32.SetBkMode(dc, 1)
    r = wt.RECT(0, 0, w, h)
    # DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS | DT_NOPREFIX (| DT_CENTER)
    user32.DrawTextW(dc, text, -1, ctypes.byref(r), 0x20 | 0x4 | 0x8000 | 0x800 | (0x1 if center else 0))
    buf = (ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)
    mask = np.frombuffer(buf, np.uint8).reshape(h, w, 4)[..., 1].astype(np.float32) / 255
    gdi32.DeleteObject(hfont)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(dc)
    user32.ReleaseDC(None, screen)
    return mask.copy()


def over(dst, rgb, a):
    """Premultiplied 'over': paint colour rgb ((h,w,3) or (3,)) with alpha a (h,w) onto dst."""
    a = a[..., None]
    dst[..., :3] = rgb * a + dst[..., :3] * (1 - a)
    dst[..., 3:] = a + dst[..., 3:] * (1 - a)


class Overlay:
    def __init__(self):
        self.q = queue.Queue()
        self.mic_level = 0.0
        self.frames = 0
        self.light = False  # True: a white "Ask Pluto" bar with dark text (white mode)

    # ---- called from Pluto (any thread) ----
    def start(self):
        threading.Thread(target=self._keep_running, daemon=True).start()

    def _keep_running(self):
        """Draw; build again when the screen changes size (a monitor plugged in, another resolution), and start again
        after an error, so the glow doesn't vanish for the rest of the day."""
        fails = 0
        while True:
            try:
                if not self._run():
                    return
                fails = 0
            except Exception:
                fails += 1
                if fails > 5:
                    return
                time.sleep(2)

    def show(self, state, text=""):
        """state: 'hello' | 'listening' | 'thinking' | 'speaking'."""
        self.q.put(("show", state, text))

    def hide(self, after=0.0):
        self.q.put(("hide", after, ""))

    def level(self, rms):
        """How loud the voice is right now: yours while you talk, Pluto's while it speaks (the glow waves with it)."""
        self.mic_level = max(self.mic_level, min(1.0, rms * 12))

    # ---- drawing thread ----
    def _run(self):
        W, H = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        s = H / 1080
        T = int(120 * s)  # how far the glow reaches into the screen
        self.edges = [Surface(0, 0, W, T), Surface(0, H - T, W, T)]  # top and bottom only: no glow on the left and right
        PW, PH, pad = int(600 * s), int(78 * s), int(24 * s)
        top = int(18 * s)
        PWW, PHH = PW + 2 * pad, PH + 2 * pad
        self.pill = Surface((W - PWW) // 2, top, PWW, PHH)
        P = 2 * (W + H)
        xs, ys = np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32)
        d = np.arange(T, dtype=np.float32)
        fall = np.minimum(1.0, 0.8 * np.exp(-d / (36 * s)) + 0.5 * np.exp(-d / (5 * s))).astype(np.float32)  # wide soft glow + bright rim
        # position along the screen (0..1), so the colours flow along the top and the bottom
        edges = [(self.edges[0], fall, xs / P, True), (self.edges[1], fall[::-1].copy(), (2 * W + H - xs) / P, True)]
        xn = xs / W  # 0..1 across the screen, for the voice wave
        voice = 0.0  # smoothed voice loudness

        # pill: everything that does not move is drawn once per state into 'base'
        py, px = np.mgrid[0:PHH, 0:PWW].astype(np.float32)
        cx, cy, hw, hh, r = PWW / 2, PHH / 2, PW / 2, PH / 2, PH / 2

        def rrect(oy=0.0):
            qx, qy = np.abs(px - cx) - (hw - r), np.abs(py - cy - oy) - (hh - r)
            return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r

        sd, sd_shadow = rrect(), rrect(4 * s)
        body = np.clip(0.5 - sd, 0, 1)
        shadow = np.clip(np.exp(-np.maximum(sd_shadow, 0) / (9 * s)) * 0.45, 0, 1)
        ring = (np.clip(1.4 - np.abs(sd + 1.2 * s), 0, 1) * 0.9).astype(np.float32)
        ring_rows = np.where(ring.max(1) > 0)[0]
        ring_sel = ring[ring_rows][..., None]
        ring_u = np.arange(PWW, dtype=np.float32) / PWW * 0.8
        mic_c = (pad + PW - PH * 1.25, cy)
        mic_disc = np.clip(PH * 0.34 - np.hypot(px - mic_c[0], py - mic_c[1]) + 0.5, 0, 1)
        mic_glyph = np.zeros_like(body)
        gw = int(PH * 0.6)
        gx0, gy0 = int(mic_c[0] - gw / 2), int(cy - gw / 2)
        mic_glyph[gy0:gy0 + gw, gx0:gx0 + gw] = text_mask("", gw, gw, int(PH * 0.34), "Segoe Fluent Icons", 400, True)
        text_x0, text_w, text_h = int(pad + PH * 1.05), int(PW - PH * 2.6), int(PH * 0.64)
        bg, mic_bg = np.array([0.11, 0.115, 0.13], np.float32), np.array([0.29, 0.35, 0.45], np.float32)
        # small moving parts: orb and sound bars, each in its own little box
        orb_r = PH * 0.28
        ob = int(orb_r + 3)
        ox0, oy0 = int(pad + PH * 0.55) - ob, int(cy) - ob
        oyy, oxx = np.mgrid[-ob:ob, -ob:ob].astype(np.float32) + 0.5
        orb_d, orb_ang = np.hypot(oxx, oyy), np.arctan2(oyy, oxx) / (2 * np.pi)
        orb_shade = (0.75 + 0.25 * np.clip(1 - orb_d / orb_r, 0, 1))[..., None]
        bars_x = pad + PW - PH * 0.55
        bx0, bx1, by0, by1 = int(bars_x - PH * 0.2), int(bars_x + PH * 0.2), int(cy - PH * 0.3), int(cy + PH * 0.3)
        byy, bxx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)

        # white mode: a white bar with dark text; dark mode: a near-black bar with white text
        LIGHT = {"bg": np.array([0.985, 0.985, 0.99], np.float32), "ink": np.array([0.09, 0.1, 0.12], np.float32),
                 "mic_bg": np.array([0.86, 0.89, 0.96], np.float32), "glyph": np.array([0.22, 0.27, 0.38], np.float32), "shadow": 0.28}
        DARK = {"bg": bg, "ink": np.ones(3, np.float32), "mic_bg": mic_bg, "glyph": WHITE, "shadow": 0.45}

        def make_base(text, listening):
            c = LIGHT if self.light else DARK
            img = np.zeros((PHH, PWW, 4), np.float32)
            over(img, np.zeros(3, np.float32), shadow * (c["shadow"] / 0.45))
            over(img, c["bg"], body * (0.97 if self.light else 0.94))
            if text:
                m = np.zeros_like(body)
                m[int(cy - text_h / 2):int(cy - text_h / 2) + text_h, text_x0:text_x0 + text_w] = text_mask(
                    text, text_w, text_h, int(PH * (0.36 if len(text) < 26 else 0.28)))
                over(img, c["ink"], m)
            if listening:
                over(img, c["mic_bg"], mic_disc)
            over(img, c["glyph"], mic_glyph)
            return img

        state, text, base, shown_at, hide_at, vis, target = "hidden", None, None, 0.0, None, 0.0, 0.0
        base_light = self.light
        pending, msg, frame, checked = [], wt.MSG(), 1 / 45, time.time()
        while True:
            t_frame = time.time()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            while True:
                try:
                    pending.append(self.q.get_nowait())
                except queue.Empty:
                    break
            for cmd, a, b in pending:
                if cmd == "show":
                    if vis < 0.05:
                        shown_at = time.time()
                    label = {"listening": b or "Ask Pluto", "thinking": b or "Thinking…", "hello": b or "Pluto is on"}.get(a, b)
                    if base is None or label != text or (a == "listening") != (state == "listening") or base_light != self.light:
                        base, base_light = make_base(label, a == "listening"), self.light
                    state, text, hide_at, target = a, label, None, 1.0
                else:
                    hide_at = time.time() + a
            pending.clear()
            now = time.time()
            if hide_at and now >= hide_at:
                target, hide_at = 0.0, None
            vis += (target - vis) * 0.15
            if target == 0.0 and vis < 0.01:
                if state != "hidden":
                    for e in self.edges:
                        e.hide()
                    self.pill.hide()
                    state, vis, text, base, self.mic_level = "hidden", 0.0, None, None, 0.0
                if now - checked > 2:  # hidden: a good moment to notice the screen changed size
                    checked = now
                    if (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)) != (W, H):
                        for e in self.edges + [self.pill]:
                            e.close()
                        return True  # (what's still in the queue is drawn by the new ones)
                try:
                    pending.append(self.q.get(timeout=0.25))  # idle: no drawing, no CPU
                except queue.Empty:
                    pass
                continue
            t = now - shown_at
            if base_light != self.light:  # the theme changed while the bar is showing: redraw it in the new colours
                base, base_light = make_base(text, state == "listening"), self.light
            speed = {"thinking": 0.45, "speaking": 0.3}.get(state, 0.22)
            lvl = self.mic_level
            self.mic_level *= 0.85
            voice += (lvl - voice) * (0.45 if lvl > voice else 0.12)  # rises fast with each syllable, settles gently
            if state in ("listening", "speaking"):  # the glow waves with the voice: yours, or Pluto's
                breathe = 0.72 + 0.4 * voice
                amp = 0.12 + 1.0 * voice
            else:
                breathe = 0.82 + 0.18 * math.sin(t * (5.0 if state == "thinking" else 2.4))
                amp = 0.15  # thinking: a calm, slow wave
            k = min(1.0, vis * breathe)
            wave = np.maximum(0.15, 1.0 + amp * (0.6 * np.sin(2 * np.pi * (xn * 1.6 - t * 0.9))
                                                 + 0.4 * np.sin(2 * np.pi * (xn * 3.1 + t * 1.3)))).astype(np.float32)
            for surf, across, u, horiz in edges:  # glowing edges
                surf.push_edge(across, palette(u * 2.0 + t * speed), k, horiz, wave)
            img = base.copy()
            rc = palette(ring_u + t * speed)  # flowing coloured outline, only on rows that contain it
            img[ring_rows, :, :3] = rc[None] * ring_sel + img[ring_rows, :, :3] * (1 - ring_sel)
            img[ring_rows, :, 3:] = ring_sel + img[ring_rows, :, 3:] * (1 - ring_sel)
            orb_a = np.clip(orb_r * (0.92 + 0.08 * math.sin(t * 4)) - orb_d + 0.5, 0, 1)
            sub = img[oy0:oy0 + 2 * ob, ox0:ox0 + 2 * ob]
            over(sub, palette(orb_ang + t * speed * 2) * orb_shade, orb_a)
            bars = np.zeros(byy.shape, np.float32)
            for j in range(3):  # sound bars that move with your voice
                amp = 0.28 * lvl if state == "listening" else 0.05
                hgt = PH * (0.14 + amp * (1 + math.sin(t * 9 + j * 1.7)) / 2)
                bx = bars_x + (j - 1) * PH * 0.12
                bars = np.maximum(bars, np.clip(PH * 0.035 - np.abs(bxx - bx) + 0.5, 0, 1) * np.clip(hgt / 2 - np.abs(byy - cy) + 0.5, 0, 1))
            sub = img[by0:by1, bx0:bx1]
            over(sub, (LIGHT if base_light else DARK)["glyph"], bars)
            slide = int((1 - min(1.0, vis * 1.2)) * -40 * s)  # pill slides down while fading in
            self.pill.push(img * min(1.0, vis), self.pill.x, top + slide)
            self.frames += 1
            time.sleep(max(0.0, frame - (time.time() - t_frame)))


if __name__ == "__main__":
    ov = Overlay()
    ov.start()
    time.sleep(0.3)
    ov.show("hello")
    time.sleep(2.2)
    ov.show("listening")
    for i in range(60):
        ov.level(0.03 + 0.04 * abs(math.sin(i / 4)))
        time.sleep(0.05)
    ov.show("thinking", "Open Telegram")
    time.sleep(1.5)
    ov.show("speaking", "Opening Telegram Desktop.")
    time.sleep(1.5)
    ov.hide(0.3)
    time.sleep(1.5)
