"""Is another app using the microphone right now (a call or meeting)?

Windows records every app's microphone use under
HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone. LastUsedTimeStop == 0 means
"in use right now". The assistant never opens the mic while any other app is using it,
and drops its own recording the moment a call starts.
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time
import uuid
import winreg

KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
OWN = ("ffmpeg.exe",)  # the assistant's old recorder
# Pluto's own Python (the venv's, and the installed Python it runs on), named the way Windows writes it (\ -> #): if
# Windows records Pluto's own listening, that mustn't count as "another app is using the mic" (Pluto would pause for
# good). Only these exact files: another Python program on the mic still counts.
OWN_PATHS = {os.path.join(os.path.dirname(e), n).replace("\\", "#").lower()
             for e in {sys.executable, getattr(sys, "_base_executable", "")} if e for n in ("python.exe", "pythonw.exe")}


def _subkeys(root, path):
    try:
        k = winreg.OpenKey(root, path)
    except OSError:
        return
    i = 0
    while True:
        try:
            yield winreg.EnumKey(k, i)
        except OSError:
            return
        i += 1


MAX_HOURS = 12  # an "in use" entry older than this is a leftover (Windows sometimes never clears them)


def _in_use(root, path):
    try:
        with winreg.OpenKey(root, path) as k:
            start = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
            stop = winreg.QueryValueEx(k, "LastUsedTimeStop")[0]
    except OSError:
        return False
    if not start or stop != 0:
        return False
    now = (time.time() + 11644473600) * 10_000_000  # Windows FILETIME
    return (now - start) / 36e9 < MAX_HOURS


class _Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _running_exes():
    """Every running program's file name, lower case. Asked of Windows directly (Unicode names, about 1 ms): 'tasklist'
    took a few hundred ms each time during a call, and its text, read in the wrong code page, could stop with an error
    on a program named with letters like ü."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_Entry)]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snap and snap != ctypes.c_void_p(-1).value:
            try:
                e, names = _Entry(), set()
                e.dwSize = ctypes.sizeof(_Entry)
                ok = k32.Process32FirstW(snap, ctypes.byref(e))
                while ok:
                    names.add(e.szExeFile.lower())
                    ok = k32.Process32NextW(snap, ctypes.byref(e))
                if names:
                    return names
            finally:
                k32.CloseHandle(snap)
    except (OSError, AttributeError):
        pass
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, encoding="oem",
                         errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    return {line.split('","')[0].strip('"').lower() for line in out.splitlines() if line}


def _pretty(name):
    if "#" in name:  # desktop app: path with # instead of \
        return name.split("#")[-1]
    return name.split("_")[0].split(".")[-1]  # store app: Publisher.AppName_hash


def users():
    """Names of apps using the microphone right now (excluding the assistant itself)."""
    out, running = [], None
    for sub in _subkeys(winreg.HKEY_CURRENT_USER, KEY):
        if sub == "NonPackaged":
            for app in _subkeys(winreg.HKEY_CURRENT_USER, KEY + "\\NonPackaged"):
                if app.lower().endswith(OWN) or app.lower() in OWN_PATHS:
                    continue
                if _in_use(winreg.HKEY_CURRENT_USER, KEY + "\\NonPackaged\\" + app):
                    running = running if running is not None else _running_exes()
                    if _pretty(app).lower() in running:  # program really open
                        out.append(_pretty(app))
        elif _in_use(winreg.HKEY_CURRENT_USER, KEY + "\\" + sub):
            out.append(_pretty(sub))
    return out


# ---- the screen is off: should Pluto's mic close too? ----
# An open mic counts as audio playing, and Windows won't let a PC go to sleep by itself while audio plays. So with the
# mic always open, a laptop on battery would never sleep. When its screen goes off on battery, or its lid is shut, Pluto
# closes the mic; it opens again as soon as the screen is back on.
SCREEN_OFF = ("plugged", "always", "never")  # with the screen off, listen: only when plugged in (default), always, never
_power = {"screen": 1, "lid": 1}  # as Windows last reported: screen 0 off, 1 on, 2 dimmed; lid 0 shut, 1 open
_watch = []  # what Windows calls back into: must stay alive


class _GUID(ctypes.Structure):
    _fields_ = [("d", ctypes.c_ubyte * 16)]


class _PowerSetting(ctypes.Structure):  # POWERBROADCAST_SETTING
    _fields_ = [("guid", _GUID), ("size", wt.DWORD), ("value", wt.DWORD)]


class _Subscribe(ctypes.Structure):  # DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS
    _fields_ = [("callback", ctypes.c_void_p), ("context", ctypes.c_void_p)]


_ON_POWER = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.c_void_p)


def watch_power():
    """Ask Windows to say when the screen goes off or on and when the lid is shut or opened (it also says how they are
    now). True if it will. If it can't, Pluto simply listens all the time."""
    if _watch:
        return True
    names = {uuid.UUID("6fe69556-704a-47a0-8f24-c28d936fda47").bytes_le: "screen",  # GUID_CONSOLE_DISPLAY_STATE
             uuid.UUID("ba3e0f4d-b817-4094-a2d1-d56379e6a0f3").bytes_le: "lid"}     # GUID_LIDSWITCH_STATE_CHANGE

    def changed(context, kind, setting):
        if kind == 0x8013 and setting:  # PBT_POWERSETTINGCHANGE
            s = ctypes.cast(setting, ctypes.POINTER(_PowerSetting)).contents
            what = names.get(bytes(s.guid.d))
            if what and s.size >= 4:
                _power[what] = s.value
        return 0
    try:
        register = ctypes.WinDLL("powrprof").PowerSettingRegisterNotification
        register.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        fn = _ON_POWER(changed)
        sub = _Subscribe(ctypes.cast(fn, ctypes.c_void_p).value, None)
        ok = []
        for guid in names:
            g, handle = _GUID((ctypes.c_ubyte * 16)(*guid)), ctypes.c_void_p()
            if register(ctypes.byref(g), 2, ctypes.byref(sub), ctypes.byref(handle)) == 0:  # DEVICE_NOTIFY_CALLBACK
                ok.append(handle)
        _watch.extend([fn, sub, *ok] if ok else [])
        return bool(ok)
    except (OSError, AttributeError):
        return False


class _PowerStatus(ctypes.Structure):  # SYSTEM_POWER_STATUS
    _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_byte), ("saver", ctypes.c_byte),
                ("life", wt.DWORD), ("full", wt.DWORD)]


def on_battery():
    s = _PowerStatus()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))) and s.ac == 0


class _LastInput(ctypes.Structure):  # LASTINPUTINFO
    _fields_ = [("size", wt.UINT), ("tick", wt.DWORD)]


def idle_seconds():
    """How long since anyone touched the keyboard, mouse or touchpad."""
    li = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - li.tick) & 0xFFFFFFFF) / 1000


def screen_is_off():
    return _power["screen"] == 0


def resting(choice="plugged"):
    """Should the mic be closed now because the screen is off? (choice: one of SCREEN_OFF)"""
    if not screen_is_off() or choice == "always":
        return False
    if idle_seconds() < 5:  # someone is using the PC, whatever Windows last said about the screen
        return False
    return choice == "never" or _power["lid"] == 0 or on_battery()


if __name__ == "__main__":
    u = users()
    print("Microphone in use by: " + ", ".join(u) if u else "Microphone is free")
