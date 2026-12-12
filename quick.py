"""Instant commands: things Pluto does at once, with no AI and no internet (usually in well under a second).

Windows (close / minimise / maximise / switch to), browser tabs, volume, media keys, brightness, battery, lock,
screenshots, scrolling, Settings pages and folders, Wi-Fi and Bluetooth switches, typing and key presses.

parse() only reads the words (no side effects, easy to test); run() does it. Anything with 'and' / 'then' in it,
or anything not recognised, goes to Pluto's brain as before.
"""
import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import time

import desktop

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NUMS = {"zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
        "eighty": 80, "ninety": 90, "hundred": 100, "one hundred": 100, "full": 100, "max": 100, "maximum": 100, "half": 50,
        "five": 5, "fifteen": 15, "twenty five": 25, "seventy five": 75}
NUM = r"(\d{1,3}|" + "|".join(sorted(NUMS, key=len, reverse=True)) + r")"
BROWSERS = re.compile(r"chrome|edge|brave|firefox|opera|vivaldi|arc\b", re.I)
SETTINGS = {"wifi": "network-wifi", "wi fi": "network-wifi", "wireless": "network-wifi", "bluetooth": "bluetooth",
            "display": "display", "screen": "display", "sound": "sound", "audio": "sound", "battery": "batterysaver",
            "power": "powersleep", "network": "network-status", "internet": "network-status", "windows update": "windowsupdate",
            "update": "windowsupdate", "updates": "windowsupdate", "apps": "appsfeatures", "storage": "storagesense",
            "notification": "notifications", "notifications": "notifications", "privacy": "privacy", "camera": "privacy-webcam",
            "microphone": "privacy-microphone", "mouse": "mousetouchpad", "touchpad": "devices-touchpad", "keyboard": "typing",
            "language": "regionlanguage", "time": "dateandtime", "date and time": "dateandtime", "account": "yourinfo",
            "accounts": "yourinfo", "personalization": "personalization", "personalisation": "personalization",
            "wallpaper": "personalization-background", "background": "personalization-background", "theme": "themes",
            "themes": "themes", "night light": "nightlight", "default apps": "defaultapps", "printer": "printers",
            "printers": "printers", "airplane mode": "network-airplanemode", "hotspot": "network-mobilehotspot", "vpn": "network-vpn"}
FOLDERS = {"downloads": "Downloads", "download": "Downloads", "documents": "Personal", "document": "Personal",
           "pictures": "My Pictures", "desktop": "Desktop", "music": "My Music", "videos": "My Video", "video": "My Video"}
KEYNAMES = {"control": "ctrl", "windows": "win", "escape": "esc", "page up": "pageup", "page down": "pagedown",
            "back space": "backspace", "return": "enter", "spacebar": "space", "space bar": "space"}
SHORTCUTS = {"undo": "ctrl+z", "undo that": "ctrl+z", "redo": "ctrl+y", "copy": "ctrl+c", "copy this": "ctrl+c",
             "copy it": "ctrl+c", "paste": "ctrl+v", "paste it": "ctrl+v", "paste that": "ctrl+v", "select all": "ctrl+a",
             "save": "ctrl+s", "save it": "ctrl+s", "save this": "ctrl+s", "save the file": "ctrl+s", "full screen": "f11",
             "go full screen": "f11", "exit full screen": "f11", "fullscreen": "f11", "go fullscreen": "f11",
             "exit fullscreen": "f11", "leave full screen": "f11", "zoom in": "ctrl+=", "zoom out": "ctrl+-",
             "reset zoom": "ctrl+0", "reset the zoom": "ctrl+0", "page down": "pagedown", "page up": "pageup"}
# Settings switches Pluto can flip like a person does: (Settings page, the switch's name as Windows shows it)
SWITCHES = {"wifi": ("network-wifi", "Wi-Fi"), "bluetooth": ("bluetooth", "Bluetooth"),
            "airplane": ("network-airplanemode", "Airplane mode"), "nightlight": ("display", "Night light")}
SWITCH_OF = {"wifi": "wifi", "wi fi": "wifi", "internet": "wifi", "bluetooth": "bluetooth", "airplane mode": "airplane",
             "aeroplane mode": "airplane", "flight mode": "airplane", "night light": "nightlight", "night mode": "nightlight",
             "blue light filter": "nightlight"}
PRIVATE = re.compile(r"pass ?(word|code)|\botp\b|\bpin\b|cvv|card (number|no)|aadh?aar|\bpan\b", re.I)

THIS = r"(?:(?:this|that|the|my|current|currently|active|open|opened|top|front|focused|foreground|selected)\s+)*"
NOUN = r"(?:window|app|application|program|screen|one|thing|page)(?: (?:window|app|application|program|screen))?"
WHERE = r"(?: (?:on|from|in) (?:my|the|your|this) (?:screen|laptop|desktop|computer|pc)| in front| on top| at the front)?"
# A name made only of these words means the window in front, never a window whose title happens to contain them
FRONTISH = {"this", "that", "the", "my", "current", "currently", "active", "open", "opened", "top", "front", "focused",
            "foreground", "selected", "window", "app", "application", "program", "screen", "one", "thing", "page", "in", "on"}
OPS = {"close": "close", "quit": "close", "exit": "close", "shut": "close", "minimize": "minimize", "minimise": "minimize",
       "hide": "minimize", "maximize": "maximize", "maximise": "maximize", "restore": "restore", "unminimize": "restore"}
OP = r"(close|quit|exit|shut|minimi[sz]e|hide|maximi[sz]e|restore|unminimi[sz]e)"
NOT_NAMES = re.compile(r"^(it|this|that|all|everything|every\w*|tabs?|the tabs?|other|others|them|both|window|windows|app|apps|"
                       r"down|up|off|on|door|eyes?|mouth|you|yourself)$|^(?:down|up|off|on|your)\b|\btabs?\b|\bothers?\b|\ball\b|"
                       r"\bevery|\bpluto\b", re.I)


def _num(s):
    s = s.strip()
    return int(s) if s.isdigit() else NUMS.get(s)


def clean(text):
    """'Hey Pluto, could you please minimise this window for me.' -> 'minimise this window'"""
    t = re.sub(r"[^\w\s'%+-]", " ", text.lower().replace("wi-fi", "wifi"))
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:(?:hey|hi|okay|ok|pluto|please|can you|could you|would you|will you|just|now|go ahead and|i want you to|"
               r"i want to|can i|kindly|to)\s+)+", "", t)  # "to": Whisper's "Hey Pluto to turn off..."
    t = re.sub(r"(?:\s+(?:please|for me|now|right now|quickly|real quick|thanks|thank you|pluto|immediately|asap))+$", "", t)
    return t.strip()


ASKS = re.compile(r"\b(open|send|type|write|search|find|play|click|go to|call|message|delete|remove|buy|pay|install|download|"
                  r"post|reply|turn|switch|set|start|run|book|order|close|quit|minimi[sz]e|maximi[sz]e|hide|restore|and|then|also)\b", re.I)


# Words before a command that make it something else: "don't just close it", "why did you just close it?", "when I'm done, lock it"
NOT_NOW = re.compile(r"\b(?:\w+n['’]?t|never|not|if|when|whenever|once|after|before|until|till|unless|later|tomorrow|tonight|next time|as soon as|"
                     r"every time|in case|did|should|have|has|had|was|were|is it|are you|am i|why|what|how|he|she|they|says?|said|told)\b", re.I)


# "type hello in Notepad": where to type it, not words to type (11 Dec: it typed "hello in Notepad" into whatever was in front)
TYPE_WHERE = re.compile(r"\b(?:in|into|on|inside)(?: to)? (?:the |my |a |an |this |that |google |microsoft |new )*(?:notepad|notes?|sticky notes|word|excel|powerpoint|"
                        r"chrome|edge|browser|google|youtube|gmail|vs ?code|spotify|discord|telegram|whatsapp|slack|teams|paint|calculator|terminal|"
                        r"(?:\w+ )?(?:box|field|bar|window|document|doc|docs|file|page|chat|cell|form|editor|sheet))$")


def parse(text):
    """The command's meaning as (what, details), or None if this isn't an instant command. Does nothing itself.
    'No, just leave it wherever it is, just minimise this WhatsApp window right now': the command at the end counts, when
    the words before it don't ask for anything else."""
    p = _parse(clean(text), text)
    if p is not None:
        return p
    parts = [x for x in re.split(r"[,.;!?]+|\bjust\b", text) if x.strip()]
    before = " ".join(parts[:-1])
    if len(parts) < 2 or ASKS.search(before) or NOT_NOW.search(before):
        return None
    return _parse(clean(parts[-1]), parts[-1])


def _parse(t, text):
    m = CLOSE_ALL.fullmatch(t or "")  # (before the "and" rule: "everything except Claude and Spotify")
    if m and not re.search(r"\btabs?\b", t) and (m.group("keep") or re.search(r"\b(?:other|windows?|apps?|applications?|programs?)\b", t)):
        keep = m.group("keep") or ("" if not re.search(r"\bother\b", t) else "this")  # (a bare "close everything" is for the brain)
        return "closeall", [re.sub(r"^keep(?:ing)? ", "", k.strip()) for k in re.split(r",| and | or ", keep) if k.strip()][:4]
    if not t or len(t.split()) > 12 or re.search(r"\b(and|then|after that|also|but)\b", t):
        return None
    if t in SHORTCUTS:  # "save", "undo", "exit full screen"
        return "keys", (SHORTCUTS[t], "")
    # windows: the one you're looking at
    m = re.fullmatch(rf"{OP} (?:it|this|that|{THIS}{NOUN}){WHERE}", t)
    if m and not re.fullmatch(r"(?:close|exit) (?:this |the |that |my |current )*page", t):
        return "window", (_op(m.group(1)), "")
    # browser tabs and pages ("close this page" is its tab, not all of Chrome)
    if re.fullmatch(r"close (?:this |the |that |current |active |open )*tab|(?:close|exit) (?:this |the |that |my |current )*(?:web ?)?page", t):
        return "tab", "ctrl+w"
    if re.fullmatch(r"(?:open )?(?:a )?new tab", t):
        return "tab", "ctrl+t"
    if re.fullmatch(r"(?:reopen|restore|bring back|undo close) (?:the |my )?(?:last |closed |last closed |recently closed )*tab", t):
        return "tab", "ctrl+shift+t"
    if re.fullmatch(r"(?:go to (?:the )?)?next tab|switch tabs?", t):
        return "tab", "ctrl+tab"
    if re.fullmatch(r"(?:go to (?:the )?)?(?:previous|last) tab", t):
        return "tab", "ctrl+shift+tab"
    # every tab of the browser (8 Dec: done tab by tab, it took 2.5 minutes): its windows close, like clicking their X
    if re.fullmatch(r"close (?:all|every)(?: of)?(?: the| my)?(?: (?:existing|open|opened|current|browser|chrome|google chrome))* "
                    r"tabs?(?: (?:in|on|of) (?:the |my )?(?:browser|chrome|google chrome))?", t):
        return "tabs", ("close all", "")
    m = re.fullmatch(r"(?:switch|go|go back|jump|take me|bring me) to (?:the |my )?(.{2,40}?) tab", t)
    if m and not re.fullmatch(r"(?:next|previous|last|new|other|first|that|this|another|same|right|left)", m.group(1)):
        return "tabs", ("find", m.group(1))  # Chrome's own tab search (Ctrl+Shift+A), then Enter
    if re.fullmatch(r"go back(?: a page| to (?:the )?(?:last|previous) page)?|(?:previous|last) page", t):
        return "page", "alt+left"
    if re.fullmatch(r"go forward(?: a page)?|next page", t):
        return "page", "alt+right"
    if re.fullmatch(r"(?:refresh|reload)(?: (?:this|the) (?:page|tab|site|website))?", t):
        return "page", "f5"
    # the desktop
    if re.fullmatch(r"(?:show|go to|take me to|show me) (?:the |my )?desktop", t):
        return "keys", ("win+d", "[calm] Here's your desktop.")
    if re.fullmatch(r"(?:minimi[sz]e|hide) (?:all|everything)(?: (?:the |my )?(?:windows|apps|tabs))?(?: on (?:my|the) screen)?", t):
        return "keys", ("win+m", "[calm] Done, everything's minimised.")
    # windows by name: "minimise WhatsApp", "close Spotify"
    m = re.fullmatch(rf"{OP} {THIS}([a-z0-9][\w .'+-]{{0,30}}?)(?: app| application| window| program)?{WHERE}", t)
    if m and not NOT_NAMES.search(m.group(2)):
        name = m.group(2).strip()
        return "window", (_op(m.group(1)), "" if set(name.split()) <= FRONTISH else name)
    # sound
    m = re.fullmatch(rf"(?:set |turn |change |put )?(?:the )?(?:volume|sound) (?:to |at )?{NUM}(?: ?%| percent)?", t) or \
        re.fullmatch(rf"(?:set|turn|change|put) (?:the )?(?:volume|sound) (?:up |down )?(?:to |at ){NUM}(?: ?%| percent)?", t)
    if m:
        return "volume", ("set", _num(m.group(1)))
    if re.fullmatch(r"(?:turn |crank )?(?:the )?(?:volume|sound) up(?: a (?:bit|little|lot))?|(?:turn|crank) (?:it|the volume|the sound) up"
                    r"(?: a (?:bit|little|lot))?|(?:increase|raise) (?:the )?(?:volume|sound)|(?:make it )?louder|volume up", t):
        return "volume", ("up", 20 if "lot" in t else 10)
    if re.fullmatch(r"(?:turn )?(?:the )?(?:volume|sound) down(?: a (?:bit|little|lot))?|turn (?:it|the volume|the sound) down"
                    r"(?: a (?:bit|little|lot))?|(?:decrease|lower|reduce) (?:the )?(?:volume|sound)|(?:make it )?(?:quieter|softer)|volume down", t):
        return "volume", ("down", 20 if "lot" in t else 10)
    if re.fullmatch(r"mute(?: (?:the |my )?(?:volume|sound|audio|laptop|pc|computer|speakers?|it|everything))?", t):
        return "volume", ("mute", None)
    if re.fullmatch(r"unmute(?: (?:the |my )?(?:volume|sound|audio|laptop|pc|computer|speakers?|it))?|turn (?:the )?sound (?:back )?on", t):
        return "volume", ("unmute", None)
    if re.fullmatch(r"what(?:'s| is) (?:the |my )?volume(?: level| at)?|how loud is it", t):
        return "volume", ("get", None)
    # the microphone
    m = re.fullmatch(r"(mute|unmute|turn off|turn on|switch off|switch on) (?:the |my |your )?(?:mic|microphone)|"
                     r"turn (?:the |my |your )?(?:mic|microphone) (off|on)", t)
    if m:
        return "mic", "unmute" if (m.group(1) or m.group(2)) in ("unmute", "turn on", "switch on", "on") else "mute"
    if re.fullmatch(r"(?:is|are) (?:the |my |your )?(?:mic|microphone) (?:muted|on|off|working)|"
                    r"(?:can you )?(?:still )?hear me(?: now)?", t):
        return "mic", "get"
    # music and videos
    if re.fullmatch(r"pause(?: (?:the |this |my )?(?:music|song|video|movie|playback|media|it|that))?", t):
        return "media", "playpause"
    if re.fullmatch(r"(?:resume|unpause)(?: (?:the |my )?(?:music|song|video|movie|playback|media|it))?|play (?:it|that)(?: again)?", t):
        return "media", "playpause"
    if re.fullmatch(r"(?:next|skip)(?: (?:this|the))? (?:song|track|video)|play (?:the )?next (?:song|track|video)", t):
        return "media", "nexttrack"
    if re.fullmatch(r"(?:previous|last|go back a) (?:song|track)|play (?:the )?previous (?:song|track)", t):
        return "media", "prevtrack"
    # screen brightness
    m = re.fullmatch(rf"(?:set |turn |change |put )?(?:the )?(?:screen )?brightness (?:to |at )?{NUM}(?: ?%| percent)?", t)
    if m:
        return "brightness", ("set", _num(m.group(1)))
    if re.fullmatch(r"(?:increase|raise|turn up|brighten|bump up)(?: the)?(?: screen)? brightness|brightness up|(?:make (?:the |my )?screen )?"
                    r"brighter|brighten (?:the |my )?screen|turn (?:the )?brightness up", t):
        return "brightness", ("up", 20)
    if re.fullmatch(r"(?:decrease|lower|reduce|turn down|dim)(?: the)?(?: screen)? brightness|brightness down|(?:make (?:the |my )?screen )?"
                    r"(?:darker|dimmer)|dim (?:the |my )?screen|turn (?:the )?brightness down", t):
        return "brightness", ("down", 20)
    # battery
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:my |the )?battery(?: level| percentage| percent| status| life)?(?: now)?|how much (?:battery|charge)"
                    r"(?: do i have| is left| left| have i got| is there)?|(?:is|am) (?:my |the )?(?:laptop|pc|battery|i) charging|"
                    r"(?:check|tell me|show me) (?:my |the )?battery(?: level| percentage)?|how(?:'s| is) (?:my |the )?battery", t):
        return "battery", None
    # lock, screenshot, scroll
    if re.fullmatch(r"lock (?:my |the |this )?(?:laptop|pc|computer|screen|system|device)", t):
        return "lock", None
    if re.fullmatch(r"(?:take|grab|capture) (?:a |the )?screen ?shot(?: of (?:my |the |this )?(?:screen|window|page))?|screen ?shot(?: this| my screen)?", t):
        return "screenshot", None
    m = re.fullmatch(r"scroll (up|down)(?: (a bit|a little|more|a lot|to the (?:top|bottom)))?", t)
    if m:
        return "scroll", (m.group(1), m.group(2) or "")
    m = re.fullmatch(r"(?:scroll|go|jump|take me|move) (?:back |all the way )?(?:up |down )?to the (top|bottom)"
                     r"(?: of (?:the |this )?(?:page|chat|document|list))?", t)
    if m:  # "go to the top of the page"
        return "scroll", ("up" if m.group(1) == "top" else "down", "to the " + m.group(1))
    # Wi-Fi, Bluetooth, airplane mode and night light switches
    sw = r"(wifi|wi fi|bluetooth|internet|airplane mode|aeroplane mode|flight mode|night light|night mode|blue light filter)"
    m = re.fullmatch(rf"(?:turn|switch|put) (on|off) (?:the |my )?{sw}|(?:turn|switch|put) (?:the |my )?{sw} (on|off)|"
                     rf"(enable|disable|activate|deactivate) (?:the |my )?{sw}|(connect|disconnect) (?:to |from )?(?:the |my )?(internet|wifi)", t)
    if m:
        g = [x for x in m.groups() if x]
        state = g[0] if g[0] in ("on", "off") else g[1] if g[1] in ("on", "off") else \
            "on" if g[0] in ("enable", "connect", "activate") else "off"
        name = next(x for x in g if x not in ("on", "off", "enable", "disable", "activate", "deactivate", "connect", "disconnect"))
        return "radio", (SWITCH_OF[name], state)
    m = re.fullmatch(r"(?:turn|switch|put) (on|off) (?:the )?(dark|light) (?:mode|theme)|(?:turn|switch|put) (?:the )?(dark|light) (?:mode|theme) "
                     r"(on|off)|(?:switch|change|go|set it) (?:to|back to) (dark|light) (?:mode|theme)|(enable|disable) (dark|light) (?:mode|theme)|"
                     r"(?:use|make it) (dark|light) (?:mode|theme)", t)
    if m:
        g = [x for x in m.groups() if x]
        which = next(x for x in g if x in ("dark", "light"))
        off = any(x in ("off", "disable") for x in g)
        return "theme", ("light" if (which == "dark") == off else "dark")
    # Settings pages and folders
    m = re.fullmatch(r"(?:open|show|go to|take me to)(?: the| my)? (.+?) settings?(?: page)?|(?:open|show)(?: the| my)? settings (?:for|of) (?:the |my )?(.+)", t)
    if m:
        page = SETTINGS.get((m.group(1) or m.group(2) or "").strip())
        if page:
            return "settings", page
    m = re.fullmatch(r"(?:open|show|go to)(?: the| my)? (bluetooth|wifi|wi fi|night light|airplane mode|hotspot)", t)
    if m:
        return "settings", SETTINGS[m.group(1)]
    m = re.fullmatch(r"(?:open|show|go to)(?: the| my)? (downloads?|documents?|pictures|desktop|music|videos?)(?: folder)?", t)
    if m and not (m.group(1) == "desktop" and not t.endswith("folder")):
        return "folder", FOLDERS[m.group(1)]
    # an app that's already open: "switch to Chrome", "bring up WhatsApp"
    m = re.fullmatch(r"(?:switch to|switch over to|go back to|bring up|bring back|focus on|jump to) (?:the |my )?"
                     r"([a-z0-9][\w .'+-]{0,30}?)(?: app| window)?", t)
    if m and not NOT_NAMES.search(m.group(1)):
        return "front", m.group(1).strip()
    # typing and keys
    m = re.fullmatch(r"(?:press|hit|tap) (?:the )?((?:(?:ctrl|control|alt|shift|win|windows) (?:plus )?)*(?:enter|return|escape|esc|tab|space|"
                     r"spacebar|space bar|backspace|back space|delete|up|down|left|right|home|end|page up|page down|f\d{1,2}|win|windows|"
                     r"[a-z0-9]))(?: key| button)?", t)
    if m:
        keys = m.group(1).replace(" plus ", " ")
        for a, b in KEYNAMES.items():
            keys = re.sub(rf"\b{a}\b", b, keys)
        words = keys.split()
        mods = [w for w in words[:-1] if w in ("ctrl", "alt", "shift", "win")]
        return "keys", ("+".join(mods + [words[-1]]), "")
    if t.startswith("type ") and not TYPE_WHERE.search(t) and not re.search(r"\b(message|email|mail|reply|to \w+ on|in whatsapp|in telegram)\b", t) \
            and not PRIVATE.search(t):
        m = re.search(r"\btype\s+(?:in\s+|out\s+)?(.+)$", text.strip(), re.I)
        # "type my name", "type the address", "type something nice": a description of the words, not the words themselves
        if m and m.group(1).strip(" .") and not re.match(r"(?:my|his|her|their|our|your|the|a|an|some|something|what|about|it|this|that)\b",
                                                          m.group(1).strip().lower()):
            return "type", m.group(1).strip().rstrip(".")
    return None


def _op(word):
    return OPS[word.replace("minimise", "minimize").replace("maximise", "maximize").replace("unminimise", "unminimize")]


# Things that would get in the way of a task that's running (Pluto's hands are busy with the screen)
SCREEN_USERS = {"window", "tab", "tabs", "page", "keys", "front", "scroll", "type", "radio", "settings", "folder", "closeall"}
# "Close everything except Claude", "close all the windows on the screen other than Claude", "close all other windows"
# (12 Dec: done by the AI helper with two commands and two questions, in 50 seconds)
CLOSE_ALL = re.compile(r"(?:close|quit|exit|shut)(?: down)? (?:all(?: of)?|every|everything|all other|every other)(?: the| my)?(?: other)?"
                       r"(?: (?:open |opened |running )?(?:windows?|apps?|applications?|programs?|things|stuff))?(?: (?:on|from|in) (?:the |my )?(?:screen|desktop|laptop|computer|pc|taskbar))?"
                       r"(?: (?:except|but|other than|apart from|besides|leaving|keep(?:ing)?(?: open)?|not) (?:for )?(?:the |my )?(?P<keep>[a-z0-9 .,'-]{2,60}?)(?: (?:open|window|app|running))?)?")


# ---- doing it ----
class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, s):
        h = s.replace("-", "")
        return cls(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16), (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:])))


def _vcall(obj, index, restype, *args):
    """Call method number `index` of a COM object (its vtable), with ctypes arguments."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    kinds = [ctypes.c_void_p if type(a).__name__ == "CArgObject" else type(a) for a in args]  # byref(x): a pointer
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *kinds)(vtbl[index])
    return fn(obj, *args)


def speaker_level():
    """How loud the speakers are playing right now, 0-1 (a video, music, a call... and Pluto's own voice)."""
    meter = _endpoint("C02216F6-8C67-4B5B-9D00-D008E73E0064")  # IAudioMeterInformation
    try:
        peak = ctypes.c_float(0)
        _vcall(meter, 3, ctypes.c_long, ctypes.byref(peak))  # GetPeakValue
        return float(peak.value)
    finally:
        _vcall(meter, 2, ctypes.c_ulong)


def _endpoint(iid="5CDF2C82-841E-4546-9722-0CF74078229A"):
    """A control of the default speakers (Windows Core Audio): IAudioEndpointVolume unless another interface is asked for."""
    ctypes.windll.ole32.CoInitialize(None)
    enum = ctypes.c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(ctypes.byref(_GUID.of("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 0x17,
                                              ctypes.byref(_GUID.of("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(enum))
    if hr or not enum.value:
        raise OSError("no audio")
    dev = ctypes.c_void_p()
    try:
        if _vcall(enum, 4, ctypes.c_long, ctypes.c_int(0), ctypes.c_int(1), ctypes.byref(dev)) or not dev.value:  # eRender, eMultimedia
            raise OSError("no speakers")
        try:
            return _control(dev, iid)
        finally:
            _vcall(dev, 2, ctypes.c_ulong)
    finally:
        _vcall(enum, 2, ctypes.c_ulong)


def _control(dev, iid):
    """A control (by its interface id) of one sound device."""
    vol, guid = ctypes.c_void_p(), _GUID.of(iid)
    if _vcall(dev, 3, ctypes.c_long, ctypes.byref(guid), ctypes.c_uint32(0x17), ctypes.c_void_p(), ctypes.byref(vol)) or not vol.value:
        raise OSError("no volume control")
    return vol


class _PropKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PropVariant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


def _device_name(dev):
    """A sound device's name as Windows shows it ('Microphone Array (Realtek(R) Audio)')."""
    store, pv = ctypes.c_void_p(), _PropVariant()
    if _vcall(dev, 4, ctypes.c_long, ctypes.c_uint32(0), ctypes.byref(store)) or not store.value:
        return ""
    try:
        key = _PropKey(_GUID.of("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)  # PKEY_Device_FriendlyName
        if _vcall(store, 5, ctypes.c_long, ctypes.byref(key), ctypes.byref(pv)) or pv.vt != 31 or not pv.p:  # VT_LPWSTR
            return ""
        return ctypes.wstring_at(pv.p)
    finally:
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(pv))
        _vcall(store, 2, ctypes.c_ulong)


def _mic_volume(name):
    """The volume control (IAudioEndpointVolume) of the microphone with this name. OSError if it isn't there."""
    ctypes.windll.ole32.CoInitialize(None)
    enum, mics, n = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_uint32()
    hr = ctypes.windll.ole32.CoCreateInstance(ctypes.byref(_GUID.of("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 0x17,
                                              ctypes.byref(_GUID.of("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(enum))
    if hr or not enum.value:
        raise OSError("no audio")
    try:
        if _vcall(enum, 3, ctypes.c_long, ctypes.c_int(1), ctypes.c_uint32(1), ctypes.byref(mics)) or not mics.value:  # eCapture, active
            raise OSError("no microphones")
    finally:
        _vcall(enum, 2, ctypes.c_ulong)
    try:
        _vcall(mics, 3, ctypes.c_long, ctypes.byref(n))
        for i in range(n.value):
            dev = ctypes.c_void_p()
            if _vcall(mics, 4, ctypes.c_long, ctypes.c_uint32(i), ctypes.byref(dev)) or not dev.value:
                continue
            try:
                if _device_name(dev) == name:
                    return _control(dev, "5CDF2C82-841E-4546-9722-0CF74078229A")
            finally:
                _vcall(dev, 2, ctypes.c_ulong)
    finally:
        _vcall(mics, 2, ctypes.c_ulong)
    raise OSError("no microphone by that name")


mic_name = lambda: ""  # noqa: E731  (the microphone Pluto listens with; set by assistant.py)


def mic_muted(name):
    """Is this microphone muted in Windows (the mic key on the keyboard, or Sound settings)? None if Windows can't say.
    Only looks: the mic isn't opened."""
    try:
        vol = _mic_volume(name)
    except OSError:
        return None
    try:
        muted, level = wt.BOOL(), ctypes.c_float(1)
        if _vcall(vol, 15, ctypes.c_long, ctypes.byref(muted)) or _vcall(vol, 9, ctypes.c_long, ctypes.byref(level)):
            return None
        return bool(muted.value) or level.value < 0.01
    finally:
        _vcall(vol, 2, ctypes.c_ulong)


def mute_mic(name, on):
    """Mute or unmute this microphone in Windows (only when you ask). OSError if it isn't there."""
    vol = _mic_volume(name)
    try:
        _vcall(vol, 14, ctypes.c_long, wt.BOOL(bool(on)), ctypes.c_void_p())  # SetMute
        level = ctypes.c_float(1)
        if not on and not _vcall(vol, 9, ctypes.c_long, ctypes.byref(level)) and level.value < 0.01:
            _vcall(vol, 7, ctypes.c_long, ctypes.c_float(0.8), ctypes.c_void_p())  # its volume was all the way down too
    finally:
        _vcall(vol, 2, ctypes.c_ulong)


def volume(action, amount=None):
    """('get'|'set'|'up'|'down'|'mute'|'unmute', percent) -> (percent, muted) after the change."""
    vol = _endpoint()
    try:
        level, muted = ctypes.c_float(), wt.BOOL()
        _vcall(vol, 9, ctypes.c_long, ctypes.byref(level))  # GetMasterVolumeLevelScalar
        _vcall(vol, 15, ctypes.c_long, ctypes.byref(muted))  # GetMute
        now = round(level.value * 100)
        if action in ("set", "up", "down"):
            new = amount if action == "set" else now + amount if action == "up" else now - amount
            new = max(0, min(100, int(new)))
            _vcall(vol, 7, ctypes.c_long, ctypes.c_float(new / 100), ctypes.c_void_p())  # SetMasterVolumeLevelScalar
            if muted.value and action != "down":
                _vcall(vol, 14, ctypes.c_long, wt.BOOL(0), ctypes.c_void_p())  # turning it up means you want to hear it
            now, muted = new, wt.BOOL(0 if action != "down" else muted.value)
        elif action in ("mute", "unmute"):
            _vcall(vol, 14, ctypes.c_long, wt.BOOL(action == "mute"), ctypes.c_void_p())  # SetMute
            muted = wt.BOOL(action == "mute")
        return now, bool(muted.value)
    finally:
        _vcall(vol, 2, ctypes.c_ulong)


def _ps(cmd, timeout=10):
    """Its output, or '' if it failed or hung. Error text isn't read: on a desktop PC (no brightness control) Windows
    writes it in the console's code page, and on a non-English Windows reading it could stop with an error."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True, encoding="oem", errors="replace", timeout=timeout,
                           creationflags=NOWIN)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip()


def brightness(action, amount):
    """Laptop screen brightness through Windows (WMI). Returns the new level, or None (e.g. an external monitor)."""
    now = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness")
    if not now.isdigit():
        return None
    new = amount if action == "set" else int(now) + amount if action == "up" else int(now) - amount
    new = max(5 if action != "set" else 0, min(100, int(new)))
    _ps("$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout = 1; Brightness = {new}}} | Out-Null")
    return new


def _settings_window(wait=6.0):
    end = time.time() + wait
    while time.time() < end:
        for h, t in desktop.app_windows():
            if t == "Settings":
                return h
        time.sleep(0.25)
    return None


def _switch_in(items, label):
    """The on/off switch whose name starts with `label` ('Night light (off until 05:23 PM)' for 'Night light')."""
    want = label.lower().replace("-", "")
    return next((c for c in items if c["state"] and c["name"].lower().replace("-", "").startswith(want)), None)


def radio(which, state):
    """Wi-Fi, Bluetooth, airplane mode or night light on/off, the way a person does it: open its Settings page and flip
    the switch (and check that it changed)."""
    import uia
    page, label = SWITCHES[which]
    os.startfile("ms-settings:" + page)
    h = _settings_window()
    if not h:
        return f"[calm] I've opened the {label} settings. The switch is at the top."
    desktop.to_front(h)
    switch = None
    for _ in range(8):  # the page takes a moment to show its switches
        time.sleep(0.4)
        switch = _switch_in(uia.controls(h), label)
        if switch:
            break
    if not switch:
        return f"[calm] I've opened the {label} settings. The switch is at the top."
    if switch["state"] == state:
        return f"[calm] {label} is already {state}."
    desktop.click(*uia.centre(switch))
    for _ in range(6):
        time.sleep(0.4)
        now = _switch_in(uia.controls(h), label)
        if now and now["state"] == state:
            extra = " There's no internet now, so I'll use my offline brain." if (which == "wifi" and state == "off") or \
                (which == "airplane" and state == "on") else ""
            return f"[happy] Done, {label} is {state}.{extra}"
    return f"[calm] I flipped the {label} switch, but it hasn't changed yet. Please check the Settings window."


def theme(mode):
    """Windows dark or light mode (apps and the taskbar), like the switch in Settings > Personalisation > Colours."""
    import winreg
    light = 1 if mode == "light" else 0
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0,
                        winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == light and winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == light:
            return f"[calm] It's already in {mode} mode."
        winreg.SetValueEx(k, "AppsUseLightTheme", 0, winreg.REG_DWORD, light)
        winreg.SetValueEx(k, "SystemUsesLightTheme", 0, winreg.REG_DWORD, light)
    res = ctypes.c_size_t()  # tell open apps, so they switch now
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 3000, ctypes.byref(res))
    return f"[happy] Done, {mode} mode is on."


CHROMIUM = re.compile(r"chrome|edge|brave|opera|vivaldi|arc\b", re.I)  # these have tab search (Ctrl+Shift+A)


def _close(h):
    ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE: like clicking the window's X


def close_all(keep):
    """Every app window closes, like clicking its X (each app may still ask about unsaved work), except the ones named
    ('this': the one in front). Pluto's own windows stay. If a named one isn't open, nothing is closed (it may be misheard)."""
    wins = desktop.app_windows()
    front = desktop.front_window()[0]
    kept, gone = [], []
    names = [k for k in keep if k != "this"]
    for name in names:
        words = desktop.title_words(name)
        hits = [h for h, t in wins if desktop._names(words, t) or (len(words) == 1 and desktop.has_word(words[0], desktop.app_of(t).lower()))]
        if not hits:
            return f"[calm] {name.title() if name.islower() else name} isn't open, so I didn't close anything."
        kept += hits
    if "this" in keep and front:
        kept.append(front)
    for h, _t in wins:
        if h not in kept:
            _close(h)
            gone.append(h)
    if not gone:
        return "[calm] There's nothing else open."
    left = " and ".join(n.title() if n.islower() else n for n in names) if names else "the one in front" if "this" in keep else ""
    return f"[calm] Closed {len(gone)} window{'s' if len(gone) != 1 else ''}." + (f" {left} is still open." if left else "")


def tabs(how, name=""):
    """'close all tabs': the browser's windows close, like clicking their X (Chrome can reopen them from History).
    'switch to the YouTube tab': the browser's tab search finds it. The browser in front, else the most recent one."""
    wins = [(h, t) for h, t in desktop.app_windows() if BROWSERS.search(desktop.app_of(t))]
    if not wins:
        return "[calm] There's no browser open."
    h, title = desktop.front_window()
    app = desktop.app_of(title) if h and BROWSERS.search(desktop.app_of(title)) else desktop.app_of(wins[0][1])
    mine = [w for w in wins if desktop.app_of(w[1]) == app]
    if how == "close all":
        for w, _ in mine:
            _close(w)
        return f"[calm] Closed all your {app} tabs."
    if not CHROMIUM.search(app):
        return None  # no tab search here: the brain finds another way
    want = desktop.title_words(name)
    if all(w in mine[0][1].lower() for w in want):
        desktop.to_front(mine[0][0])
        return f"[calm] Here's your {name} tab."
    desktop.to_front(mine[0][0])
    desktop.press("ctrl+shift+a")
    time.sleep(0.6)
    desktop.type_text(name)
    time.sleep(0.7)
    desktop.press("enter")
    time.sleep(0.6)
    now = desktop.front_window()[1].lower()
    if all(w in now for w in want):
        return f"[calm] Here's your {name} tab."
    desktop.press("escape")  # nothing matched: close the search box again
    return f"[calm] I couldn't find a {name} tab."


def run(what, arg, app_list=()):
    """Do it. Returns the spoken reply, or None when it doesn't apply after all (then the brain takes over)."""
    if what == "window":
        op, name = arg
        done = desktop.window_op(op, name)
        if done is None:
            if not name:
                return "[calm] There's no window open to " + op + "."
            import apps
            app = apps.find(name, list(app_list), 75)
            return f"[calm] {app['name']} isn't open right now." if app else None
        verb = {"minimize": "Minimised", "maximize": "Maximised", "restore": "Restored", "close": "Closed"}[op]
        return f"[calm] {verb} {done if name else 'it'}."
    if what in ("tab", "page"):
        h, title = desktop.front_window()
        if not h or not (BROWSERS.search(title) or (what == "page" and re.search(r"file explorer|explorer", title, re.I))):
            return None  # no browser in front: maybe something else was meant
        desktop.to_front(h)
        desktop.press(arg)
        return {"ctrl+w": "[calm] Closed the tab.", "ctrl+t": "[calm] Here's a new tab.", "ctrl+shift+t": "[happy] Brought it back.",
                "ctrl+tab": "[calm] Next tab.", "ctrl+shift+tab": "[calm] Previous tab.", "alt+left": "[calm] Going back.",
                "alt+right": "[calm] Going forward.", "f5": "[calm] Reloading."}[arg]
    if what == "tabs":
        return tabs(*arg)
    if what == "closeall":
        return close_all(arg)
    if what == "keys":
        keys, reply = arg
        h, _ = desktop.front_window()
        if h and not keys.startswith("win"):
            desktop.to_front(h)
        desktop.press(keys)
        return reply or "[calm] Done."
    if what == "type":
        h, _ = desktop.front_window()
        if h:
            desktop.to_front(h)
        desktop.type_text(arg)
        return "[calm] Typed it."
    if what == "front":
        h, title = desktop.find_app(arg)
        if not h:
            return None  # not open: the usual "open ..." handling takes over
        desktop.to_front(h)
        return f"[calm] Here's {desktop.app_of(title)}."
    if what == "volume":
        action, amount = arg
        try:
            level, muted = volume(action, amount)
        except OSError:
            desktop.press({"up": "volumeup", "down": "volumedown"}.get(action, "volumemute"))  # no audio API: media keys
            return "[calm] Done."
        if action == "get":
            return f"[calm] The volume is at {level} percent" + (", but it's muted." if muted else ".")
        if action == "mute":
            return "[calm] Muted."
        if action == "unmute":
            return f"[happy] Sound's back on, at {level} percent."
        return f"[calm] Volume {level} percent." + (" It's still muted." if muted else "")
    if what == "mic":
        name = mic_name()
        try:
            if arg != "get":
                mute_mic(name, arg == "mute")
            muted = mic_muted(name)
        except OSError:
            return "[sympathetic] I can't reach the microphone's switch from here."
        if muted:
            return ("[calm] Okay, your mic is muted. I can't hear you until you unmute it: press the mic key, or type "
                    "\"unmute my mic\" to me in Pluto Control." if arg == "mute" else
                    "[sympathetic] Your mic is muted, so I can't hear you. Press the mic key, or type \"unmute my mic\" to me."
                    if arg == "get" else "[sympathetic] It's still muted. Try the mic key on your keyboard.")
        return "[happy] Your mic's on. I can hear you."
    if what == "media":
        desktop.press(arg)
        return {"playpause": "[calm] Done.", "nexttrack": "[happy] Next one.", "prevtrack": "[calm] Going back one."}[arg]
    if what == "brightness":
        new = brightness(*arg)
        return f"[calm] Brightness {new} percent." if new is not None else "[calm] I can't change the brightness of this screen from here."
    if what == "battery":
        b = desktop.battery()
        if not b:
            return "[calm] This PC doesn't have a battery, it runs on power."
        left = b["minutes_left"]
        tail = " and charging." if b["charging"] else (f", about {left // 60} hours {left % 60} minutes left." if left and left > 60
                                                       else f", about {left} minutes left." if left else ".")
        mood = "[serious]" if b["percent"] <= 15 and not b["charging"] else "[calm]"
        return f"{mood} Your battery is at {b['percent']} percent{tail}"
    if what == "lock":
        ctypes.windll.user32.LockWorkStation()
        return "[calm] Locked."
    if what == "screenshot":
        desktop.press("win+prtsc")
        return "[happy] Got it. It's saved in Pictures, in the Screenshots folder."
    if what == "scroll":
        way, how = arg
        h, _ = desktop.front_window()
        if h:
            import uia
            l, t, r, b = uia.window_rect(h)
            desktop.move((l + r) / 2, (t + b) / 2)
        if "top" in how or "bottom" in how:
            desktop.press("home" if "top" in how else "end")
        else:
            n = {"a bit": 3, "a little": 3, "a lot": 15}.get(how, 6)
            desktop.scroll(n if way == "up" else -n)
        return "[calm] Done."
    if what == "radio":
        return radio(*arg)
    if what == "theme":
        return theme(arg)
    if what == "settings":
        os.startfile("ms-settings:" + arg)
        return "[calm] Here you go."
    if what == "folder":
        subprocess.Popen(["explorer.exe", f"shell:{arg}"], creationflags=NOWIN)
        return f"[calm] Opening your {arg.replace('My ', '').replace('Personal', 'Documents')} folder."
    return None


URGENT = re.compile(r"\b(right now|now|immediately|asap|right away|at once)\b", re.I)


def wanted_anyway(p, text):
    """While a task uses the screen: a window you name ('minimise WhatsApp'), or anything you want 'right now', is still done
    at once (you're the boss). 'Close it' alone goes to the brain: it may mean the task. Typing never cuts in."""
    return p[0] != "type" and ((p[0] == "window" and bool(p[1][1])) or bool(URGENT.search(text)))


def handle(text, app_list=(), busy=False, log=lambda *a: None):
    """(reply, action) if this was an instant command and it's done, else None."""
    p = parse(text)
    if not p or (busy and p[0] in SCREEN_USERS and not wanted_anyway(p, text)):
        return None
    if p[0] in SCREEN_USERS and desktop.screen_locked():  # windows, keys and Settings can't be reached on the lock screen
        return "[calm] Your laptop's locked right now. Unlock it and ask me again.", "quick:locked"
    try:
        reply = run(p[0], p[1], app_list)
    except Exception as e:  # never let a shortcut break Pluto: the brain can still try
        log("instant command failed", p[0], repr(e)[:120])
        return None
    return (reply, f"quick:{p[0]}") if reply else None
