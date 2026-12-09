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


if __name__ == "__main__":
    u = users()
    print("Microphone in use by: " + ", ".join(u) if u else "Microphone is free")
