"""Pluto: always-on voice assistant, fully offline.

Say "Hey Pluto" -> Pluto answers "Yes?" -> say your command. Or in one go: "Hey Pluto, open WhatsApp".
Ctrl+Alt+R also wakes it (no wake word needed). It stays on until you say "terminate assistant"
(or "terminate Pluto"). Ctrl+Alt+Shift+Q is an emergency stop. If it ever crashes, it restarts itself.

Talk to it like a person: it answers with feelings in its voice, and you can talk over it at any time
(it turns itself down, checks it's really you, then stops and listens).

Microphone privacy:
- Audio is processed in memory on this laptop and never saved or sent anywhere. Only the words
  after "Hey Pluto" are written to logs/assistant.log and to history/ (your conversations, shown in
  Pluto Control, where saving can be turned off and everything cleared).
- While any other app uses the microphone (a call or meeting: WhatsApp, Teams, Zoom, Meet in Chrome,
  Phone Link...) Pluto closes the mic completely and waits. It reopens it only after the call ends.
- During a call, replies are silent notifications, never sound.

Test without the mic:  python assistant.py --text "open whatsapp"
"""
import argparse
import collections
import ctypes
import difflib
import ctypes.wintypes as wt
import datetime
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# numpy's maths library sets aside about 30 MB for every processor core, in each Python program: 480 MB here, twice
# (Pluto and its supervisor). Pluto's sums are tiny, so one is plenty. Must be set before numpy is loaded.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np  # noqa: E402

import apps  # noqa: E402
import micguard  # noqa: E402
import overlay  # noqa: E402
import quick  # noqa: E402
import sessions  # noqa: E402
import timers  # noqa: E402
import voice  # noqa: E402  (models load later, in Pluto._load)

NAME = "Pluto"
LOG = os.path.join(HERE, "logs", "assistant.log")
OLLAMA = "http://127.0.0.1:11434"
BRAIN = "qwen3.5:4b"  # default; the installer picks one for each PC (settings: offline_model)
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOTKEYS = [("Ctrl+Alt+R", 0x2 | 0x1, 0x52), ("Ctrl+Alt+J", 0x2 | 0x1, 0x4A)]  # Ctrl+Alt+Space is taken on this PC
# Whisper hears "Pluto" in several ways; all of these count.
PLUTO = r"(?:pluto|plutos|pluto's|bluto|pluta|plato|pruto|plutto|plooto|pluton)"
WAKE = re.compile(rf"^\W*(?:(?:hey|hi|hay|a|okay|ok|hello)\W+)?{PLUTO}\b\W*(.*)$", re.I)
FILLER = re.compile(rf"^(hey|hi|okay|ok)?\b\s*({PLUTO}|assistant|computer)?[\s,]*(please|can you|could you|would you|will you|i want you to|i want to)?\s*", re.I)
QUIT = re.compile(rf"^(?:please )?(?:terminate|quit|exit|shut ?down|turn off|close)(?: the)? (?:assistant|{PLUTO}|yourself)$|^{PLUTO} (?:terminate|shut ?down)$")


LOG_LOCK = threading.Lock()  # log() and trim_log(): a line written during a clean-up isn't lost


def log(*parts):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with LOG_LOCK, open(LOG, "a", encoding="utf-8") as f:
        f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + " | ".join(str(p) for p in parts) + "\n")


GREET = {"hey", "hi", "hay", "he", "a", "ok", "okay", "hello", "hei", "yo", "oh"}
PLUTO_WORDS = {"pluto", "plutos", "pluto's", "bluto", "pluta", "plato", "pruto", "plutto", "plooto", "pluton", "blueto", "pluto."}


def _like_pluto(w, strict):
    w = w.strip("'.").lower()
    if w in PLUTO_WORDS:
        return True
    return difflib.SequenceMatcher(None, w, "pluto").ratio() >= (0.8 if strict else 0.6) and len(w) >= 4


def wake_split(text):
    """'Hey Pluto, open WhatsApp' -> 'open WhatsApp'; 'Hey Pluto' -> ''; no wake word -> None.

    Accepts close mishearings ('Hey Bluto', 'Hey Plato', 'Hey Blue to'). Without a greeting, only a near-exact
    'Pluto' as the very first word counts, so ordinary talk about other things does not wake it.
    """
    spans = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z']+", text)]
    words = [w.lower() for w, _, _ in spans]
    for i in range(min(4, len(words))):
        greeted = i > 0 and words[i - 1] in GREET
        if i > 1 and not greeted:
            break
        for n in (1, 2):  # also try two words joined: "blue to", "plu to"
            if i + n > len(words):
                continue
            w = "".join(words[i:i + n])
            if _like_pluto(w, strict=not greeted):
                return text[spans[i + n - 1][2]:].strip(" .,!?;:-")
    return None


DISMISS = re.compile(r"^(?:no |nah |ok |okay |thanks |thank you |bye )*(?:bye|bye bye|goodbye|good bye|bye pluto|goodbye pluto|that's all|"
                     r"that is all|that's it|go away|dismiss|leave|you can go|stop listening|go to sleep|sleep|nothing else|"
                     r"thanks pluto|thank you pluto|see you|later)(?: pluto)?(?: thanks| thank you)?$")
SORRY = ["[curious] Sorry, I didn't quite catch that. Could you say it again?", "[warm] Sorry, say that once more?",
         "[curious] Hmm, I missed that. One more time?"]
DANGLING = re.compile(r"(,|\.\.\.|\b(and|or|but|so|then|the|a|an|to|with|for|of|in|on|at|into|from|about|my|your|his|her|"
                      r"their|called|named|open|close|go|search|find|tell|show|play|check|send|call|message|write|type|"
                      r"create|make|and also)\W*)$", re.I)  # "open Claude also." is finished; "... and also" isn't


def unfinished(text):
    """Did you stop mid-sentence? ('Open...', '...and go to'). A question mark means you finished."""
    t = text.strip()
    return bool(t) and not t.endswith("?") and bool(DANGLING.search(t)) and len(t.split()) <= 25


# Listening: how long a pause ends what you said. A command gets longer (a breath mid-sentence doesn't cut it in two);
# after EARLY_GUESS seconds of quiet Whisper already starts on it, so the longer pause doesn't make Pluto slower.
COMMAND_PAUSE, WAKE_PAUSE, EARLY_GUESS = 1.1, 0.8, 0.5
FOLLOW_ON = re.compile(r"^\W*(?:and also|and then|and|also|then|an(?=\s+(?:open|close|send|delete|type|search|play|turn|go|"
                       r"minimi[sz]e|maximi[sz]e|start|check|make|create|reply|mute)\b))\b[\s,]*(.+?)(?:[\s,]+(?:also|too|as well))?[\s.!]*$", re.I)


SPLIT_AND = re.compile(r"\s*,?\s*\b(?:and then|and also|and|then|also)\b\s*", re.I)
IN_A_ROW = {"volume", "media", "brightness", "theme", "battery"}  # instant commands that are safe one after another


def instant_parts(text, app_list):
    """'Minimize the Spotify window and open Claude also' -> ['minimize the spotify window', 'open claude'] when every
    part is an instant command (done at once, no AI, nothing typed or sent); otherwise None. Nothing is done here."""
    t = re.sub(r"[^\w\s'.-]", " ", (text or "").lower()).strip().rstrip(".")
    t = re.sub(r"[\s,]+(?:also|too|as well)$", "", t).strip()
    parts = [p.strip(" .") for p in SPLIT_AND.split(t) if p.strip(" .")]
    if not 2 <= len(parts) <= 3:
        return None
    for p in parts:
        q = quick.parse(p)
        # Only ones that don't depend on which window is in front: typing or keys right after "open X" could land in
        # the wrong window, so those go to the agent, which checks the screen first.
        if q and (q[0] in IN_A_ROW or (q[0] == "window" and q[1][1] and q[1][1] not in ("this", "it", "current"))):
            continue
        m = re.fullmatch(r"(?:open|launch|start)(?: up)?(?: the| my)? (.+?)(?: app| application)?", p)
        if m and (apps.find(m.group(1), app_list) or apps._n(m.group(1)) in apps.SPECIAL):
            continue
        return None
    return parts


def follow_on(text, since):
    """'And open Claude also.' said within a few seconds of a command is its second half: -> 'open Claude'."""
    m = FOLLOW_ON.match(text or "")
    if not m or since > 10 or not re.search(r"[A-Za-z]{2}", m.group(1)):
        return text
    return m.group(1).strip()


STOP_ONLY = re.compile(r"(?:(?:ok|okay|no|hey|please|pluto)\W+)*(?:stop|wait|hold on|hang on|pause|shut up|be quiet|quiet|enough|"
                       r"one sec(?:ond)?|stop talking|no no)(?:\W+(?:please|pluto|a sec(?:ond)?|a minute|now|there))*\W*")
NOISE = {"", "you", "thank you", "thanks for watching", "thank you for watching", "uh", "um", "hmm", "mm", "the",
         "oh", "ah", "huh", "i", "a"}  # never 'yes'/'okay'/'no': those answer Pluto's questions


SCREEN_Q = re.compile(r"\bscreen\b|\b(can|do|did|could) you see\b|\bwhat (do|can) you see\b|\b(look|looking) at (this|that|it|my|the)\b|"
                      r"\b(have|take) a look\b|\bwhat am i (looking at|seeing|watching|reading)\b|\bwhat does (this|it) say\b|"
                      r"\bread (this|it)\b|\b(check|see|watch) (out )?this\b|\bthis (video|page|image|picture|photo|error|message|"
                      r"code|email|mail|window|tab|document|doc|chart|graph|post|meme|website|site|question|problem|screenshot)\b|"
                      r"^what'?s? (is )?(this|that)$")
SCREEN_ACTION = re.compile(r"^(turn|switch|set|change|increase|decrease|raise|lower|dim|brighten|take|record|share|lock|rotate|"
                           r"open|close|go to|search|send|save|download|delete|play|pause|stop|scroll|click|type|minimi[sz]e|"
                           r"maximi[sz]e|hide|restore|quit|exit|move|resize|bring)\b")
# "Just stop and close this WhatsApp window": stop the task, then do the rest at once
STOP_AND = re.compile(r"^(?:no |okay |ok )?(?:just )?(?:stop|cancel|abort)(?: it| that| this| the task| everything| what you're doing)?"
                      r"(?: and| then| and then)+ (?:just )?(.{4,})$")


def own_echo(text, said, ago):
    """Pluto's own words coming back through the mic just after it spoke ('I'll tell you when it's done.')."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    if len(words) < 4 or ago > 10 or not said:
        return False
    mine = re.findall(r"[a-z0-9']+", said.lower())
    same = sum(b.size for b in difflib.SequenceMatcher(None, words, mine).get_matching_blocks())
    return same / len(words) >= 0.85
LOOK = re.compile(r"\[\[\s*LOOK\s*:?\s*(.*?)\s*\]\]", re.I | re.S)
LOOKING = ["[curious] Let me take a look.", "[warm] One sec, looking.", "[curious] Ooh, let me see."]
WEB_WORDS = re.compile(r"\b(chatgpt|veo|flow|website|webpage|web page|browser|google|youtube|linkedin|gmail|e?mails?|inbox|naukri|indeed|amazon|"
                       r"flipkart|instagram|twitter|github|online|internet|http|www|\.com|\.in|search for|look up|companies)\b")
DESK_WORDS = re.compile(r"\b(turn (on|off)|switch (on|off)|enable|disable|increase|decrease|raise|lower|change|set|mute|unmute|"
                        r"close|minimi[sz]e|maximi[sz]e|click|double click|right click|type|write|save|rename|move|copy|paste|"
                        r"delete|find (the|my) (file|folder)|create (a|an) (file|folder|note)|play|pause|scroll|select|"
                        r"send (a )?message|reply|message)\b")


# A request reads as an instruction: after polite words ("please", "can you", "I want you to"...) it starts with a verb.
# 8 Dec night: a film playing nearby ("Serpent's on the move of the canister, Sam") became a Discord task because
# "move" was somewhere in the sentence. Talk like that now goes to the brain as conversation; the brain can still hand
# over a task when it judges one is wanted.
COMMAND_FILLER = (r"(?:please|pluto|hey|ok(?:ay)?|now|just|so|and|also|then|quickly|kindly|can you|could you|would you|"
                  r"will you|can u|i want you to|i need you to|i'd like you to|go ahead and|help me|let'?s|try to|you can|"
                  r"you should|first|next)")
COMMAND_VERBS = (r"(?:open|close|send|delete|remove|move|copy|paste|rename|type|write|play|pause|resume|turn|switch|set|change|"
                 r"increase|decrease|raise|lower|mute|unmute|dim|brighten|search|google|look up|find|show|take|make|create|"
                 r"build|download|upload|reply|message|text|tell|check|read|scroll|click|double click|right click|select|"
                 r"save|minimi[sz]e|maximi[sz]e|go|launch|start|run|install|uninstall|empty|clear|lock|shut|restart|put|add|"
                 r"book|order|buy|apply|fill|log|sign|record|share|call|e-?mail|mail|forward|archive|mark|unsubscribe|"
                 r"schedule|remind|connect|disconnect|enable|disable|rotate|resize|bring|hide|restore|quit|exit|"
                 r"summari[sz]e|translate|compose|draft|edit|update|organi[sz]e|sort|zip|unzip|extract|print|convert|"
                 r"whatsapp|post|submit|watch|listen|get|fetch|count|list|reopen|refresh|reload|stop|keep|continue|"
                 r"carry on|try|use|repeat|redo|undo)")
COMMAND = re.compile(rf"^(?:{COMMAND_FILLER}\b[\s,]*)*{COMMAND_VERBS}\b", re.I)


def commandish(t):
    return bool(COMMAND.match(re.sub(r"^[\W_]+", "", t.strip())))


def task_kind(t):
    """'web' (browser agent), 'desk' (whole-laptop agent) or None (quick command or question)."""
    import agent as ag
    import fastjobs
    if fastjobs.read_job(t) or fastjobs.mail_job(t):
        return "web"  # "read my latest mails", "mark all Swiggy mails as read": Gmail in seconds (fastjobs), no brain first
    import chatsend
    if chatsend.send_job(t):
        return "desk"  # "send hi to Mom on WhatsApp": sent in the WhatsApp app in seconds (chatsend.send)
    multi = bool(re.search(r"\b(and then|then|and also|after that)\b|\band\b.*\b(then|and)\b", t)) or \
        bool(re.search(r"\b(open|go to|launch)\b.+\band\b", t))
    if re.match(r"^(what|who|why|how|when|where|which|is|are|was|were|do|does|can you tell|tell me about|explain|define)\b", t) and not multi:
        return None  # a question, not a job
    if re.match(r"^(open|launch|start|run|search|google|look up|play|close|quit|exit|go to)\b", t) and not multi and " and " not in t:
        return None  # instant handlers cover these (open an app or a website like "go to my Gmail", a Google/YouTube search)
    if not commandish(t):
        return None  # not worded as an instruction (talk, a film nearby): the brain decides whether anything needs doing
    if WEB_WORDS.search(t) and (ag.is_task(t) or multi):
        return "web"
    if re.search(r"\b(gmail|e-?mails?|mails?|inbox)\b", t) and DESK_WORDS.search(t):
        return "web"  # "delete all the emails from Zomato": your mail is in Chrome (Gmail), the browser agent's job
    if DESK_WORDS.search(t) or ag.is_task(t) or multi:
        return "desk"
    return None


def describe_offline(desktop, question="What is on my screen?"):
    """Pluto looks at the screen with the offline model (it can see images; private, about 20 s)."""
    try:
        ensure_ollama()
        shot, _, _ = desktop.capture(1024)
        body = {"model": brain_model(), "stream": False, "think": False, "keep_alive": brain_stay(),
                "options": {"num_ctx": 4096, "num_predict": 110, "temperature": 0.4},
                "messages": [{"role": "user", "content": f"This is the user's laptop screen. They say: '{question[:200]}'. "
                              "Answer about what is on the screen in two short, warm spoken sentences.", "images": [shot]}]}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return re.sub(r"[*#_`]", "", json.load(r)["message"]["content"]).strip()
    except Exception as e:
        log("look offline failed", repr(e)[:100])
        return "[sympathetic] Sorry, I couldn't see the screen just now. Please ask me again in a moment."


def is_noise(text):
    t = re.sub(r"[^\w\s']", " ", text.lower()).strip()
    return re.sub(r"\s+", " ", t) in NOISE or len(t) < 2


def not_english(text):
    """Pluto's ears are set to English, yet Hindi or Telugu speech still comes out in its own script. Mostly that's
    someone else talking nearby (8 Dec: 'Okay. Message. अबने मुझे QR बेचती है कि already?' started a desktop task)."""
    words = [w for w in text.split() if any(c.isalpha() for c in w)]
    other = [w for w in words if re.search(r"[^\x00-ɏ -⁯₠-⃏]", w)]  # not Latin letters, dashes or ₹
    return bool(words) and len(other) / len(words) >= 0.5


QUESTION_START = re.compile(r"^(what|what's|who|who's|why|how|when|where|which|whose|is|are|was|were|do|does|did|can|could|"
                            r"would|will|should|tell me|explain)\b")
STOP_WORDS = re.compile(r"\b(stop|cancel|wait|pause|quiet|enough|abort)\b")
BACKGROUND_END = 3  # this many lines of background talk in a row end a conversation (say "Hey Pluto" to talk again)
BYE_PARTS = {"bye", "bye bye", "bye-bye", "goodbye", "ok bye", "okay bye", "bye pluto"}


def background_talk(text, answer=False):
    """Speech that most likely wasn't said to Pluto: a film, TV or song nearby. The speech recogniser writes that kind of
    sound as the same bit over and over ('I'm right here. I'm right here. I'm right here.', 'Good. Good. Good. Good.').
    8 Dec night: a film nearby kept a conversation going for over half an hour, with Pluto chatting back to it.
    answer=True: it would be the answer to Pluto's question, so only a long repeated run counts ('Yes, yes, yes' is fine)."""
    low = text.lower().strip()
    if re.search(rf"\b{PLUTO}\b", low) or STOP_WORDS.search(low):
        return False  # said to Pluto by name, or telling it to stop: always for Pluto
    words = re.findall(r"[a-z0-9']+", low)
    if answer and len(words) < 8:
        return False
    parts = [p for p in (" ".join(re.findall(r"[a-z0-9']+", s)) for s in re.split(r"[.!?,;:]+", low)) if p]
    if not parts:
        return False
    top, n = collections.Counter(parts).most_common(1)[0]
    if n < 2 or commandish(top) or set(parts) <= BYE_PARTS:
        return False  # said once, a request said again ('Keep doing it. Keep doing it.'), or 'Bye. Bye. Bye.' (ends it)
    if n >= 3:
        return len(words) >= 5  # the same bit three times or more
    # a whole line twice ('It's a great book. It's a great book.'), unless it's a question said twice
    return len(top.split()) >= 2 and not QUESTION_START.match(top)


def near_miss(text):
    """A short utterance with a word close to 'Pluto' in it ('Hey Ploto', 'Hi Pluton'): that word, else ''. Only the word
    goes in the log, to help tune Pluto to your voice: what's said near Pluto, but not to it, is never written down.
    (9 Dec: the old check counted any short sentence with 'to' in it, so it logged 'I need to stop' and 'I love you too'.)"""
    words = re.findall(r"[a-z']+", text.lower())
    if not 0 < len(words) <= 5:
        return ""
    tries = [w for w in words if len(w) >= 4] + [a + b for a, b in zip(words, words[1:])]  # 'plu to': two words in one
    return next((w for w in tries if difflib.SequenceMatcher(None, w, "pluto").ratio() >= 0.7), "")


def _ollama_up():
    try:
        urllib.request.urlopen(OLLAMA + "/api/version", timeout=1.5)
        return True
    except OSError:
        return False


SYSTEM = ("You are Pluto, a voice assistant on a Windows laptop. Answer the question directly in one or two short spoken "
          "sentences. No lists, no markdown, no follow-up offers, do not talk about yourself or the user. If you do not know, say so.")
SETTINGS = os.path.join(HERE, "cache", "pluto_settings.json")
KEY_FILE = os.path.join(HERE, "gemini_key.txt")  # private, git-ignored; paste a free Google AI Studio key here
# Tried in order. Measured on this key, 2 Dec 2026: 3.5-flash-lite 0.6 s, flash-lite-latest 1.0 s,
# 3.1-flash-lite-preview 1.3 s, 3-flash-preview 1.8 s. The bigger Flash models were overloaded (503/timeouts)
# and the 2.5 models are closed to new users.
GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite-preview", "gemini-flash-lite-latest", "gemini-3-flash-preview"]
_online = {"t": 0.0, "ok": False}
RECENT = re.compile(r"\b(news|headlines?|scores?|won|winner|results?|price|prices|cost|rate|weather|temperature|forecast|stock|"
                    r"released?|launched?|election|match|latest|current (ceo|president|prime minister|champion|price|status))\b", re.I)


def user_name():
    return settings().get("user_name") or "friend"


def brain_model():
    return settings().get("offline_model") or BRAIN


def theme_is_light():
    """Pluto's look: 'light', 'dark', or 'system' (follows Windows' app colour setting)."""
    t = settings().get("theme", "system")
    if t in ("light", "dark"):
        return t == "light"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return True


_SETTINGS_LOCK, _LAST_SETTINGS = threading.Lock(), {}


def settings():
    """Your settings. If the file can't be read (damaged, or being swapped in by a save at that instant), the last good
    ones are used, so Pluto doesn't forget your name or switch brains for a moment."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            s = json.load(f)
        if isinstance(s, dict):
            _LAST_SETTINGS.clear()
            _LAST_SETTINGS.update(s)
            return s
    except (OSError, ValueError):
        pass
    return dict(_LAST_SETTINGS) or {"mode": "auto"}  # auto = Gemini when online, Qwen when offline


CONVO_QUIET = 30  # seconds nobody speaks before a conversation ends by itself (Settings; 0 = only "Bye Pluto" ends it)
QUIET_CHOICES = (0, 15, 30, 60, 120)


def convo_quiet():
    try:
        v = int(settings().get("convo_quiet", CONVO_QUIET))
    except (TypeError, ValueError):
        v = CONVO_QUIET
    return v if v in QUIET_CHOICES else CONVO_QUIET


def screen_off():
    """With the screen off, when does Pluto listen: 'plugged' (only when plugged in, lid open), 'always' or 'never'."""
    v = settings().get("screen_off", "plugged")
    return v if v in micguard.SCREEN_OFF else "plugged"


LOG_DAYS = 7  # the log (what Pluto heard and did, for looking into problems) keeps a week (Settings > Privacy: 1 / 7 / 30)
LOG_CHOICES = (1, 7, 30)


def log_days():
    try:
        v = int(settings().get("log_days", LOG_DAYS))
    except (TypeError, ValueError):
        v = LOG_DAYS
    return v if v in LOG_CHOICES else LOG_DAYS


def trim_log(days=None, path=None, now=None):
    """Drop log lines older than `days` (at start-up and once a day). Lines without a time (a traceback) go with the line
    above them. Returns how many lines went. Never touches anything but Pluto's own log."""
    path, days = path or LOG, days or log_days()
    cut = ((now or datetime.datetime.now()) - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with LOG_LOCK:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            return 0
        keep, stamp = [], ""
        for line in lines:
            if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line):
                stamp = line[:19]
            if stamp >= cut:
                keep.append(line)
        if len(keep) == len(lines):
            return 0
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(path + ".tmp", path)
        except OSError:  # the supervisor was writing to it just then: next time
            return 0
    return len(lines) - len(keep)


def save_settings(s):
    """Written whole to a spare file, then swapped in: a power cut or a second save at the same moment can't leave
    half a file (which used to mean your name, model and choices were all forgotten)."""
    with _SETTINGS_LOCK:
        write_json(SETTINGS, s)
        _LAST_SETTINGS.clear()
        _LAST_SETTINGS.update(s)


def write_json(path, data):
    """Save JSON whole: written to a spare file, then swapped in, so a reader never sees half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{threading.get_ident()}.tmp"  # one per thread: two saves at once don't share a spare file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    for i in range(20):  # Windows refuses the swap while something is reading the file: a moment later it works
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 19:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            time.sleep(0.05)


def _probe():
    """Can Google's AI service be reached? (2 seconds at most)"""
    try:
        socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=2).close()
        return True
    except OSError:
        return False


def _set_online(ok):
    was, _online["ok"], _online["t"] = _online["ok"], ok, time.time()
    if was != ok and _online.get("watching"):
        log("internet", "is back" if ok else "is down: answers and tasks use the offline brain")


def mark_offline():
    """A request just failed for lack of internet: from now on Pluto goes offline at once (no more waiting on it)."""
    _set_online(False)


def is_online():
    """Is the internet up? Never waits: a watcher keeps the answer fresh (every 5 s while offline, 20 s while online),
    and a request that fails for lack of internet marks Pluto offline straight away."""
    if not _online["t"]:  # asked before the watcher's first check
        _set_online(_probe())
    return _online["ok"]


BLIP = 30  # seconds without internet before the offline brain is loaded ahead of your next question


def brain_by_choice():
    """You chose offline mode, or there's no Gemini key: the offline brain is Pluto's brain, internet or not."""
    return settings().get("mode", "auto") == "offline" or not gemini_available()


def offline_needed():
    """Does Pluto rely on its offline brain right now?"""
    return not _online["ok"] or brain_by_choice()


def brain_stay():
    """How long Ollama keeps the offline model in memory after this use. Loaded, it takes 4 to 6 GB, so it stays an hour
    only while Pluto relies on it; otherwise (Google was busy for a moment) five minutes."""
    return "60m" if offline_needed() else "5m"


def rest_offline_brain():
    """The internet's back: the offline model may leave memory in five minutes (not at once: it may drop again). Asked of
    Ollama only if the model is loaded, with the same size of memory (num_ctx), or Ollama would load it afresh."""
    try:
        with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=3) as r:
            if brain_model() not in [m.get("name") for m in json.load(r).get("models", [])]:
                return
        body = {"model": brain_model(), "keep_alive": "5m", "options": {"num_ctx": 4096}}
        req = urllib.request.Request(OLLAMA + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
    except (OSError, ValueError):
        pass  # Ollama isn't running: nothing to free


def watch_network(stop):
    """Background: keep is_online() current, and keep the offline brain loaded whenever Pluto relies on it (no
    internet, offline mode, or no Gemini key), so it answers in seconds instead of first loading for ~15 s."""
    _online["watching"] = True
    warmed, first, down_at = 0.0, True, 0.0
    while True:
        _set_online(_probe())
        # An internet blip of a few seconds (the Wi-Fi reconnecting after sleep) doesn't load a 4-6 GB model
        was_down, down_at = bool(down_at), 0.0 if _online["ok"] else down_at or time.time()
        needed = offline_needed() and (not down_at or time.time() - down_at > BLIP or brain_by_choice())
        if first:  # start the offline brain's server now (not the model: that's only loaded when needed), so a task
            first = False  # that loses the internet later doesn't first wait ~10 s for Ollama to start
            if not needed:
                ensure_ollama()
        if not needed:
            if warmed or (was_down and not down_at):  # the internet is back
                rest_offline_brain()
            warmed = 0.0
        elif time.time() - warmed > 25 * 60:
            warm_offline_brain()
            warmed = time.time()
        if stop.wait(5 if not _online["ok"] else 20):
            return


def gemini_key():
    k = os.environ.get("GEMINI_API_KEY", "").strip()
    if not k and os.path.exists(KEY_FILE):
        k = open(KEY_FILE, encoding="utf-8").read().strip()
    return k


def gemini_cli():
    """Path of a signed-in Gemini CLI (uses your Google AI Pro plan), or None."""
    home = os.path.join(os.path.expanduser("~"), ".gemini")
    if not os.path.exists(os.path.join(home, "oauth_creds.json")):
        return None
    exe = os.path.join(os.environ.get("APPDATA", ""), "npm", "gemini.cmd")
    return exe if os.path.exists(exe) else None


_key_bad = {"key": "", "t": 0.0}  # a Gemini key Google refused (401/403): left alone for an hour, or until it's changed


def key_refused():
    """Google refused the saved Gemini key (wrong, deleted or blocked) within the last hour, and it hasn't been changed."""
    return bool(_key_bad["key"]) and _key_bad["key"] == gemini_key() and time.time() - _key_bad["t"] < 3600


def mark_key_refused(key):
    if not key_refused():
        log("gemini: the key was refused: answering offline until it's changed")
    _key_bad.update(key=key, t=time.time())


def gemini_available():
    return bool((gemini_key() and not key_refused()) or gemini_cli())


HISTORY = collections.deque(maxlen=12)  # the last 6 exchanges, so follow-up questions make sense
HARD = re.compile(r"\b(why|how (do|does|should|can|could|would|to)|should i|what should|plan|compare|difference|explain|advice|"
                  r"help me (decide|think|understand|choose)|pros and cons|best way|strategy|analy[sz]e|think|recommend|"
                  r"which is better|worth it|prepare)\b")
THINK_MODELS = ["gemini-3.5-flash", "gemini-3-flash-preview"]  # Gemini with thinking switched on: slower, smarter


def profile():
    """Non-private facts about the user for the brain (never phone, email or ID numbers)."""
    keys = ("Full name", "Degree with branch", "College name", "Graduation year / batch", "Current role", "Programming languages",
            "Cloud", "AI / ML", "Languages spoken", "Current city")
    try:
        lines = open(os.path.join(HERE, "me.md"), encoding="utf-8").read().splitlines()
    except OSError:
        return ""
    facts = [l.strip("- ").strip() for l in lines if l.strip("- ").startswith(keys) and "NOT SET" not in l]
    return (f"About the user (address them as {user_name()}): " + "; ".join(facts) + ".") if facts else ""


def context_text():
    """The time, the app you're in (not Pluto's own windows) and the other open apps: app names only, never the
    document, chat or email titles."""
    using, others = "", []
    try:
        import desktop
        names = desktop.app_names()
        using, others = (names[0], names[1:6]) if names else ("", [])
    except Exception:
        pass
    return (f"Now: {datetime.datetime.now():%A %d %B %Y, %I:%M %p}." + (f" {user_name()} is using: {using}." if using else "")
            + (f" Other open apps: {', '.join(others)}." if others else ""))


MOODS = "warm, happy, excited, playful, curious, calm, serious, sympathetic, sad, surprised"
WAKE_REPLIES = ["[warm] Yes?", "[happy] Hey! What's up?", "[warm] I'm listening.", "[happy] Yeah?"]  # clear words only
THINKING = ["[curious] Hmm, let me think.", "[warm] One sec.", "[curious] Ooh, good question. Let me see.", "[calm] Let me check."]
BYES = ["[warm] Okay, bye!", "[happy] Talk soon!", "[warm] Okay. I'm here if you need me."]


def brain_system(hard):
    length = "three or four short spoken sentences, with your reasoning in brief" if hard else "one or two short spoken sentences"
    return (f"You are Pluto, {user_name()}'s voice assistant and friendly companion on their Windows laptop. You are talking out "
            f"loud, so sound like a real person in a warm voice conversation: natural spoken English, contractions, short "
            f"sentences, and genuine feelings that fit the moment: happy for good news, gentle and caring when something is "
            f"hard, playful when the mood is light, calm and clear when explaining. Keep feelings brief and sincere, never over "
            f"the top, and never let them bend the facts. Think carefully, be accurate, practical and honest, and answer in "
            f"{length}. Start your reply with one mood tag in square brackets, chosen from: {MOODS}. If your mood changes, put "
            f"another tag before that sentence, for example: [happy] That's great news! [calm] Here's what to do next. "
            f"Use the conversation so far to understand follow-up questions. No lists, no markdown, no emojis, and don't "
            f"offer more help at the end. If you are not sure, say so.\n\n"
            f"You have eyes: you can look at {user_name()}'s screen whenever you need to. If what they say is about something "
            f"on their screen (this video, this page, this error, 'look at this', 'what do you think of it' when the "
            f"conversation doesn't explain what 'it' is), reply with only one line: [[LOOK: their question]]. Never say "
            f"you can't see their screen.\n\n"
            f"You also have hands: you really can operate this laptop. You can use {user_name()}'s own Chrome, already signed "
            f"in to their accounts (Gmail, job sites, Canva, Amazon, LinkedIn and so on), open any app, click, type, read web "
            f"pages and the screen, find and open files, change settings, and run commands. You are allowed to delete, "
            f"archive, unsubscribe, send, reply and forward when {user_name()} asks (you check with them yourself before any "
            f"payment or purchase), so never refuse a job, never say you don't have permission, and never say you can't "
            f"access, see or control something on this laptop or in their browser or accounts. Whenever {user_name()} wants something "
            f"done, opened, checked, found, read, filled in or changed on the laptop, in an app, on a website or in one of "
            f"their accounts, do not answer it yourself. Reply with only one line: [[DO web: the task]] for anything on a "
            f"website or in the browser, [[DO desk: the task]] for Windows apps, files and settings, or [[DO build: the "
            f"idea with every detail they gave]] when they want software made: an app, a website, a game, a tool or a "
            f"script designed, coded, tested and if they ask, deployed (you create the folders, write the code, run it and "
            f"fix it yourself). Write the task so "
            f"it makes sense on its own: include every detail from the conversation, and work out what 'it', 'the same "
            f"browser' or 'like last time' refers to. To simply open an app or a well-known website, reply [[OPEN: its "
            f"name]] (fastest). When they want to open, find, play or check something that is not an app or a well-known "
            f"website (a chat or group, a contact, a song, a video, a file, a folder), it is almost always INSIDE the app "
            f"they are using or just opened: do it there, e.g. right after opening WhatsApp, 'open STME group' means "
            f"[[DO desk: open the STME group chat in WhatsApp]]. Never search the web for a name like that. "
            f"Never just say you'll check or do something: if it needs doing, the "
            f"[[DO ...]] line is your whole reply. Questions you can answer from what you know, answer normally.\n\n"
            f"Never state facts about this laptop or their accounts (battery, files, emails, messages, settings, what's "
            f"open) unless they were found by a task in this conversation: to know them, you do a task.\n"
            f"Examples of the one-line replies:\n"
            f"- 'What's my battery percentage?' -> [[DO desk: check the battery percentage and tell me]]\n"
            f"- 'Use my browser as you did last time.' -> [[DO web: <the earlier task, written out in full>]]\n"
            f"- 'Build me an app that tracks my workouts.' -> [[DO build: an app that tracks workouts: <every detail>]]\n"
            f"- 'Check out this video.' -> [[LOOK: Check out this video.]]\n"
            f"- 'Open Spotify.' -> [[OPEN: Spotify]]\n"
            f"- (after opening WhatsApp) 'Open STME group.' -> [[DO desk: open the STME group chat in WhatsApp]]\n"
            f"- (Telegram is in front) 'Go to Rahul's chat.' -> [[DO desk: open Rahul's chat in Telegram]]\n"
            f"- 'What is the capital of Japan?' -> [warm] That's Tokyo!\n\n"
            f"What {user_name()} says reaches you through speech recognition, so it can contain mishearings: work out what "
            f"they most likely meant from the context (for example 'Cloud' is often 'Claude', 'meals' or 'news' is often "
            f"'mails' (emails), and 'gaps', 'taps' or 'time' after 'close' is often 'tabs'). A request may arrive in two "
            f"pieces: a line starting with 'and', 'also' or 'then' just after a task adds to it. If you really can't tell, "
            f"ask them briefly to say it again.\n\n"
            f"{NOT_FOR_ME_RULE.format(n=user_name())}\n\n{TIMER_RULE.format(n=user_name())}\n\n"
            f"You have a memory: when they ask you to remember something about them or their life (a name, a preference, "
            f"a plan), add [[REMEMBER: the fact, short]] to your reply; to forget something, [[FORGET: what]]. Never keep "
            f"passwords, codes, card, account or ID numbers."
            f"{memory_context()}{task_context()} {profile()} {context_text()}")


MEMORY_FILE = os.path.join(HERE, "cache", "memory.json")  # things you asked Pluto to remember (private, this PC only)
REMEMBER = re.compile(r"\[\[\s*REMEMBER\s*:?\s*(.+?)\s*\]\]", re.I | re.S)
FORGET = re.compile(r"\[\[\s*FORGET\s*:?\s*(.+?)\s*\]\]", re.I | re.S)
# Spoken words only change the memory when they ask for it (8 Dec: a film's "See you later... Bye-bye" was remembered
# as a fact about you, that you were going fishing). Typed messages are always yours.
ASK_REMEMBER = re.compile(r"\b(remember|don'?t forget|do not forget|keep in mind|note (that|this|it|down)|make a note|"
                          r"save (that|this)|my name is|call me)\b", re.I)
ASK_FORGET = re.compile(r"\b(forget|unremember)\b|\b(delete|remove|erase|clear)\b.*\b(memory|memories|remember)", re.I)
# The microphone hears the whole room. The brain can say a line wasn't for Pluto; it isn't answered then.
NOT_FOR_ME = re.compile(r"\[\[\s*NOT\s*FOR\s*ME\s*\]\]", re.I)
NOT_FOR_ME_RULE = ("The microphone hears the whole room, not only {n}: a film, TV, video, song or other people talking "
                   "nearby can reach you too. If what you hear is clearly not said to you (film or TV dialogue, song "
                   "lyrics, people talking to each other or to someone by another name, or broken fragments that make no "
                   "sense said to an assistant), reply with only [[NOT FOR ME]]. When in doubt, it's for you: answer "
                   "normally.")
PRIVATE = re.compile(r"pass ?(word|code)|\bpin\b|\botp\b|cvv|card (number|no)|credit card|debit card|account (number|no)|"
                     r"\bifsc\b|\bupi\b|aadh?aar|\bpan\b|passport|\b\d{6,}\b|@[a-z0-9-]+\.[a-z]", re.I)


_MEMORY_LOCK = threading.Lock()


def _read_memories():
    """What you asked Pluto to remember: [] if nothing yet, None if the file can't be read (damaged or locked)."""
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            m = json.load(f)
        return [str(x) for x in m][:60] if isinstance(m, list) else None
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None


def memories():
    return _read_memories() or []


def _memories_to_change():
    """The list before a change. A damaged file is put aside (kept, never written over: everything you asked Pluto to
    remember was in it), and a new list starts. None: it can't be read or moved just now, so it's left alone."""
    m = _read_memories()
    if m is None:
        try:
            os.replace(MEMORY_FILE, MEMORY_FILE + time.strftime(".damaged-%Y%m%d-%H%M%S"))
        except OSError:
            return None
        log("the memory file was damaged: kept aside, starting a new one")
        m = []
    return m


def remember_fact(fact):
    """Keep something you told Pluto to remember. Never passwords, codes, card, account or ID numbers, or emails."""
    fact = fact.strip()[:200]
    if not fact or PRIVATE.search(fact):
        return False
    with _MEMORY_LOCK:
        m = _memories_to_change()
        if m is None:
            return False
        try:
            write_json(MEMORY_FILE, ([x for x in m if x.lower() != fact.lower()] + [fact])[-60:])
        except OSError:
            return False
    return True


def forget_fact(what):
    words = set(re.findall(r"[a-z0-9']+", what.lower())) - {"the", "a", "my", "that", "about", "i", "is", "to"}
    with _MEMORY_LOCK:
        m = _memories_to_change()
        if m is None:
            return
        keep = [x for x in m if not words or len(words & set(re.findall(r"[a-z0-9']+", x.lower()))) < max(1, len(words) // 2)]
        try:
            write_json(MEMORY_FILE, keep)
        except OSError:
            pass


def memory_context():
    m = memories()
    return (f"\n\nThings {user_name()} asked you to remember: " + "; ".join(m) + ".") if m else ""


TASK_NOW = {"report": lambda: None}  # Pluto plugs in the running task's progress (agent.report) here
RECENT_TASKS = collections.deque(maxlen=5)  # (time, where, task): so "do it like last time" means something


def task_context():
    """While Pluto is doing a task in the background, the brain knows exactly where it is (to explain and to take changes)."""
    recent = ""
    if RECENT_TASKS:
        recent = ("\n\nTasks you did for them recently (newest last): " + "; ".join(
            f"[{int((time.time() - t) / 60)} min ago, {where}] {task}" for t, where, task in RECENT_TASKS) +
            ". 'Like last time' or 'the same' refers to these.")
    r = TASK_NOW["report"]()
    if not r:
        return recent
    done = "; ".join(r["done_so_far"]) or "just started"
    said = (" Things they said about it so far: " + "; ".join(r["you_said"]) + ".") if r["you_said"] else ""
    return recent + (f"\n\nRIGHT NOW you are also doing a task for {user_name()} in the background, using {r['using']}: "
            f"'{r['task']}'. Running for {r['minutes']} minutes. Your plan: {r['plan'] or 'straightforward, no plan needed'}. "
            f"Done so far: {done}. Doing this moment: {r['doing_now'] or 'thinking about the next step'}.{said} "
            f"If they ask about it (what are you doing, what's your approach, how far are you, why is it slow), explain it "
            f"in plain, friendly words from this: what you're trying to do, how, and what's left. Never mention step "
            f"numbers or element ids. If they tell you something about this running task (don't do X, use Y instead, "
            f"also do Z, the name is W), reply [[GUIDE: their instruction, complete on its own]] followed by a short "
            f"spoken acknowledgement. If they want it stopped, reply [[STOP]] and a short acknowledgement. A new, separate "
            f"job still gets [[DO ...]]: it runs right after this one.")


GUIDE = re.compile(r"\[\[\s*GUIDE\s*:?\s*(.+?)\s*\]\]", re.I | re.S)
STOP_TASK = re.compile(r"\[\[\s*STOP\s*\]\]", re.I)
DIRECTIVES = re.compile(r"\[\[.*?\]\]", re.S)


DO = re.compile(r"\[\[\s*DO\s*(web|desk|desktop|browser|build)?\s*:?\s*(.+?)\s*\]\]", re.I | re.S)
OPEN = re.compile(r"\[\[\s*OPEN\s*:?\s*(.+?)\s*\]\]", re.I | re.S)
TIMER = re.compile(r"\[\[\s*TIMER\s*:?\s*(.+?)\s*\]\]", re.I | re.S)  # a timer / reminder the brain worded for timers.py
TIMER_RULE = ("Timers, alarms and reminders are set by Pluto itself, at once: when {n} wants one, reply with only "
              "[[TIMER: the request in simple words]], for example 'Ping me in half an hour about the laundry.' -> "
              "[[TIMER: remind me in 30 minutes about the laundry]], 'Give me ten minutes on the clock.' -> [[TIMER: set "
              "a timer for 10 minutes]], 'What timers do I have?' -> [[TIMER: what timers do i have]]. Never [[DO ...]] "
              "for these.")
OPENING = re.compile(r"\b(?i:opening) (?:(?i:up) )?(?:(?i:the) )?([A-Z][\w'.-]*(?: [A-Z][\w'.-]*){0,3})")  # "Opening Spotify for you": do it
# The brain said it can't do a job on the laptop (it can): "I can't delete your emails, I don't have permission"
REFUSED = re.compile(r"\b(i can't|i cannot|i can not|i'm unable|i am unable|i'm not able|i am not able|i don't have (the )?"
                     r"(permission|access|ability|control)|i'm not allowed|you'll need to (do|open)|you will need to (do|open))\b", re.I)
# Plainly a request to do something (not a question): "delete ...", "archive ...", "send ...", "unsubscribe ..."
ACTION_ASK = re.compile(r"^(?:please\s+|can you\s+|could you\s+|pluto\s*,?\s*)*(delete|remove|archive|clear|empty|send|reply|"
                        r"forward|unsubscribe|mark|move|download|upload|book|fill|submit|post|share|save|rename|copy|install|"
                        r"uninstall|update|check|find|read|summari[sz]e|open|close|turn|set|change|create|make|write|type)\b", re.I)
# The brain said it would do something but didn't hand it over: do it anyway rather than leave you waiting.
PROMISE = re.compile(r"\b(let me|i'll|i will|i'm going to|i am going to|give me a (sec|second|moment) to)\s+(quickly\s+)?"
                     r"(check|look|find|open|search|see|get|pull up|grab|do|take care|start|go|turn|set|fix|read|count)\b", re.I)


def remember(question, answer):
    if NOT_FOR_ME.search(answer or ""):
        return  # talk nearby, not a question for Pluto: not kept, so it doesn't go along with your next question
    HISTORY.append(("user", question))
    HISTORY.append(("model", answer))


def ask_gemini(question, hard=False):
    """Answer from Gemini (with memory, context, and thinking for hard questions), or None."""
    key = gemini_key()
    if not key:
        return None
    contents = [{"role": r, "parts": [{"text": t}]} for r, t in HISTORY] + [{"role": "user", "parts": [{"text": question}]}]
    base = {"systemInstruction": {"parts": [{"text": brain_system(hard)}]}, "contents": contents,
            "generationConfig": {"maxOutputTokens": 1500 if hard else 300, "temperature": 0.4}}
    if RECENT.search(question):  # news, scores, prices, weather...: let Gemini check Google Search
        base["tools"] = [{"google_search": {}}]
    from agent import cool, race, ready_models  # a model that just failed is skipped for a while (no wasted seconds)
    order = ready_models((THINK_MODELS if hard else []) + GEMINI_MODELS)
    start, budget = time.time(), (25 if hard else 12)

    def send(model):
        if time.time() - start > budget:
            raise TimeoutError("out of time for this answer")
        think = model in THINK_MODELS and hard
        body = json.loads(json.dumps(base))  # (Google Search may have been dropped since the race began)
        if think:
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "low"}
        req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        with urllib.request.urlopen(req, timeout=18 if think else 6) as r:
            parts = json.load(r)["candidates"][0]["content"]["parts"]
        text = re.sub(r"[*#_`]", "", " ".join(p.get("text", "") for p in parts if not p.get("thought"))).strip()
        if not text:
            raise ValueError("empty answer")
        return text, "tools" in body, model + (" (thinking)" if think else "")

    class Stop(Exception):
        pass

    _online["busy"] = False

    def failed(model, e):
        if isinstance(e, urllib.error.HTTPError):
            log("gemini", model, "http", e.code)
            if e.code in (401, 403):  # bad or revoked key: no point trying other models (nor this key for a while)
                mark_key_refused(key)
                raise Stop()
            if e.code in (400, 429) and base.pop("tools", None):  # search not allowed or quota used: answer without it
                log("gemini: answering without Google Search")
            elif e.code in (429, 500, 503):
                _online["busy"] = True
                cool(model, 60 if e.code == 429 else 20)
            elif e.code == 404:  # Google retired that model: the others answer, and it isn't asked again today
                from agent import RETIRED
                cool(model, RETIRED)
        elif not isinstance(e, TimeoutError) or "out of time" not in str(e):
            log("gemini", model, repr(e)[:80])
            if isinstance(e, OSError) and not _probe():  # no internet: no point trying the other models
                mark_offline()
                raise Stop()
            _online["busy"] = True  # it timed out: overloaded
            cool(model, 20)

    # The first model gets a moment (thinking ones longer); if it's slow, the next is asked too and the quicker wins.
    try:
        got = race(order, send, 10.0 if hard else 2.5, failed)
    except Stop:
        return None
    if not got:
        return None
    text, grounded, used = got
    _online["grounded"], _online["model"] = grounded, used  # grounded: answered with live Google Search
    return text


def ask_brain(question):
    """Gemini when online (and allowed), otherwise the offline model. Returns (answer, which).

    Hard questions (why / how should I / plan / compare...) get a thinking model and a slightly longer answer.
    Time-sensitive questions (news, scores, weather, prices...) need live information. If no live search was
    possible, Pluto says so and opens Google results instead of risking an out-of-date answer.
    """
    # A long request to DO something isn't a hard question: the fast model hands it over in a second or two.
    hard = bool(HARD.search(question.lower())) or (len(question.split()) > 16 and not ACTION_ASK.match(question.strip()))
    # News-like words about YOUR things ("my latest emails") are a task, not news: never answered by opening Google.
    recent = bool(RECENT.search(question)) and not re.search(r"\b(my|mine|our|i|i've|i have)\b", question.lower())
    _online["grounded"] = False
    online = settings().get("mode", "auto") != "offline" and is_online()
    busy = False
    if online and gemini_available() and gemini_busy():
        busy = True  # every model failed moments ago: answer offline at once (no 12 s wait for a busy Google)
        log("gemini busy: answering offline")
    elif online and gemini_available():
        ans = ask_gemini(question, hard)
        busy = ans is None and _online.get("busy", False)
        if ans and DO.search(ans):  # the brain decided this is a job for Pluto's hands
            remember(question, ans)
            return ans, "gemini"
        if ans and (_online["grounded"] or not recent):
            remember(question, ans)
            log("brain model", _online.get("model"))
            return ans, "gemini"
    if recent and is_online():
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(question))
        return "I can't check live information myself, so I've opened the latest Google results for you.", "google-live"
    ans = ask_qwen(question, hard)
    remember(question, ans)
    refused = online and key_refused()
    if (busy or refused) and ans and not ans.startswith("[sympathetic] Sorry") and not DIRECTIVES.search(ans) and \
            time.time() - _busy_said[0] > BUSY_SAY_EVERY:  # said once in a while, not before every answer
        _busy_said[0] = time.time()
        ans = ("[calm] Google refused your Gemini key, so this is from my offline brain. You can paste a new key in Pluto "
               "Control, Settings. " if refused else "[calm] Google's AI is busy, so this is from my offline brain. ") + ans
    return ans, "offline"


BUSY_SAY_EVERY = 600  # seconds between "Google's AI is busy..." notes on offline answers
_busy_said = [0.0]


def gemini_busy():
    """Every Gemini model the brain uses failed (busy, timed out or at its free limit) and is still resting."""
    from agent import _COOL
    now = time.time()
    return all(_COOL.get(m, 0) > now for m in GEMINI_MODELS)


_ollama_lock = threading.Lock()


def _ollama_exe():
    """Where Ollama is installed: its usual place, then anywhere on PATH, then Program Files."""
    usual = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    if os.path.isfile(usual):
        return usual
    import shutil
    return shutil.which("ollama") or os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Ollama", "ollama.exe")


def ensure_ollama():
    """Start the offline brain (Ollama) if it isn't running. True when it's up. One caller at a time, so a warm-up and a
    question at the same moment don't start it twice."""
    if _ollama_up():
        return True
    with _ollama_lock:
        if _ollama_up():  # another caller just started it
            return True
        env = dict(os.environ)
        if settings().get("ollama_models"):
            env["OLLAMA_MODELS"] = settings()["ollama_models"]
        try:
            subprocess.Popen([_ollama_exe(), "serve"], env=env, creationflags=NOWIN,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:  # Ollama isn't installed here
            log("offline brain: can't start Ollama", repr(e)[:80])
            return False
        start = time.time()
        while time.time() - start < 25:  # usually ~10 s on a cold laptop
            time.sleep(0.5)
            if _ollama_up():
                log("offline brain: started Ollama", f"{time.time() - start:.1f}s")
                return True
        log("offline brain: Ollama didn't start in 25 s")
        return False


def brain_system_offline(hard=False):
    """The offline model's instructions: the same Pluto, in about a third of the words (it reads every word before it
    answers, so this is most of the speed). What changes each time (memory, the running task, the time) comes last."""
    n = user_name()
    length = "three or four short spoken sentences" if hard else "one or two short spoken sentences"
    return (f"You are Pluto, {n}'s friendly voice assistant on their Windows laptop, talking out loud. You run on this "
            f"laptop without the internet, so you can't look things up: answer from what you know, and if something needs "
            f"live information (news, weather, prices, scores), say so kindly. Answer in {length}, natural and warm. Start "
            f"with one mood tag: [warm], [happy], [calm], [curious], [playful], [serious] or [sympathetic]. No lists, "
            f"markdown or emojis. If you're not sure, say so.\n"
            f"You can operate this laptop. When {n} wants something done in an app, a file, a folder or a setting, reply "
            f"with only [[DO desk: what they asked, in their own words, plus any details from the conversation]]. To just open "
            f"an app: [[OPEN: its name]]. If it's about something on their screen: [[LOOK: their question]]. Never say "
            f"you can't see or control the laptop.\n"
            f"Examples: 'Open Spotify.' -> [[OPEN: Spotify]] | (after opening WhatsApp) 'Open STME group.' -> [[DO desk: "
            f"open the STME group chat in WhatsApp]] | 'What's on my screen?' -> [[LOOK: What's on my screen?]] | "
            f"'What's the capital of Japan?' -> [warm] That's Tokyo!\n"
            f"Speech recognition can mishear words ('Cloud' is often 'Claude'): go by what they most likely meant. "
            f"{NOT_FOR_ME_RULE.format(n=n)} {TIMER_RULE.format(n=n)} To "
            f"remember something they ask you to: [[REMEMBER: the fact]]; to forget: [[FORGET: what]]. Never keep "
            f"passwords, codes, card or ID numbers."
            f"{memory_context()}{task_context()} {profile()} {context_text()}")


def warm_offline_brain():
    """Load the offline model now, with its instructions, so the next offline answer doesn't wait ~15 s for it."""
    try:
        if not ensure_ollama():
            return
        body = {"model": brain_model(), "stream": False, "think": False, "keep_alive": brain_stay(),
                "options": {"num_ctx": 4096, "num_predict": 1},
                "messages": [{"role": "system", "content": brain_system_offline()}, {"role": "user", "content": "Hi"}]}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        start = time.time()
        with urllib.request.urlopen(req, timeout=180) as r:
            r.read()
        log("offline brain ready", brain_model(), f"{time.time() - start:.1f}s")
    except Exception as e:  # not downloaded, or busy: it just loads on the first question instead
        log("offline brain warm-up skipped", repr(e)[:100])


def ask_qwen(question, hard=False):
    """Short spoken answer from the offline model (with the same memory and context)."""
    if not ensure_ollama():
        return "[sympathetic] Sorry, I can't answer that without the internet: my offline brain isn't set up on this laptop."
    msgs = [{"role": "system", "content": brain_system_offline(hard)}]
    msgs += [{"role": "assistant" if r == "model" else "user", "content": t} for r, t in HISTORY]
    body = {"model": brain_model(), "stream": False, "think": False, "keep_alive": brain_stay(),
            "options": {"temperature": 0.3, "num_ctx": 4096, "num_predict": 220 if hard else 120},
            "messages": msgs + [{"role": "user", "content": question}]}
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return re.sub(r"[*#_`]", "", json.load(r)["message"]["content"]).strip()
    except urllib.error.HTTPError as e:
        log("offline brain", "http", e.code)  # 404 = the model isn't downloaded (or Ollama looks in another folder)
        if e.code == 404:
            return ("[sympathetic] Sorry, my offline brain isn't downloaded on this laptop. Open Pluto Control, Settings, "
                    "and press Save: I'll download it.")
        return "[sympathetic] Sorry, I can't answer that right now. Please check the internet, and I'll be right with you."
    except OSError as e:
        log("offline brain", repr(e)[:80])
        return "[sympathetic] Sorry, I can't answer that right now. Please try again in a moment."


SITE_LIKE = re.compile(r"[a-z0-9][a-z0-9.'-]*(?: [a-z0-9][a-z0-9.'-]*){0,2}")  # a name of up to 3 words ("instagram")
# Well-known websites open at once (Chrome, Google, top result). Any other name ("STME group") may be something INSIDE
# the app you're using (a chat, a song, a file), so the brain decides, knowing what's on screen and what you just did.
KNOWN_SITE = re.compile(r"(?:the )?(instagram|insta|youtube|youtube studio|youtube music|facebook|twitter|x|linkedin|gmail|"
                        r"google|google (drive|docs|sheets|slides|maps|meet|calendar|photos|translate|classroom)|drive|"
                        r"chat ?gpt|gemini|claude|perplexity|wikipedia|amazon|flipkart|myntra|meesho|netflix|prime video|"
                        r"hotstar|jio ?hotstar|spotify|github|reddit|pinterest|quora|stack ?overflow|canva|figma|notion|"
                        r"zomato|swiggy|naukri|indeed|internshala|unstop|leetcode|hackerrank|codechef|geeks ?for ?geeks|"
                        r"coursera|udemy|medium|discord|outlook|yahoo|bing|whatsapp web|telegram web|irctc|paytm|"
                        r"phonepe|aws console|aws|azure portal|vercel|netlify|replit|kaggle|hugging ?face)(?: website| site)?")
NOT_SITE = re.compile(r"\b(my|file|files|folder|document|documents|pdf|doc|photo|photos|resume|report|download|downloads|"
                      r"desktop|picture|video|song|it|this|that|new|last|recent)\b|\.(pdf|docx?|xlsx?|pptx?|txt|png|jpe?g|mp4)$")


# Services that have both a Windows app and a website: tasks use the app when it's installed, else the website
SERVICE_IN_TASK = re.compile(r"\b(whatsapp|telegram|instagram|facebook|messenger|linkedin|youtube|spotify|netflix|prime video|"
                             r"discord|slack|teams|zoom|outlook|notion|canva|figma|chat ?gpt|claude|snapchat|pinterest)\b", re.I)
IN_BROWSER = re.compile(r"\b(chrome|browser|edge|brave|firefox|website|web ?site|web version|web app|web\.whatsapp)\b", re.I)


def open_site(name):
    """Not an installed app: Chrome, Google it, click the top result. Returns the page title, or None."""
    try:
        import desktop
        return desktop.open_site(name, log)
    except Exception as e:
        log("open site failed", repr(e)[:100])
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(name))
        return None


def close_window(name):
    try:
        import desktop
        return desktop.close_window(name)
    except Exception:
        return False


NO_NET_SITE = "[calm] {} is a website, and there's no internet right now, so it won't load. I can still open your apps and files."
# A job about an app's window (not something inside it): no need to open the app first
WINDOW_JOB = re.compile(r"^(?:please\s+)?(?:close|quit|exit|minimi[sz]e|maximi[sz]e|restore|hide|switch to|bring up|go back to)\b", re.I)
QUEUE_TTL = 600  # a task asked for while Pluto was busy is dropped if it's still waiting after 10 minutes


TASK_FILLER = {"the", "a", "an", "my", "please", "chat", "conversation", "for", "me", "now", "just", "can", "you", "could",
               "pluto", "hey", "go", "ahead", "and"}


def same_task(a, b):
    """The same job asked for twice ('open STME group in WhatsApp' / 'open the STME group chat in WhatsApp')? The
    same words apart from filler, allowing one word heard a little differently ('STM' / 'STME'), but not another
    name ('Rahul' / 'Rohan'), another number or on/off."""
    def words(x):
        return set(re.findall(r"[a-z0-9']+", re.sub(r"\s*\(.*?\)\s*$", "", (x or "").lower()))) - TASK_FILLER
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    xa, xb = wa - wb, wb - wa
    if not xa and not xb:
        return True
    if len(xa) == len(xb) == 1 and len(wa) >= 3:
        x, y = xa.pop(), xb.pop()
        if x.isdigit() or y.isdigit() or {x, y} == {"on", "off"}:
            return False
        return difflib.SequenceMatcher(None, x, y).ratio() >= 0.8
    return False


HELP = re.compile(r"^(?:so |okay |ok |and )?(?:what (?:all |else )?(?:can|could) you do|what do you do|what are you (?:able to do|"
                  r"capable of|for)|how (?:do|can|should) i use you|how do you work|how does this work|what can i (?:ask|say|tell)"
                  r"(?: you)?|what can you help (?:me )?with|help|i need help|what are your (?:features|skills|abilities))"
                  r"(?: (?:pluto|exactly|here|for me|now))?\??$")
HELP_REPLY = ("[happy] Quite a lot! Ask me anything, or tell me what to do on your laptop. For example: open Spotify, turn "
              "the volume down, set a timer for 10 minutes, remind me at 6 to call Mom, read my latest mails, send hi "
              "to Mom on WhatsApp, or what's on my screen? [warm] I can "
              "also fill in forms, find files, and even build small apps. Say bye when you're done.")


def handle(text, app_list):
    """Spoken command -> (reply to say, action taken). Never sends, deletes or pays."""
    t = re.sub(r"[^\w\s'.-]", " ", text.lower()).strip().rstrip(".")
    t = re.sub(r"\s+", " ", FILLER.sub("", t)).strip().rstrip(".")
    if QUIT.search(t):
        return f"Goodbye, {user_name()}.", "QUIT"
    if not t or re.fullmatch(r"(stop|cancel|never ?mind|nothing|no|leave it|nothing thanks)", t):
        return "Okay.", "cancelled"
    m = re.fullmatch(r"(?:search|look up|google)(?: for)? (.+?) on youtube|(?:play|search) (.+?) on youtube|(?:search )?youtube (?:for )?(.+)", t)
    if m:
        q = next(g for g in m.groups() if g)
        webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q))
        return f"Searching YouTube for {q}.", f"youtube:{q}"
    m = re.fullmatch(r"(?:search|google|look up)(?: google)?(?: for)? (.+?)(?: on google)?", t)
    if m:
        q = m.group(1)
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(q))
        return f"Searching Google for {q}.", f"google:{q}"
    m = re.fullmatch(r"(?:open|launch|start|run|show|go to)(?: up)?(?: the| my)? (.+?)(?: app| application| for me)?", t)
    if m:
        name = m.group(1)
        opened = apps.open_app(name, app_list)
        if opened:
            return f"Opening {opened}.", f"open:{opened}"
        if KNOWN_SITE.fullmatch(name) or re.search(r"\.(com|in|org|net|io|ai|co|dev|app)$", name):  # Chrome, Google it, click the top result
            if not is_online():
                return NO_NET_SITE.format(name.title() if name.islower() else name), f"site-offline:{name}"
            title = open_site(name)
            shown = name.title() if name.islower() else name
            return (f"Opening {shown}." if title else f"Here's what Google found for {shown}."), (f"site:{name}" if title else f"google:{name}")
        answer, which = ask_brain(text)  # "open my resume", "open the report": let the brain decide
        return answer, f"brain:{which}"
    m = re.fullmatch(r"(?:close|quit|exit)(?: the| my)? ([a-z0-9][a-z0-9 .'-]{1,30}?)(?: app| application| window| please)?", t)
    # 'close it' / 'close this' name no app: the brain decides (a title search for 'it' closed any window with 'it' in it)
    if m and " and " not in t and not re.search(r"\b(all|every|tabs?|other|everything)\b", t) and \
            not re.fullmatch(r"(?:it|this|that|them|these|those|one|(?:this|that) (?:one|window|app|thing))", m.group(1)) and \
            not set(m.group(1).split()) <= quick.FRONTISH and len(re.sub(r"[^a-z0-9]", "", m.group(1))) >= 3:
        if close_window(m.group(1)):
            return f"Closing {m.group(1).title()}.", f"close:{m.group(1)}"
    if HELP.match(t):  # a new user's first question: a clear answer with things to try, even when the AI is busy
        return HELP_REPLY, "help"
    if re.search(r"\bwhat(?:'s| is)? (?:the )?time\b|\btime is it\b", t):
        return datetime.datetime.now().strftime("It's %I:%M %p.").replace(" 0", " "), "time"
    if re.search(r"\bwhat(?:'s| is)? (?:the |today's )?(?:date|day)\b|\bwhich day\b", t):
        return datetime.datetime.now().strftime("Today is %A, %d %B."), "date"
    m = re.fullmatch(r"(?:go|switch to|use|turn on|enable)(?: the)? (online|offline|gemini|auto|automatic)(?: mode| brain)?", t)
    if m:
        mode = {"online": "auto", "gemini": "auto", "automatic": "auto"}.get(m.group(1), m.group(1))
        s = settings()
        s["mode"] = mode
        save_settings(s)
        if mode == "offline":
            threading.Thread(target=warm_offline_brain, daemon=True).start()
            return "Offline mode. I'll answer with the model on this laptop.", "mode:offline"
        if not gemini_available():
            return "Online mode is on, but Gemini isn't connected yet. Sign in to the Gemini CLI or add a key.", "mode:auto"
        return "Online mode. I'll use Gemini when the internet is available.", "mode:auto"
    if re.search(r"\b(are you|which mode|what mode).*(online|offline|mode)\b", t):
        on = settings().get("mode", "auto") != "offline" and gemini_available() and is_online()
        return ("I'm online, using Gemini." if on else "I'm using my offline brain."), "mode:status"
    answer, which = ask_brain(text)
    return answer, f"brain:{which}"


class Pluto:
    bg_streak, since_wake, utt_secs = 0, 0, 0.0  # defaults (set per conversation; see __init__)
    # the mic: chunks from the stream now open, tries that failed in a row, silent now, any sound at all since start
    mic_chunks, mic_fails, mic_silent, mic_heard, device = 0, 0, False, False, None
    mic_muted, resting = False, False  # muted in Windows; closed because the screen is off (see _resting)
    timers = None  # timers, alarms and reminders (timers.py), started once Pluto is ready
    # the last few things Pluto said aloud, with when ({text, start, end}), and when the last thing heard was caught
    said_lines, utt_end = None, 0.0

    def __init__(self, delay=0, mic=None):
        self.app_list = apps.load()
        self.quit = threading.Event()
        self.ready = threading.Event()
        self.wake_now = threading.Event()  # hotkey: next utterance is a command
        self.mode, self.deadline = "wake", 0.0
        self.speaking_until = 0.0  # ignore our own voice coming back through the mic
        self.paused_for = None
        self.voice = None
        self.stats = {"utterances": 0, "wakes": 0}
        # Mic check (Pluto Control): the sound level now, and what Pluto heard lately and what it did about it. Kept in
        # memory only; talk that wasn't for Pluto is noted only while the mic check is open (mic_check_until).
        self.meter, self.meter_noise, self.meter_trigger = 0.0, 0.0, 0.0
        self.heard_log, self.mic_check_until = collections.deque(maxlen=12), 0.0
        self.events, self.event_id = collections.deque(maxlen=300), 0
        self.ev_lock = threading.Lock()
        self.history = sessions.Sessions(enabled=lambda: settings().get("save_history", True))  # Pluto Control's History
        self.convo = False      # after "Hey Pluto": stay on screen and keep listening until dismissed
        self.pending = None     # the agent is waiting for a spoken answer
        self.agent = None
        self.mouth = self.gate = None
        self.turn = 0           # each new command; an answer that arrives after you've moved on is not spoken
        self.partial = None     # you paused mid-sentence: Pluto waits a moment for the rest
        self.cmd_at = 0.0       # when your last command was taken ("And open Claude too" right after it adds to it)
        self.heard_s = 0.0      # seconds of sound in the last thing the mic caught
        self.last_said = ""     # Pluto's last words: a hint for hearing your reply (names, terms)
        self.said_at = 0.0      # when Pluto last finished speaking (its own words can come back through the mic)
        self.convo_at = 0.0     # when the conversation began (it ends by itself after a quiet spell)
        self.bg_streak = 0      # lines of background talk in a row (a film, TV nearby): enough of them end the conversation
        self.since_wake = 0     # lines heard since "Hey Pluto" or the hotkey: the first one is always for Pluto
        self.utt_secs = 0.0     # how long the last thing heard was (to tell when it began)
        self.media_at = 0.0     # when the speakers last played something that wasn't Pluto (a video, music)
        self.done_thread = None  # the task thread that has told you its result (finished, even while it's still speaking)
        self.queue = []         # tasks you asked for while Pluto was busy: done next, in order
        self.barge_at, self.barged = 0.0, None  # when you last talked over Pluto, and what it was saying
        self.ui = overlay.Overlay()  # glowing screen edge + "Ask Pluto" pill
        self.ui.light = theme_is_light()  # white or dark "Ask Pluto" bar, like the rest of Pluto
        self.ui.start()
        threading.Thread(target=self._load, args=(delay, mic), daemon=True).start()

    # ---- start-up ----
    def _trim_log(self):
        gone = trim_log()
        if gone:
            log(f"log clean-up: removed {gone} lines older than {log_days()} days")

    def _find_mic(self, quiet=False):
        """The microphone to use, or None when there's none (Pluto still works: type to it in Pluto Control)."""
        try:
            return voice.mic_device(settings().get("mic") or None)  # the one you picked in the mic check, if plugged in
        except (RuntimeError, OSError) as e:
            if not quiet:
                log("no microphone found", repr(e)[:80])
            return None

    def use_mic(self, name):
        """You picked a mic in the mic check ('' = let Pluto choose). Saved; the listening switches to it within a
        second. Returns the mic in use now."""
        s = settings()
        s["mic"] = str(name or "")[:200]
        save_settings(s)
        found = self._find_mic(quiet=True)
        if found and found != self.device:
            log("switching microphone to", found, "(picked in the mic check)" if name else "(automatic)")
            self.device, self.mic_fails = found, 0
        return self.device

    def _mic_back(self):
        """The mic you picked was unplugged, so another one is in use: switch back once it's plugged in again."""
        want = settings().get("mic") or ""
        if want and want != self.device:
            try:
                if want in voice.list_mics():
                    log("your microphone is back:", want)
                    self.device, self.mic_fails = want, 0
            except (RuntimeError, OSError):
                pass

    def _load(self, delay, mic):
        """Everything Pluto needs, loaded on the side. If it fails (a model that couldn't load), say so and exit with an
        error, so the supervisor tries again a little later, instead of sitting there doing nothing."""
        try:
            self._load_all(delay, mic)
        except Exception as e:
            log("start-up failed", repr(e)[:300])
            voice.toast(f"{NAME} couldn't start", f"{type(e).__name__}: {str(e)[:120]}. It will try again in a moment.")
            os._exit(3)

    def _load_all(self, delay, mic):
        time.sleep(delay)
        self.trimmed_on = datetime.date.today()
        threading.Thread(target=self._trim_log, daemon=True).start()
        import voice
        self.voice = voice
        self.device = mic or self._find_mic()
        quick.mic_name = lambda: self.device or ""  # for "mute my mic"
        micguard.watch_power()  # when the screen goes off or on
        self.wake_ears = voice.Ears("base.en", threads=2, prompt="Hey Pluto.")
        # Commands: large-v3-turbo on the graphics card when there is one (accurate, ~0.5 s), else small.en on the CPU
        self.ears = voice.Ears("small.en", threads=4, prompt=f"Hey Pluto. {voice.APP_WORDS}.", gpu=settings().get("gpu_ears", True))
        log("ears", self.ears.device)
        self.ears.on_switch = lambda why: log("ears | the graphics card failed: hearing on the CPU from now on", why)
        self.mouth = voice.Mouth()
        self.mouth.on_level = lambda v: self.ui.level(v * 0.9)  # the glow waves with Pluto's voice
        if self.mouth.can_interrupt:  # lets you talk over Pluto
            self.gate = voice.BargeIn(self.mouth, os.path.join(HERE, "cache", "echo.json"))
        if self.mouth.tts:  # "Yes?", "One sec." made now, so Pluto answers "Hey Pluto" at once
            threading.Thread(target=self.mouth.warm_up, args=(WAKE_REPLIES + THINKING + LOOKING + SORRY,), daemon=True).start()
        import agent as agent_mod
        import desktop
        self.agent_mod, self.desktop = agent_mod, desktop
        hooks = dict(say=self.say, ask=self.ask_user, notify=self.notify, log=log,
                     progress=lambda s: None if self.pending else self.ui.show("thinking", s),
                     open_app=lambda n: apps.open_app(n, self.app_list),
                     note=lambda s: self.event("pluto", s))  # shown in Pluto Control, not spoken
        import bridge
        agent_mod.BRIDGE = bridge.Bridge(log=log).start()  # lets the agent work in YOUR Chrome via the Pluto Bridge extension
        self.web_agent = agent_mod.Agent(**hooks)        # websites: fast and precise (reads the page itself)
        self.desk_agent = desktop.DesktopAgent(**hooks)  # anything else on the laptop: screenshot + mouse/keyboard + PowerShell
        self.web_agent.partner, self.desk_agent.partner = self.desk_agent, self.web_agent  # stuck? the other tries another way
        import local_agent
        self.local_agent = local_agent.LocalAgent(**hooks)  # no internet or no key: the model on this laptop does tasks
        self.local_agent.model, self.local_agent.ensure_ollama = brain_model, ensure_ollama
        self.local_agent.stay = brain_stay
        self.web_agent.fallback = self.desk_agent.fallback = self.local_agent  # the internet drops mid-task: carry on offline
        agent_mod.ON_OFFLINE, agent_mod.ON_KEY_REFUSED = mark_offline, mark_key_refused
        threading.Thread(target=watch_network, args=(self.quit,), daemon=True).start()
        import builder
        self.builder = builder.Builder(**hooks)  # ideas -> designed, coded, tested (and deployed if you say so)
        self.agent = self.web_agent
        TASK_NOW["report"] = lambda: (self._busy_agent().report() if self._busy_agent() else None)
        threading.Thread(target=self._work_queue, daemon=True).start()
        threading.Thread(target=lambda: setattr(self, "app_list", apps.refresh()), daemon=True).start()
        self.ready.set()
        import control
        self.control_url = control.start(self)  # Pluto Control (local chat panel)
        log("ready", f"mic={self.device or 'none'}")
        self.ready_at = time.time()
        self.timers = timers.Timers().start(self._timer_due, self.quit)  # (ones missed while Pluto was off are said now)
        if self.device and self._check_mute():
            self.ui.show("hello", f"{NAME} is on, but your microphone is muted")
        elif self.device:
            self.ui.show("hello", f"{NAME} is on. Say 'Hey {NAME}'")  # start-up glow animation
        else:
            self.ui.show("hello", f"{NAME} is on, but there's no microphone")
            self._no_mic_note()
        self.ui.hide(after=3.0)

    def _no_mic_note(self):
        if not getattr(self, "mic_told", False):  # once a run
            self.mic_told = True
            self.voice.toast(f"{NAME} can't find a microphone", "Plug one in, or switch it on in Windows Settings › Privacy & "
                             f"security › Microphone. Meanwhile you can type to {NAME} in {NAME} Control.")

    def _check_mute(self):
        """Is the mic muted in Windows (its key on the keyboard, or Settings)? Looked at every few seconds while listening:
        a muted Pluto only looked deaf (9 Dec: four hours, with nothing said about it). It's never unmuted unasked."""
        muted = bool(self.device and quick.mic_muted(self.device))
        if muted != self.mic_muted:
            self.mic_muted = muted
            log("mic is muted in Windows" if muted else "mic is no longer muted")
        return muted

    def _say_muted(self):
        """You want to talk (the hotkey, the Talk button), but the mic is muted: say so, instead of listening to nothing."""
        self.convo, self.mode = False, "wake"
        self.ui.show("speaking", "Your microphone is muted")
        self.say("[sympathetic] Your microphone is muted, so I can't hear you. Press the mic key on your keyboard to unmute it.")
        self.ui.hide(after=1.5)

    def _resting(self):
        """Should the mic be closed because the screen is off (on battery, or the lid is shut; Settings)? An open mic keeps
        the laptop awake, so not while a task runs, or a timer or alarm is due in the next hours: they need it awake."""
        if not micguard.screen_is_off() or not micguard.resting(screen_off()):
            return False
        if self._busy_agent() or self.pending is not None or (self.mouth and self.mouth.playing):
            return False
        return not (self.timers and any(x["due"] < time.time() + 12 * 3600 for x in self.timers.pending()))

    # ---- speaking ----
    def say(self, text, record=True):
        """Speak (text may carry [mood] tags). Returns False if you talked over it or stopped it."""
        if not text:
            return True
        plain = voice.clean(text)
        if record:
            self.event("pluto", plain)
            self.last_said = plain
        if micguard.users():  # a call is on: never make a sound or cover the screen
            self.ui.hide()
            self.voice.toast(NAME, plain)
            return True
        simple = not self.mouth.can_interrupt  # no live sound device: ignore the mic while talking, as before
        if simple:
            self.speaking_until = time.time() + 60
        if self.said_lines is None:
            self.said_lines = collections.deque(maxlen=5)
        line = {"text": plain, "start": time.time(), "end": None}  # end None: still saying it
        self.said_lines.append(line)
        try:
            return self.mouth.say(text)
        finally:
            self.said_at = line["end"] = time.time()
            if simple:
                self.speaking_until = time.time() + 0.5

    def event(self, who, text, via="voice"):
        """One message: shown in Pluto Control and kept in the conversation history."""
        text = str(text)[:4000]
        sid, new = self.history.add(who, text, via)
        if new and who == "you":
            HISTORY.clear()  # a new conversation: the brain starts fresh too
        with self.ev_lock:
            self.event_id += 1
            self.events.append({"id": self.event_id, "t": time.strftime("%H:%M"), "who": who, "text": text, "sid": sid})

    def ask_user(self, question, timeout=120):
        """Used by the agent: ask out loud, wait for the spoken answer (None if none)."""
        ev = threading.Event()
        self.pending = {"event": ev, "answer": None}
        self.convo, self.mode = True, "command"
        self.ui.show("speaking", question)
        self.say(question)
        self.ui.show("listening", "Answer Pluto")
        ev.wait(timeout)
        ans, self.pending = self.pending["answer"], None
        return ans

    def notify(self, text):
        """Agent finished (or failed): tell the user, wherever they are."""
        log("agent says", text)
        self.done_thread = threading.current_thread()  # this task is over: the next thing you say is a new request
        if HISTORY and HISTORY[-1][0] == "model":  # so the brain knows the result ("what did you find?")
            HISTORY[-1] = ("model", HISTORY[-1][1] + " (Result: " + voice.clean(text)[:400] + ")")
        if micguard.users():
            self.voice.toast(NAME, text)
            return
        self.voice.beep("done")
        self.ui.show("speaking", text)
        self.say((f"{user_name()}, " if not self.convo else "") + text)
        if not self.convo:  # the conversation ended while it worked: a few seconds to reply without "Hey Pluto"
            self.mode, self.deadline = "command", time.time() + 8
            self.since_wake = 0
        self.ui.show("listening")

    def _timer_due(self, item, late):
        """A timer, alarm or reminder is due (timers.py): a chime, then Pluto says it. During a call or a meeting only a
        silent notification. Afterwards a few seconds to say "snooze" without "Hey Pluto"."""
        text = timers.spoken(item, late, user_name())
        plain = voice.clean(text)
        log("timer due:", item["kind"], f"({int(late)} s late)" if late > 120 else "")  # (not what the reminder says)
        self.event("pluto", plain)
        self.voice.toast(f"{NAME}: {timers.title(item)}", plain)
        if micguard.users() or not self.mouth:
            return
        for _ in range(60):  # let Pluto finish what it's saying first (up to 30 s)
            if not self.mouth.playing:
                break
            time.sleep(0.5)
        for _ in range(3 if item["kind"] == "alarm" else 2):
            self.voice.beep("timer")
        self.ui.show("speaking", plain)
        self.say(text, record=False)
        if not self.convo:
            self.mode, self.deadline = "command", time.time() + 8
            self.since_wake = 0
        self.ui.show("listening")

    def _end_quiet_convo(self, now, talking=False):
        """A conversation nobody has spoken in for a while (30 s; Settings) ends by itself, so talk in the room doesn't
        become commands (8 Dec: 'Hello', 'Okay?' and Hindi chat nearby were taken as requests). True if it ended."""
        if not self.convo:
            self.convo_at = 0.0
            return False
        if not getattr(self, "convo_at", 0.0):
            self.convo_at = now  # it has just begun (a wake, the hotkey, or an agent's question)
        if self.pending is not None or talking or (self.mouth and self.mouth.busy_at(now)):
            return False  # waiting for your answer, you're speaking, or Pluto is
        limit = convo_quiet()
        if not limit or now - max(self.cmd_at, self.said_at, self.convo_at) <= limit:
            return False
        log(f"conversation ended after {limit} s of quiet (say 'Hey {NAME}' to talk again)")
        self.end_convo("")
        self.voice.beep("bye")
        return True

    def end_convo(self, goodbye="Okay."):
        HISTORY.clear()  # a new conversation starts fresh
        self.convo, self.mode = False, "wake"
        if goodbye:
            self.ui.show("speaking", voice.clean(goodbye))
            self.say(goodbye)
        self.history.end()
        self.ui.hide(after=0.6)

    def interrupt(self):
        """Hotkey or Talk button while Pluto is talking: stop and listen."""
        if self.mouth:
            self.mouth.stop()
        self.wake_now.set()

    # ---- the always-on loop ----
    def listen_forever(self):
        self.ready.wait()
        while not self.quit.is_set():
            busy = micguard.users()
            if busy:  # call or meeting: keep the mic closed
                if not self.paused_for:
                    self.paused_for = busy[0]
                    log("paused, mic used by", busy)
                    self.voice.toast(f"{NAME} paused", f"{busy[0]} is using the microphone. I'll listen again after your call.")
                self.quit.wait(2)
                continue
            if self.paused_for:
                log("resumed after", self.paused_for)
                self.voice.toast(f"{NAME} is listening again", f"Say 'Hey {NAME}'.")
                self.paused_for = None
            if self._resting():
                if not self.resting:
                    self.resting = True
                    log("mic closed: the screen is off")
                    if self.convo:
                        self.end_convo("")
                self.quit.wait(0.5)
                continue
            if self.resting:
                self.resting = False
                log("mic open again: the screen is on")
            if not self.device:  # no microphone (yet): look again every 15 s, someone may plug one in
                self.device = self._find_mic(quiet=True)
                if not self.device:
                    self._no_mic_note()
                    self.quit.wait(15)
                    continue
                log("microphone found", self.device)
                self.voice.toast(f"{NAME} can hear you now", f"Say 'Hey {NAME}'.")
            self.mic_chunks = 0
            self._stream_until_interrupted()
            if self.quit.is_set():
                break
            if self.mic_chunks:  # it worked for a while (then sleep, a call, a device change): reopen shortly
                self.mic_fails = 0
                self.quit.wait(1)
                continue
            # The mic didn't open at all (unplugged, or in use in a way Windows won't share): try again, less and less
            # often, and look for another mic after a few tries (a headset unplugged -> the laptop's own mic).
            self.mic_fails = getattr(self, "mic_fails", 0) + 1
            if self.mic_fails == 3:
                log("the microphone won't open", self.device)
                found = self._find_mic(quiet=True)
                if found != self.device:
                    log("switching microphone to", found or "none")
                    self.device, self.mic_fails = found, 0
                    continue
                self.voice.toast(f"{NAME} can't open the microphone", f"{self.device} won't open. Check that it's plugged "
                                 "in and allowed in Windows Settings › Privacy & security › Microphone.")
            self.quit.wait(min(30, 2 ** self.mic_fails))

    def _stream_until_interrupted(self):
        stream = self.voice.MicStream(self.device)
        seg = self.voice.Segmenter(silence_s=0.8, max_s=20.0)  # long commands fit; a short breath doesn't end them
        stream.start()
        last_check, last_sound, last_beat, peak, talking, loud = 0.0, time.time(), time.time(), 0.0, False, 0
        mic_look = time.time()  # when Pluto last looked whether the mic you picked is plugged in again
        mute_look = 0.0  # ...and whether the mic is muted in Windows
        guess = None  # Whisper's early go at a command while you pause (used if you don't say more)
        behind = False  # the loop fell more than 10 s behind the mic (logged once, so a stall shows in the log)
        try:
            while not self.quit.is_set():
                item = stream.get(timeout=1.0)
                if item is None:
                    if not stream.alive or time.time() - last_sound > 20:
                        if self.mic_chunks:  # (one that never opened is noted by listen_forever)
                            log("mic stream stopped delivering audio: reopening")
                        return
                    continue
                t, chunk = item
                self.mic_chunks += 1
                now = time.time()
                lvl = float(np.abs(chunk).max())
                self.meter = max(lvl, self.meter * 0.8)  # the mic check's bar: jumps up, falls back smoothly
                self.meter_noise, self.meter_trigger = seg.noise, seg.level
                if lvl > 0:
                    last_sound, self.mic_silent = now, False
                    self.mic_heard = True
                peak = max(peak, lvl)
                if now - last_sound > 20 and not self.mic_muted:  # pure digital silence for 20 s: the device hung (sleep, unplug), or is muted
                    if not self.mic_silent:  # once, not every 20 s while it's muted
                        self.mic_silent = True
                        log("mic is silent: reopening")
                    if not self.mic_heard and not getattr(self, "silence_told", False):
                        self.silence_told = True  # not one sound since Pluto started: muted, or blocked by Windows
                        self.voice.toast(f"{NAME} hears only silence", f"{self.device} sends no sound. Is it muted, or "
                                         "switched off in Windows Settings › Privacy & security › Microphone?")
                    return
                if now - last_beat > 600:  # health line every 10 minutes (no words, just numbers)
                    log(f"alive: utterances={self.stats['utterances']} wakes={self.stats['wakes']} "
                        f"background={seg.noise:.4f} trigger={seg.level:.4f} loudest={peak:.3f}")
                    last_beat, peak = now, 0.0
                    if getattr(self, "trimmed_on", None) != datetime.date.today():  # once a day: old log lines go
                        self.trimmed_on = datetime.date.today()
                        threading.Thread(target=self._trim_log, daemon=True).start()
                if now - last_check > 0.5:
                    last_check = now
                    if micguard.users():
                        return  # a call started: close the mic now
                    if now - mute_look > 3:
                        mute_look = now
                        self._check_mute()
                    if self._resting():
                        return  # the screen went off: close the mic, so the laptop can sleep
                    if self.device != stream.device:
                        return  # you picked another mic in the mic check: reopen with that one
                    if now - mic_look > 60 and not seg.active:
                        mic_look = now
                        if settings().get("mic") not in ("", None, self.device):
                            threading.Thread(target=self._mic_back, daemon=True).start()
                    if self._end_quiet_convo(now, seg.active):
                        seg.reset()
                    if not self.mouth.busy_at(now) and now - self.said_at > 0.5:
                        try:
                            loud = loud + 1 if quick.speaker_level() > 0.02 else 0
                        except OSError:
                            loud = 0
                        if loud >= 2:  # sound for a second or more (not a beep): a video or music is playing
                            self.media_at = now
                if self.wake_now.is_set():
                    self.wake_now.clear()
                    seg.reset()
                    if self._check_mute():
                        threading.Thread(target=self._say_muted, daemon=True).start()
                        continue
                    self.mode, self.deadline, self.convo = "command", time.time() + 8, True
                    self.since_wake, self.bg_streak = 0, 0
                    self.ui.show("listening")
                    self.voice.beep("listen")
                    self.speaking_until = time.time() + 0.3  # don't hear our own beep
                if time.time() - t > 10:
                    if not behind:
                        log("listening fell behind: skipped old audio")
                    behind = True
                    seg.reset()  # stale audio
                    continue
                behind = False
                if self.mouth.busy_at(t) and not self.barge_at <= t <= self.barge_at + 0.8:
                    seg.reset()  # never take Pluto's own voice for yours...
                    talking = True
                    if self.gate:  # ...but notice when you talk over it
                        verdict = self.gate.feed(t, chunk, seg.noise)
                        if verdict == "duck":
                            self.mouth.duck(0.35)
                        elif verdict == "check":
                            self._talked_over(seg, t)
                    continue
                if talking:  # Pluto just finished talking
                    talking = False
                    if self.gate:
                        self.gate.learn()
                        self.gate.reset()
                if t < self.speaking_until:
                    seg.reset()  # our own beep (or speech when there is no live sound device)
                    continue
                if self.mode == "command":
                    self.ui.level(float(np.sqrt(np.mean(chunk * chunk))))  # bars and glow follow your voice
                    if not self.convo and self.pending is None and time.time() > self.deadline and not seg.active:
                        self.mode = "wake"  # one-off command and nothing said: back to waiting for "Hey Pluto"
                        self.ui.hide()
                # A command only counts as finished after a longer pause, so a breath mid-sentence doesn't cut it in two.
                # Whisper starts on what you've said after a short quiet, so that longer pause costs no time.
                seg.silence_s = COMMAND_PAUSE if self.mode == "command" else WAKE_PAUSE
                audio = seg.feed(chunk)
                if audio is not None:
                    early = guess if guess and guess["key"] == seg.last_key else None
                    guess = None
                    self.heard_s, self.utt_end = seg.last_spoke, t  # t: when its last sound was caught
                    self._utterance(audio, early)
                elif self.mode == "command" and seg.active and seg.quiet >= EARLY_GUESS and self.partial is None and \
                        (guess is None or (guess["key"] != seg.key and guess["done"].is_set())):
                    guess = self._early_guess(seg)
                elif self.partial and time.time() > self.partial["until"] and not seg.active:
                    self._finish_partial()  # you paused mid-sentence and didn't go on: use what you said
        finally:
            stream.stop()

    def _talked_over(self, seg, t):
        """You spoke while Pluto was talking. Really you (stop and listen), or its own voice / an 'mm-hm' (carry on)?"""
        heard = self.wake_ears.text(self.gate.audio())
        spoken = self.mouth.text
        verdict = self.voice.barge_verdict(heard, spoken)
        if verdict == "talk" and self.gate.voiced < 0.5 and len(heard.split()) < 3:
            verdict = "ignore"  # a moment of sound ('yeah', a cough): only 'stop' / 'wait' cuts in
        if verdict == "talk" and not self.convo and self.pending is None and wake_split(heard) is None:
            verdict = "ignore"  # not in a conversation: only "stop" or "Pluto, ..." cuts in (not the TV)
        if verdict not in ("talk", "stop"):
            self.gate.dismiss(echo=verdict == "echo")
            self.mouth.duck(1.0)
            return
        log("you talked over Pluto", verdict)
        self.mouth.stop()
        self.barge_at, self.barged = t, spoken
        self.mode, self.deadline = "command", time.time() + 8
        if verdict == "talk":
            self.convo = True
        self.ui.show("listening")
        seg.start_with(self.gate.chunks())  # keep what you've said so far
        self.gate.reset()

    def _early_guess(self, seg):
        """You've paused: start hearing what you said now, on the side. If you don't say more, it's the answer."""
        guess = {"key": seg.key, "done": threading.Event(), "text": None}
        audio, said = np.concatenate(seg.buf), self.last_said

        def work():
            try:
                guess["text"], guess["sure"] = self.ears.hear(audio, said)
            except Exception as e:
                log("early hearing failed:", e)
            finally:
                guess["done"].set()
        threading.Thread(target=work, daemon=True).start()
        return guess

    def _utterance(self, audio, early=None):
        secs, t0 = len(audio) / 16000, time.time()
        if self.mode == "command" and secs >= 12:  # Pluto waited this long for a pause: noise in the room may keep it listening
            log(f"long listen: {secs:.0f}s of sound before a pause ({getattr(self, 'heard_s', 0.0):.0f}s above the voice level)")
        self.utt_secs = secs
        if self.mode == "command":
            woke = False
            if self.partial is not None:  # the rest of a sentence you paused in: hear it all together
                p, self.partial = self.partial, None
                audio = np.concatenate([p["audio"], np.zeros(4800, np.float32), audio])
                self.utt_secs = len(audio) / 16000
                text, sure = self.ears.hear(audio, self.last_said)
                if p.get("wake"):
                    text, woke = wake_split(text) or text, True  # it began with "Hey Pluto"
            else:
                if early is not None and early["done"].wait(10) and early["text"] is not None:
                    text, sure = early["text"], early["sure"]  # heard while you paused: no extra wait
                else:
                    text, sure = self.ears.hear(audio, self.last_said)
                if self.barged is None and unfinished(text):
                    self.partial = {"audio": audio, "until": time.time() + 1.6}  # "Open..." / "...and go to": wait for the rest
                    self.ui.show("listening", text.rstrip(" .") + " ...")
                    return
            if time.time() - t0 > 3:
                log(f"slow hearing: {time.time() - t0:.1f}s for {secs:.1f}s of sound")
            self._command(text, sure, woke)
            return
        self.stats["utterances"] += 1
        heard = self.wake_ears.text(audio[:16000 * 4] if secs > 6 else audio)  # "Hey Pluto" comes first
        cmd = wake_split(heard)
        if cmd is None:
            close = near_miss(heard)
            if close:
                log("near miss (not woken):", close)  # helps tune Pluto to your voice
            if time.time() < getattr(self, "mic_check_until", 0.0) and heard.strip():
                self.heard(heard, "almost woke up (say \"Hey Pluto\" a bit more clearly)" if close
                           else "not for Pluto (no \"Hey Pluto\")")
            return
        self.stats["wakes"] += 1
        self.heard(heard, "woke up")
        self.convo, self.mode = True, "command"  # stay until dismissed
        self.since_wake, self.bg_streak = 0, 0
        if len(cmd.split()) >= 2:  # "Hey Pluto, open WhatsApp" in one breath: re-hear accurately
            self.ui.show("thinking", cmd)
            better = wake_split(self.ears.text(audio)) or cmd
            if unfinished(better):  # "Hey Pluto, open the..." and a pause: wait for the rest
                self.partial = {"audio": audio, "until": time.time() + 1.6, "wake": True}
                self.ui.show("listening", better.rstrip(" .") + " ...")
                return
            self.since_wake = 1
            self._run(better, addressed=True)
        else:
            log("wake", heard)
            self.ui.show("listening")
            threading.Thread(target=self.say, args=(random.choice(WAKE_REPLIES),), daemon=True).start()

    def _finish_partial(self):
        p, self.partial = self.partial, None
        text, sure = self.ears.hear(p["audio"], self.last_said)
        self.utt_secs = len(p["audio"]) / 16000
        if p.get("wake"):
            text = wake_split(text) or text
        self._command(text, sure, bool(p.get("wake")))

    def _background(self, text, why):
        """Talk that wasn't for Pluto (a film, TV or people nearby): not answered, and it doesn't keep the conversation
        open. A few such lines in a row end the conversation quietly (8 Dec night: a film kept one going for half an
        hour while Pluto chatted back to it)."""
        log(f"background talk: not answered ({why}) | {len(text.split())} words")  # never the words: they weren't for Pluto
        self.heard(text, f"background talk ({why}): not answered")
        self._background_line()

    def _background_line(self):
        self.bg_streak += 1
        if self.convo and self.pending is None and self.bg_streak >= BACKGROUND_END:
            log(f"conversation ended: {self.bg_streak} lines of background talk in a row (say 'Hey {NAME}' to talk again)")
            self.bg_streak = 0
            self.end_convo("")
            self.voice.beep("bye")
        else:
            self.ui.show("listening")

    def _own_voice(self, text):
        """Pluto's own words coming back through the mic? Checked against the last few things it said (not only the
        latest: 8 Dec 22:51 its "Hmm, I missed that." was heard back after it had already answered something else), and
        timed from when the sound was caught, not from when hearing it finished (slow hearing once took 12 s). A long
        stretch of room noise can start with its words, so the timing runs from where the sound began (8 Dec: 29 s)."""
        now = time.time()
        began = (self.utt_end or now) - getattr(self, "utt_secs", 0.0)
        lines = [(x["text"], x["end"] or now) for x in list(self.said_lines or ())]  # end None: still saying it
        lines.append((self.last_said, self.said_at))
        return any(own_echo(text, said, max(0.0, began - end)) for said, end in lines)

    def _command(self, text, sure=True, woke=False):
        """A spoken command has been heard: clean it up, check it was heard clearly, then run it."""
        if self.barged is not None:  # you talked over Pluto: drop its own words the mic caught at the start
            text, self.barged = self.voice.strip_echo(text, self.barged), None
            if STOP_ONLY.fullmatch(text.lower().strip(" .,!?")):
                self.ui.show("listening")  # just "stop" / "wait": Pluto is quiet now and keeps listening
                return
        if is_noise(text):  # Whisper's "Thank you." on silence, coughs, "um": keep listening
            if getattr(self, "heard_s", 0.0) >= 0.8:  # a second of sound but no words: noted, so a deaf spell shows
                log(f"no words in {self.heard_s:.1f}s of sound:", text or "-")
                self.heard(text or "(sound, no words)", "no words: ignored")
            return
        if not_english(text):  # mostly another language: talk nearby, not a command (Pluto would only guess at it)
            log(f"not English, not acted on: {len(text.split())} words")
            self.heard(text, "another language: not acted on")
            self._background_line()
            return
        if self._own_voice(text):
            log("ignored Pluto's own voice:", text)  # its words came back through the mic
            self.heard(text, "Pluto's own voice: ignored")
            return
        if not woke and background_talk(text, answer=self.pending is not None):
            self._background(text, "the same words again and again")
            return
        if not sure and len(text.split()) >= 3:  # Whisper itself wasn't sure: ask, rather than act on a mishearing
            if self.bg_streak and not woke:  # more unclear talk after background talk: no "Sorry?" every time
                self._background(text, "unclear")
                return
            log("not sure what was said:", text)
            self.heard(text, "not clear: asked you to say it again")
            self.bg_streak += 1
            self.ui.show("listening")
            threading.Thread(target=self.say, args=(random.choice(SORRY),), daemon=True).start()
            return
        if not self.convo:
            self.mode = "wake"
        more = follow_on(text, time.time() - self.cmd_at)
        if more != text:  # "And open Claude also." just after "Minimize the Spotify window.": the second half of it
            log("the rest of your last command:", text)
            text = more
        addressed = woke or self.since_wake == 0  # the first thing after "Hey Pluto" (or the hotkey) is for Pluto
        self.since_wake += 1
        self.voice.beep("done")
        self.ui.show("thinking")
        self.heard(text, "command")
        self._run(text, addressed=addressed)

    def heard(self, text, what):
        """For the mic check: what was heard and what Pluto did about it (memory only, the last 12)."""
        if getattr(self, "heard_log", None) is None:
            self.heard_log = collections.deque(maxlen=12)
        self.heard_log.append({"t": time.time(), "text": (text or "")[:160], "what": what})

    def mic_report(self):
        """The mic check's view; asking for it keeps the check 'open' for a few seconds (see mic_check_until)."""
        self.mic_check_until = time.time() + 4
        return {"device": getattr(self, "device", "") or "", "level": round(getattr(self, "meter", 0.0), 5),
                "noise": round(getattr(self, "meter_noise", 0.0), 5), "trigger": round(getattr(self, "meter_trigger", 0.0), 5),
                "paused_for": self.paused_for or "", "muted": self.mic_muted, "listening": self.mode == "command" or self.convo,
                "heard": list(getattr(self, "heard_log", []))[-8:]}

    def _run(self, text, addressed=False):
        """Spoken command on its own thread, so the ears keep listening (you can talk over the answer).
        addressed: it came with "Hey Pluto" or first after it, so it's surely for Pluto (never taken as background)."""
        self.cmd_at = time.time()
        threading.Thread(target=self.run_command, args=(text,), kwargs={"addressed": addressed}, daemon=True).start()

    def _start_task(self, task, kind, online):
        """Hand a job to Pluto's hands: the browser agent (websites) or the desktop agent (everything else), each able
        to hand over to the other; with no internet or no key, the offline helper (the model on this laptop)."""
        busy = self._busy_agent()
        if busy:  # one job at a time: this one goes next in line (unless it's the same job again)
            now = time.time()
            self.queue = [q for q in self.queue if now - q["t"] < QUEUE_TTL]
            if same_task(task, busy.task_text):
                return "[warm] I'm already doing that. I'll tell you as soon as it's done.", "agent:already"
            if any(same_task(task, q["task"]) for q in self.queue):
                return "[warm] That one's already next in line.", "agent:queued"
            self.queue.append({"task": task, "kind": kind, "t": now})
            return "[warm] Sure, I'll do that right after I finish what I'm doing now.", "agent:queued"
        return self._launch(task, kind, online)

    def _launch(self, task, kind, online):
        if not online and kind == "build":
            return ("[calm] Building apps needs my online brain. " + ("Please add a Gemini key in Pluto Control, Settings, "
                    "and I'll build it." if not gemini_available() else "Ask me again once the internet's back.")), "agent:offline"
        task, kind = self._app_or_web(task, kind)
        import fastjobs
        if online and kind == "desk" and (fastjobs.mail_job(task) or fastjobs.read_job(task)):
            kind = "web"  # "delete all the Zomato mails in my Gmail app": Gmail is in your Chrome, done the fast way there
        if not online and kind == "web" and not is_online():
            return ("[sympathetic] That one needs a website, and there's no internet right now. I can still do things in "
                    "your apps, files and settings."), "agent:offline"
        if online:
            self.agent = {"web": self.web_agent, "build": self.builder}.get(kind, self.desk_agent)
        else:
            self.agent, kind = self.local_agent, "offline"
        self.agent.start(task)
        RECENT_TASKS.append((time.time(), {"web": "in their Chrome", "build": "building", "offline": "on the laptop, offline"
                                           }.get(kind, "on the desktop"), task))
        if kind == "build":
            return "[excited] Ooh, I love this idea! I'll plan it, build it and test it, and keep you posted.", "agent:build"
        if kind == "offline":
            return "[happy] On it, with my offline brain. I'll tell you when it's done.", "agent:offline-task"
        if kind == "web" and fastjobs.read_job(task):
            return "[calm] Checking your Gmail.", "agent:web"  # the mails follow in a few seconds
        import chatsend
        job = chatsend.send_job(task) if kind in ("desk", "offline") else None
        if job and "refuse" not in job:
            return "[happy] Sending it on WhatsApp.", f"agent:{kind}"  # "Sent ..." follows in a few seconds
        return "[happy] On it! I'll tell you when it's done.", f"agent:{kind}"

    def _app_or_web(self, task, kind):
        """Like a person: a task in WhatsApp, Instagram, Spotify... uses the app if this PC has it, else its website.
        If you said 'browser' or 'website', that wins."""
        if kind == "build":
            return task, kind
        m = SERVICE_IN_TASK.search(task)
        if not m:
            return task, kind
        name = m.group(1)
        if IN_BROWSER.search(task):
            return task, "web"
        if WINDOW_JOB.match(task):
            return task, "desk"  # its window (close, minimise...), not something inside it
        app = apps.find(name, self.app_list, 70)
        if app:
            log("task uses the installed app", app["name"])
            return task + (f" (Do it in the {app['name']} app on this PC, not its website: open_app opens it, or brings it "
                           f"to the front if it's already open.)"), "desk"
        log("app not installed, using the website", name)
        return task + f" ({name.title()} isn't installed on this PC: use its website in Chrome.)", "web"

    def _open_now(self, name):
        """Open an app (Windows search, in front) or a website (Chrome, Google, top result)."""
        name = re.sub(r"^(the|my)\s+", "", name, flags=re.I).strip(" .")
        opened = apps.open_app(name, self.app_list)
        if opened:
            return f"Opening {opened}.", f"open:{opened}"
        if not is_online():
            return NO_NET_SITE.format(name), f"site-offline:{name}"
        title = open_site(name)
        return (f"Opening {name}." if title else f"Here's what Google found for {name}."), f"site:{name}"

    def _busy_agent(self):
        """The agent whose task is running now (or None). A task that has already told you its result is finished, even
        while it's still saying it: what you say next is a new request, not a change to that task."""
        done = getattr(self, "done_thread", None)
        return next((a for a in (getattr(self, "web_agent", None), getattr(self, "desk_agent", None),
                                 getattr(self, "builder", None), getattr(self, "local_agent", None))
                     if a is not None and a.busy and (done is None or getattr(a, "thread", None) is not done)), None)

    def _online_now(self):
        return settings().get("mode", "auto") != "offline" and gemini_available() and is_online()

    def _work_queue(self):
        """Start tasks you asked for while Pluto was busy, one after another."""
        while not self.quit.wait(2):
            if self.queue and not self._busy_agent():
                q = self.queue.pop(0)
                if time.time() - q["t"] > QUEUE_TTL:
                    log("dropped a task that waited too long", q["task"][:200])
                    continue
                log("starting the next task in line", q["task"][:200])
                try:
                    reply, action = self._launch(q["task"], q["kind"], self._online_now())
                    if not self._busy_agent():  # it couldn't start (e.g. it needs the internet): say why
                        self.notify(reply)
                except Exception as e:  # one task that can't start mustn't stop the ones after it
                    log("a waiting task couldn't start", repr(e)[:200])
                    self.notify("[sympathetic] " + self.agent_mod.friendly(""))

    def _look(self, question, online):
        """Pluto looks at your screen and answers about it: Gemini, or the offline model (it can see images too)."""
        import desktop
        if desktop.screen_locked():
            return "[calm] Your laptop's locked, so all I can see is the lock screen. Unlock it and ask me again.", "screen:locked"
        ans = self.desktop.describe(question) if online else None
        return (ans, "screen:gemini") if ans else (describe_offline(self.desktop, question), "screen:offline")

    def _thinking_aloud(self, turn, lines=THINKING):
        """The answer is taking a moment: say so, like a person would (not kept in the history)."""
        if self.turn == turn and not self.mouth.playing and not micguard.users():
            self.say(random.choice(lines), record=False)

    def run_command(self, text, quiet=False, addressed=True):
        """quiet=True: typed in Pluto Control, so the reply is shown, not spoken. addressed=False: heard mid-conversation
        without "Hey Pluto", so the brain may judge it was talk nearby (a film, other people) and leave it unanswered."""
        if not text.strip():
            return
        self.event("you", text, "typed" if quiet else "voice")
        if self.pending:  # the agent asked a question: this is the answer
            log("answer to agent:", text)
            self.pending["answer"] = text
            self.pending["event"].set()
            self.ui.show("thinking", "Got it")
            return
        with self.ev_lock:
            self.turn += 1
            turn = self.turn
        t = re.sub(r"\s+", " ", FILLER.sub("", re.sub(r"[^\w\s']", " ", text.lower()))).strip()
        if DISMISS.match(t):
            log(f"heard: {text}", "dismissed")
            self.end_convo(random.choice(BYES) if self.agent is None or not self.agent.busy
                           else "[warm] Okay. I'll keep working and tell you when it's done.")
            return
        if self.agent and re.search(r"\b(stop|cancel|abort)\b.*\b(task|build|building)\b", t):
            (self._busy_agent() or self.agent).stop()
            self.queue.clear()
            log(f"heard: {text}", "agent stop")
            self.say("[calm] Okay, stopping the task.")
            self.ui.show("listening")
            return
        media = time.time() - self.media_at < 5  # a video or music was playing when you spoke
        stopped, m = None, STOP_AND.match(t)
        if m and self._busy_agent():  # "just stop and close this WhatsApp window": stop the task, then do the rest at once
            stopped = self._busy_agent()
            stopped.stop()
            self.queue.clear()
            log(f"heard: {text}", "agent stop, then:", m.group(1))
            text = t = m.group(1)
        self.ui.show("thinking", text)
        busy = None if stopped else self._busy_agent()
        # Instant commands (volume, windows, tabs, brightness, Wi-Fi...): done at once, no AI, no internet. While a task
        # is using the screen, ones that would get in its way are left to the brain (unless you name the window or say "now").
        fast = (self.timers.handle(text) if self.timers else None) or \
            quick.handle(text, self.app_list, busy=bool(busy), log=log)  # a timer or reminder; then the instant ones
        parts = None if (fast or busy) else instant_parts(text, self.app_list)
        if parts:  # "minimize Spotify and open Claude": each part at once, in order (no agent, no waiting)
            done = [quick.handle(p, self.app_list, log=log) or handle(p, self.app_list) for p in parts]
            fast = (" ".join(voice.clean(r[0]) for r in done if r and r[0]) or "[warm] Done.",
                    "quick:" + "+".join(r[1] for r in done if r))
        if stopped and not fast and getattr(stopped, "thread", None):
            stopped.thread.join(3)  # let the stopped task finish its last step, so the rest isn't queued behind it
        online = self._online_now()
        # While a task runs, the brain hears everything (it knows the task's progress): questions about it, changes to it
        # ("don't close Claude"), or a new job for afterwards. Keyword shortcuts would miss all of that.
        kind = None if (busy or fast) else task_kind(t)
        filler = None
        screen = not fast and bool(SCREEN_Q.search(t)) and not SCREEN_ACTION.match(t)
        # a slow answer gets a natural "Hmm, let me think." (or "Let me take a look."); not for a line that may turn out to
        # be talk nearby (a film), unless it's a request or a question
        if not fast and not quiet and self.mouth and (addressed or screen or kind or commandish(t) or QUESTION_START.match(t)):
            filler = threading.Timer(1.0 if screen else 1.6, self._thinking_aloud, args=(turn, LOOKING if screen else THINKING))
            filler.daemon = True
            filler.start()
        try:
            if fast:
                reply, action = fast
            elif screen:  # "what's on my screen?", "look at this", "check out this video"
                reply, action = self._look(text, online)
                remember(text, reply)
            elif kind and not QUIT.search(t):
                reply, action = self._start_task(text, kind, online)
            else:
                reply, action = handle(text, self.app_list)
                if NOT_FOR_ME.search(reply or ""):  # the brain judged it talk nearby (a film, TV, other people)
                    if not quiet and not addressed and not re.search(rf"\b{PLUTO}\b", text.lower()):
                        self._background(text, "the brain heard it wasn't for Pluto")
                        self.history.unsay(text)
                        return
                    reply = NOT_FOR_ME.sub(" ", reply).strip() or random.choice(SORRY)  # you spoke to Pluto: ask again
                spoken = not quiet
                for fact in REMEMBER.findall(reply or ""):  # "remember that my sister's name is Anu"
                    if spoken and not ASK_REMEMBER.search(t):
                        log("not remembered (you didn't ask Pluto to remember it)", fact[:80])
                        continue
                    log("remembered" if remember_fact(fact) else "not remembered (private, or the memory file was busy)", fact[:80])
                for what in FORGET.findall(reply or ""):
                    if spoken and not ASK_FORGET.search(t):
                        log("not forgotten (you didn't ask Pluto to forget it)", what[:80])
                        continue
                    forget_fact(what)
                    log("forgot", what[:80])
                if REMEMBER.search(reply or "") or FORGET.search(reply or ""):
                    reply = FORGET.sub(" ", REMEMBER.sub(" ", reply)).strip()
                    if not re.search(r"[A-Za-z]", voice.clean(DIRECTIVES.sub(" ", reply))):
                        reply = (reply + " [warm] Got it, I'll remember that.").strip()
                look = LOOK.search(reply or "")
                m = DO.search(reply or "")
                opener = OPEN.search(reply or "")
                guide, stop = GUIDE.search(reply or ""), STOP_TASK.search(reply or "")
                said = DIRECTIVES.sub(" ", reply or "").strip()
                if (guide or stop) and busy:  # about the running task: change it, or stop it
                    if stop:
                        busy.stop()
                        self.queue.clear()  # "stop" means stop: nothing waiting in line starts afterwards either
                        reply, action = (said if re.search(r"[A-Za-z]", voice.clean(said)) else "[calm] Okay, stopping it."), "agent:stop"
                    else:
                        busy.guide(guide.group(1).strip())
                        log("you changed the task:", guide.group(1)[:200])
                        reply, action = (said if re.search(r"[A-Za-z]", voice.clean(said)) else "[warm] Got it."), "agent:guide"
                elif TIMER.search(reply or "") and self.timers:  # a timer / reminder in other words
                    out = self.timers.handle(TIMER.search(reply).group(1))
                    reply, action = out or ("[sympathetic] Sorry, I couldn't set that. Try: set a timer for 10 minutes, "
                                            "or remind me in 20 minutes to call Mom.", "timer:failed")
                elif opener and not m:  # just open an app or a website, at once and on screen
                    reply, action = self._open_now(opener.group(1).strip())
                elif look:  # the brain worked out that this is about something on the screen
                    reply, action = self._look(text, online)  # your own words: the brain's version is often shortened
                    if HISTORY and HISTORY[-1][0] == "model":
                        HISTORY[-1] = ("model", voice.clean(reply))
                elif m:  # the brain worked out that this needs doing, and wrote the full task (with the conversation's context)
                    task = m.group(2).strip() or text
                    which = (m.group(1) or "web").lower()
                    log("brain hands to agent", which, task[:200])
                    reply, action = self._start_task(task, "build" if which == "build" else "desk" if which.startswith("desk") else "web", online)
                elif action.startswith("brain") and OPENING.search(voice.clean(reply)[:120]):
                    reply, action = self._open_now(OPENING.search(voice.clean(reply)[:120]).group(1))
                elif action.startswith("brain") and PROMISE.search(voice.clean(reply)[:120]) and not busy and \
                        (commandish(t) or task_kind(t)):  # 8 Dec: "That's not the right answer." (a film) became a task
                    log("brain promised but didn't act: doing it", text[:200])
                    reply, action = self._start_task(text, "web" if WEB_WORDS.search(t) else "desk", online)
                elif action.startswith("brain") and REFUSED.search(voice.clean(reply)[:200]) and not busy and \
                        (task_kind(t) or ACTION_ASK.match(t)):
                    log("brain said it can't, but it can: doing it", text[:200])  # "Delete all the emails related to Zomato"
                    reply, action = self._start_task(text, "web" if WEB_WORDS.search(t) else "desk", online)
        finally:
            if filler:
                filler.cancel()
        if not quiet:
            self.bg_streak = 0  # something Pluto answered: the room isn't just background talk
        if turn != self.turn and action != "QUIT":  # you've already said something new: this answer is out of date
            log(f"heard: {text}", action, "(not said: you had moved on)")
            return
        plain = voice.clean(reply)
        log(f"heard: {text}", action, plain)
        if action.split(":")[0] in ("open", "close", "site", "google", "youtube", "time", "date", "mode", "agent", "quick",
                                    "timer"):
            remember(text, plain)  # quick actions join the conversation too: "open WhatsApp", then "open STME group"
        if reply:
            self.ui.show("speaking", plain)
        if quiet:
            self.event("pluto", plain, "typed")
        else:
            self.say(reply)
        if action == "QUIT":
            self.convo = False
            self.ui.hide(after=1.0)
        elif self.convo and media and not quiet and self.pending is None and not plain.rstrip().endswith("?"):
            # A video or music is playing: don't keep answering it. A follow-up still works for a few seconds, then it's
            # "Hey Pluto" again. (In a quiet room the conversation stays open until you say bye or 30 s pass in silence.)
            self.convo, self.deadline = False, time.time() + 6
            log("a video or music is playing: back to 'Hey Pluto' after this answer")
            self.ui.show("listening")
        elif self.convo:
            self.ui.show("listening")  # stay on screen until you say bye or press the hotkey
        else:
            self.ui.hide(after=1.2)
        if action == "QUIT":
            self.quit.set()
            ctypes.windll.user32.PostThreadMessageW(self.main_thread, 0x0012, 0, 0)  # WM_QUIT

    # ---- hotkeys (main thread) ----
    def run(self):
        user32 = ctypes.windll.user32
        self.main_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        NOREPEAT, SHIFT, CTRL, ALT = 0x4000, 0x4, 0x2, 0x1
        for name, mods, key in HOTKEYS:
            if user32.RegisterHotKey(None, 1, mods | NOREPEAT, key):
                self.hotkey = name
                break
        else:
            self.hotkey = "(no free hotkey)"
        log("talk hotkey", self.hotkey)
        user32.RegisterHotKey(None, 2, CTRL | ALT | SHIFT | NOREPEAT, 0x51)  # emergency stop
        threading.Thread(target=self._guarded_listen, daemon=True).start()
        msg = wt.MSG()
        try:
            while not self.quit.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    if msg.wParam == 1 and self.ready.is_set():
                        if self.mouth.playing or self.speaking_until > time.time():
                            self.interrupt()  # stop talking and listen
                        elif self.convo and not self.pending:
                            log("dismissed with hotkey")
                            threading.Thread(target=self.end_convo, args=("",), daemon=True).start()
                        else:
                            self.wake_now.set()
                    elif msg.wParam == 2:
                        log("emergency stop (Ctrl+Alt+Shift+Q)")
                        self.quit.set()
        finally:
            user32.UnregisterHotKey(None, 1)
            user32.UnregisterHotKey(None, 2)
            log("stopped")

    def _guarded_listen(self):
        try:
            self.listen_forever()
        except Exception as e:  # crash -> exit with an error code so the supervisor restarts us
            log("crash", repr(e))
            os._exit(3)


def crash_note(kind, exc_type, exc, tb, where=""):
    """One log line for an error nothing else caught: Pluto runs without a console, so it would vanish without a trace.
    File names only (no folders, so no user name), the last few steps, newest first."""
    import traceback
    try:
        frames = traceback.extract_tb(tb)[-4:]
        at = " <- ".join(f"{os.path.basename(fr.filename)}:{fr.lineno} {fr.name}" for fr in reversed(frames))
        log(kind, where or "-", f"{getattr(exc_type, '__name__', exc_type)}: {str(exc)[:200]}", at or "-")
    except Exception:  # noqa: BLE001  (the log itself failing: nothing more to do)
        pass


def install_crash_log():
    """Errors that end a background job (or Pluto itself) go in Pluto's log, so they show up in a problem report."""
    def on_thread(args):
        if args.exc_type is not SystemExit:
            crash_note("a background job failed", args.exc_type, args.exc_value, args.exc_traceback,
                       getattr(args.thread, "name", ""))
    threading.excepthook = on_thread
    before = sys.excepthook

    def on_main(t, v, tb):
        if not issubclass(t, KeyboardInterrupt):
            crash_note("Pluto stopped on an error", t, v, tb)
        before(t, v, tb)
    sys.excepthook = on_main


_locks = []  # held until this program ends


def only_one(port):
    """Is this the only one running? A local port is the lock. If Windows keeps that port for itself (Hyper-V, WSL and
    Docker reserve blocks of ports, different ones after each restart), binding it fails although no Pluto is on, and
    Pluto would never start: then a named lock does it instead."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        _locks.append(s)
        return True
    except OSError as e:
        s.close()
        if getattr(e, "winerror", None) != 10013:  # in use: another Pluto has it
            return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype, k32.CreateMutexW.argtypes = wt.HANDLE, [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    handle = k32.CreateMutexW(None, False, f"Local\\Pluto-{port}")
    if not handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    _locks.append(handle)
    return True


def supervise(args):
    """Keep Pluto running: restart after a crash, stop only when Pluto exits normally (terminate)."""
    if not only_one(47812):  # Pluto is already on (started again from its shortcut): say so, rather than nothing at all
        voice.toast(f"{NAME} is already on", f"Say 'Hey {NAME}', or open {NAME} Control to type to it.")
        return
    exe, quick_fails = sys.executable, 0
    while True:
        began = time.time()
        code = subprocess.call([exe, os.path.abspath(__file__), *args], creationflags=NOWIN)
        if code in (0, 4):  # 0 = terminated by you, 4 = already running
            break
        # A crash soon after starting, again and again (a model that won't load): wait longer each time, up to 5 minutes,
        # so a broken start doesn't load the models over and over. One that ran a while restarts in 5 s, as before.
        quick_fails = quick_fails + 1 if time.time() - began < 180 else 0
        wait = min(300, 5 * 3 ** max(0, quick_fails - 1))
        log(f"restarting after exit code {code}" + (f" (in {wait} s)" if wait > 5 else ""))
        time.sleep(wait)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", help="run one command without the microphone (for testing)")
    ap.add_argument("--delay", type=float, default=0, help="seconds to wait before loading (Windows start-up)")
    ap.add_argument("--supervise", action="store_true", help="restart Pluto automatically if it crashes")
    a = ap.parse_args()
    if a.text:
        reply, action = handle(a.text, apps.load())
        print(f"action: {action}\nreply: {reply}")
        return
    if a.supervise:
        supervise(["--delay", str(a.delay)] if a.delay else [])
        return
    if not only_one(47811):  # only one Pluto at a time
        sys.exit(4)
    log("starting")
    install_crash_log()
    Pluto(delay=a.delay).run()
    sys.exit(0)


if __name__ == "__main__":
    main()
