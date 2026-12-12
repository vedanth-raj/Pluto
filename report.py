"""Report a problem: a text file you can read first, then attach to a GitHub issue if you want help.

Nothing is sent anywhere. Pluto Control's "Report a problem" saves it in logs/reports and shows it to you. Private things
are taken out before anything is written: what you said, what Pluto typed or read, chat and contact names, web
addresses (only the site's name is kept), e-mail addresses, phone and other long numbers, your Windows user name and
your name. What's left is how Pluto is set up, what failed, and when (the error kinds and Pluto's own status lines).
"""
import collections
import datetime
import os
import platform
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "logs", "assistant.log")
FOLDER = os.path.join(HERE, "logs", "reports")
ISSUES = "https://github.com/vedanth-raj/Pluto/issues/new"
LINES = 300

STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
# Pluto's own status lines: nothing of yours in them, kept as they are (still scrubbed)
SAFE = re.compile(r"^(starting|ready|ears|internet|bridge:|alive:|restarting after exit code|talk hotkey|brain model|"
                  r"log clean-up|agent slow step|agent gemini \||gemini \||gemini api error|"
                  r"no words in|slow hearing|listening fell behind|long listen|mic |paused|resumed|ollama|offline model|"
                  r"supervisor|update|conversation ended)", re.I)
ERROR = re.compile(r"HTTPError \d+[^>|]{0,40}|\b[A-Z]\w*(?:Error|Exception|Exit)\b(?:\([^)]{0,160}\)?)?|"
                   r"getaddrinfo failed|timed out|exit code \d+")
QUOTED_PATH = re.compile(r"""(['"])[^'"]*[\\/][^'"]*\1""")  # a file's path inside an error can name your files
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
URL = re.compile(r"\b(?:https?://|www\.)([\w.-]+)[^\s'\"<>)|]*", re.I)
NUMBER = re.compile(r"(?<![\w.])\+?\d[\d \-]{5,}\d(?![\w.])")
USERDIR = re.compile(r"([A-Za-z]:\\{1,2}Users\\{1,2})[^\\/'\"\s]+(?: [^\\/'\"\s]+)*", re.I)


OWNER = re.compile(r"\b[\w-]+['’]s\b")  # "Headset (Alex's AirPods)": a device named after its owner
# "a background job failed | <thread> | ValueError: <message> | voice.py:12 hear <- assistant.py:40 run" (crash_note)
CRASH = re.compile(r"(a background job failed|Pluto stopped on an error) \| [^|]* \| ([^|]*) \| (.*)$")
CODE_AT = re.compile(r"[\w.\-]+\.pyw?:\d+ [\w<>.]+(?: <- [\w.\-]+\.pyw?:\d+ [\w<>.]+)*")


def device(text, names=()):
    """A microphone's name without its owner's name in it."""
    return OWNER.sub("[name]'s", scrub(text, names))


def scrub(text, names=()):
    """Take private things out of one line of text."""
    text = USERDIR.sub(r"\1[you]", text)
    text = EMAIL.sub("[email]", text)
    text = URL.sub(lambda m: f"[{m.group(1)}]", text)
    text = NUMBER.sub("[number]", text)
    for n in names:
        if n and len(n) >= 3:
            text = re.sub(rf"(?i)\b{re.escape(n)}\b", "[name]", text)
    return text


def clean_line(line, names=()):
    """One log line as it goes in the report: Pluto's status lines stay; anything else keeps only its kind and the
    error, if there was one. Traceback lines (code, not your words) stay, scrubbed."""
    m = STAMP.match(line.rstrip("\n"))
    if not m:  # a traceback line, under the line it belongs to
        t = line.rstrip()
        return scrub(t, names) if re.match(r"\s+File |\s{4}\S|Traceback|\w+(Error|Exception)\b", t) else None
    ts, rest = m.groups()
    crash = CRASH.match(rest)
    if crash:  # the error's kind and where in Pluto's code (file:line); its message may hold your things: left out
        kind, err, at = crash.group(1), crash.group(2).split(":")[0].strip(), crash.group(3).strip()
        return f"{ts} {kind} | {err}" + (f" | at {at}" if CODE_AT.fullmatch(at) else "")
    if re.match(r"(ready|microphone found|switching microphone|the microphone won't open|your microphone is back)\b", rest):
        return f"{ts} {device(rest, names)}"  # the mic's name helps, its owner's name doesn't
    if SAFE.match(rest):
        return f"{ts} {scrub(rest, names)}"
    kind = re.match(r"([a-z][a-z \-]{0,24}?)(?::|\s\||$)", rest)
    kind = kind.group(1).strip() if kind else "event"
    action = ""
    if kind == "heard":  # "heard: <your words> | brain:gemini | <reply>": only what Pluto did with it
        parts = rest.split(" | ")
        action = " | " + parts[1].split(":")[0] if len(parts) > 1 else ""
    errs = ERROR.findall(rest)
    detail = " | " + scrub(QUOTED_PATH.sub("'[a path]'", "; ".join(dict.fromkeys(errs))), names) if errs else ""
    return f"{ts} {kind} | (details removed){action}{detail}"


def summary(lines):
    """How often each kind of trouble happened in the lines given."""
    c = collections.Counter()
    for ln in lines:
        low = ln.lower()
        if "timed out" in low or "timeouterror" in low:
            c["Google's AI was slow to answer (timed out)"] += 1
        elif "too many requests" in low or "429" in low:
            c["Google's AI free limit reached (429)"] += 1
        elif "service unavailable" in low or " 503" in low:
            c["Google's AI busy (503)"] += 1
        elif "getaddrinfo failed" in low or "internet | is down" in low:
            c["No internet"] += 1
        elif "restarting after exit code" in low:
            c["Pluto restarted (exit code " + re.findall(r"exit code (\d+)", low)[0] + ")"] += 1
        elif "a background job failed" in low:
            c["A background job inside Pluto failed (where: in the log below)"] += 1
        elif "pluto stopped on an error" in low:
            c["Pluto stopped on an error (where: in the log below)"] += 1
        elif "traceback" in low:
            c["A crash inside Pluto (traceback)"] += 1
        elif "agent gave up" in low:
            c["A task couldn't be finished"] += 1
        elif "no current window" in low:
            c["Chrome had no window open"] += 1
        elif "background talk: not answered" in low:
            c["Talk nearby (a film, TV, people) not answered"] += 1
        elif "key was refused" in low or "agent: key refused" in low:
            c["Google refused the Gemini key"] += 1
        elif "no microphone found" in low:
            c["No microphone found"] += 1
        elif "the microphone won't open" in low:
            c["The microphone wouldn't open"] += 1
        elif "mic is muted" in low:
            c["The microphone was muted in Windows"] += 1
        elif "mic is silent" in low:
            c["The microphone sent only silence (muted?)"] += 1
        elif "start-up failed" in low:
            c["Pluto couldn't start"] += 1
        elif "offline brain: download failed" in low:
            c["The offline brain couldn't be downloaded"] += 1
        elif "offline brain | http | 404" in low:
            c["The offline brain isn't downloaded (404)"] += 1
    return c


def build(status, settings, note="", log_path=LOG, now=None, version="dev"):
    """The report's text."""
    now = now or datetime.datetime.now()
    names = [settings.get("user_name", ""), os.environ.get("USERNAME", "")]
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            raw = f.readlines()
    except OSError:
        raw = []
    week = (now - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
    recent = [ln for ln in raw if ln[:10] >= week or not STAMP.match(ln)]
    cleaned = [c for c in (clean_line(ln, names) for ln in raw[-LINES:]) if c]
    yes = lambda v: "yes" if v else "no"  # noqa: E731
    out = [
        f"Pluto problem report, made {now:%d %b %Y %H:%M} on this PC.",
        "Nothing was sent anywhere. Read it first; if you want help, attach it to a new issue at",
        f"{ISSUES}",
        "Taken out: what you said, what Pluto typed or read, names, e-mail addresses, web addresses (only the site's",
        "name is kept), phone and other long numbers, and your Windows user name.",
        "",
        "== What went wrong (your words) ==",
        scrub(note.strip(), names) if note.strip() else "(nothing written)",
        "",
        "== This PC ==",
        f"Pluto version: {version}",
        f"Windows: {platform.platform()}",
        f"Python: {sys.version.split()[0]}",
        f"Microphone: {device(status.get('mic') or 'none found', names)}",
        f"Speech recognition runs on: {status.get('ears') or 'unknown'}",
        "",
        "== Pluto's settings ==",
        f"State: {'Working on a task' if str(status.get('state', '')).startswith('Working') else scrub(str(status.get('state', '?')), names)}",
        f"Mode: {status.get('mode', '?')} | online now: {yes(status.get('online'))} | Gemini key added: {yes(status.get('gemini'))}"
        + (" (refused by Google)" if status.get("key_refused") else ""),
        f"Chrome linked (Pluto Bridge): {yes(status.get('chrome'))}",
        f"Offline model: {status.get('offline_model', '?')}",
        f"Starts with Windows: {yes(status.get('startup'))} | keeps chat history: {yes(status.get('save_history'))} | "
        f"log kept for {status.get('log_days', '?')} days",
        f"Conversation ends after {status.get('convo_quiet', '?')} s of quiet | theme: {status.get('theme', '?')}",
        "",
        "== Trouble in the last 7 days ==",
    ]
    counts = summary(recent)
    out += [f"{n:5}  {what}" for what, n in counts.most_common()] or ["(none found)"]
    out += ["", f"== Pluto's last {len(cleaned)} log lines (private details removed) =="] + cleaned
    return "\n".join(out) + "\n"


def save(status, settings, note="", version="dev", folder=FOLDER, log_path=LOG):
    """Write the report; returns its path. Older reports are kept (you can delete them from the folder)."""
    os.makedirs(folder, exist_ok=True)
    now = datetime.datetime.now()
    path = os.path.join(folder, f"pluto-report-{now:%Y-%m-%d-%H%M%S}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(build(status, settings, note, log_path, now, version))
    return path
