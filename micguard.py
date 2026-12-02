"""Is another app using the microphone right now (a call or meeting)?

Windows records every app's microphone use under
HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone. LastUsedTimeStop == 0 means
"in use right now". The assistant never opens the mic while any other app is using it,
and drops its own recording the moment a call starts.
"""
import subprocess
import time
import winreg

KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
OWN = ("ffmpeg.exe",)  # the assistant's own recorder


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


def _running_exes():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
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
                if _in_use(winreg.HKEY_CURRENT_USER, KEY + "\\NonPackaged\\" + app) and not app.lower().endswith(OWN):
                    running = running if running is not None else _running_exes()
                    if _pretty(app).lower() in running:  # program really open
                        out.append(_pretty(app))
        elif _in_use(winreg.HKEY_CURRENT_USER, KEY + "\\" + sub):
            out.append(_pretty(sub))
    return out


if __name__ == "__main__":
    u = users()
    print("Microphone in use by: " + ", ".join(u) if u else "Microphone is free")
