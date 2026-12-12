"""WhatsApp the quick way: "send hi to Mom on WhatsApp" in about 5-8 seconds, without asking an AI at every step.

The new WhatsApp app is a web page inside a WebView2 window, and Windows can't see what's in it (UI Automation lists only
its title-bar buttons). So Pluto reads the screen the way you do, with Windows' own offline OCR (ocr.py), and checks
every step before the next one. It never sends unless all of these hold:
  - you asked for a message to be sent, to a chat you named, with the words to send (Pluto never invents them);
  - the words aren't a password, code, card or ID number;
  - the chat that opened is the one you named (its name at the top of the chat matches the search result Pluto clicked;
    a close-but-not-exact name is checked with you first);
  - the message box is empty before typing (an unsent draft is left alone), and after typing it shows your words;
  - WhatsApp is still in front and you haven't stopped the task.
After Enter, the box must be empty again. If anything doesn't check out before sending, nothing is sent; once your words
are typed, Pluto never hands the job to the step-by-step helper (which could send it twice).
Nothing read off the screen leaves the PC, and the log keeps the chat's name and the message's length, not its words.
"""
import difflib
import re
import time

import agent as browser_agent
import desktop
import ocr
import uia

APP = r"(?:on|in|via|through|over|using)\s+(?:the\s+)?(?:my\s+)?whatsapp(?:\s+app)?"
SAYING = r"(?:saying|that says|which says|and say|and tell (?:him|her|them)|to say|that|with)"
SEND_FORMS = [
    # "send hi to Mom on WhatsApp", "send a message saying see you at 6 to Rahul in WhatsApp"
    re.compile(rf"^send\s+(?:an?\s+)?(?:whatsapp\s+)?(?:(?:message|text|msg)\s+)?(?:{SAYING}\s+)?(?P<msg>.+?)\s+to\s+"
               rf"(?P<name>.+?)\s+{APP}$", re.I),
    # "send a message to Mom on WhatsApp saying hi", "message Mom on WhatsApp: hi", "tell Rahul on WhatsApp that I'm late"
    re.compile(rf"^(?:send\s+(?:an?\s+)?(?:whatsapp\s+)?(?:message|text|msg)\s+to|message|text|whatsapp|tell|ping)\s+"
               rf"(?P<name>.+?)\s+{APP}\s*[,:\-]?\s*(?:{SAYING}\b\s*[,:\-]?\s*|[:\-]\s*)(?P<msg>.+)$", re.I),
    # "send Mom a message on WhatsApp saying hi"
    re.compile(rf"^send\s+(?P<name>.+?)\s+an?\s+(?:whatsapp\s+)?(?:message|text|msg)\s+{APP}\s*[,:\-]?\s*"
               rf"(?:{SAYING}\b|[:\-])\s*(?P<msg>.+)$", re.I),
    # "tell Mom I'm on my way on WhatsApp", "message Rahul saying I'm late on WhatsApp"
    re.compile(rf"^(?:tell|message|text|send\s+(?:an?\s+)?(?:message|text)\s+to)\s+(?P<name>.+?)\s+(?:{SAYING}\s+)?"
               rf"(?P<msg>.+?)\s+{APP}$", re.I),
    # "send a WhatsApp message to Mom saying hi", "WhatsApp Mom saying hi"
    re.compile(rf"^(?:send\s+(?:an?\s+)?whatsapp(?:\s+(?:message|text|msg))?\s+to|whatsapp)\s+(?P<name>.+?)\s*[,:\-]?\s*"
               rf"(?:{SAYING}\b|[:\-])\s*(?P<msg>.+)$", re.I),
    # "send hi on WhatsApp to Mom", "on WhatsApp, send hi to Mom"
    re.compile(rf"^(?:{APP}\s*,?\s*)?send\s+(?:an?\s+)?(?:(?:message|text)\s+)?(?:{SAYING}\s+)?(?P<msg>.+?)\s+"
               rf"(?:{APP}\s+)?to\s+(?P<name>.+?)(?:\s+{APP})?$", re.I),
]
NAME_LAST = {0, 5}  # the forms written "<message> to <name>"
# Words a message starts with, not a surname ("tell Rahul Happy birthday")
FIRST_WORDS = (r"(?:Happy|Good|Please|Hi|Hello|Hey|Yes|No|Ok|Okay|Call|Come|We|You|The|My|Can|Are|Is|Do|What|When|Where|Why|How|Thanks|Thank|Sorry|"
               r"Congrats|Congratulations|Merry|Best|It|He|She|They|This|That|There|Let|See|Don't)")
SHORT_MSGS = {"hi", "hey", "hello", "ok", "okay", "yes", "no", "yep", "nope", "thanks", "sorry", "bye", "congrats", "done", "please", "hii", "hlo", "gm", "gn"}
# The message is described, not given
ABOUT_IT = re.compile(rf"^(?:{APP}\s*,?\s*)?send\s+(?!an?\s+(?:whatsapp\s+)?(?:message|text|msg)\b)(?:an?|the|my|his|her|our|their|this|that|these|those|it|"
                      r"some|what|whatever|\w+['’]s)\s", re.I)
DESCRIBED = re.compile(r"(?:[\w']+ ){0,3}(?:wish(?:es)?|greetings?|jokes?|poems?|quotes?|shayari|directions|details|address|info(?:rmation)?|weather|news|"
                       r"summary|reply|update|links?|resume|screenshots?|it|this|that|them|these|those)", re.I)
NOTE = re.compile(r"\s*\((?:Do it in the|[^()]*isn't installed on this PC)[^()]*\)\s*$")  # Pluto's note on which app to use
EMPTY_MSG = re.compile(r"^(?:an?\s+)?(?:whatsapp\s+)?(?:message|text|msg|something)$", re.I)
SELF = re.compile(r"^(?:me|myself|my\s?self|my own (?:chat|number|whatsapp)|(?:the\s+)?message yourself(?: chat)?|"
                  r"my (?:saved|notes?) chat)$", re.I)
LONG_NUMBER = re.compile(r"(?:\d[\s-]?){12,}")  # a card / Aadhaar / account number
TIME = re.compile(r"\s+(?:\d{1,2}[:.]\d{2}\s*(?:[ap]\.?m\.?)?|yesterday|today|monday|tuesday|wednesday|thursday|friday|"
                  r"saturday|sunday|\d{1,2}/\d{1,2}/\d{2,4})$", re.I)
YOU = re.compile(r"\(\s*you\s*\)", re.I)
UI_WORDS = re.compile(r"^(?:q\s*)?(?:search or start a new chat|all|unread(?:\s+\d+)?|favou?rites|groups|chats|contacts|"
                      r"messages|archived(?:\s+\d+)?|new chat|new group|new contact|new community|whatsapp|"
                      r"contacts on whatsapp|frequently contacted|no (?:chats|results).*|looking for.*)$", re.I)
BOX = re.compile(r"\b[a-z]{3,5}\s+a\s+mess?age\b\W{0,4}$", re.I)  # the empty box's hint; OCR sometimes garbles "Type"
CANT_SEND = re.compile(r"only admins can send|can'?t send messages|cannot send messages|you blocked|unblock|"
                       r"no longer a (?:participant|member)|you left|this group (?:has been|was) deleted", re.I)


def norm(s):
    """Letters and digits only, lower case, single spaces: '@alex_lee (You)' -> 'alex lee'."""
    return " ".join(re.findall(r"[^\W_]+", YOU.sub(" ", s).lower()))


def row_name(text):
    """What a chat-list line names: its text without a time or date at the end ('Mom 10:42 pm' -> 'mom')."""
    t = text.strip()
    for _ in range(2):
        t = TIME.sub("", t)
    return norm(t)


def send_job(task):
    """{'name', 'msg', 'self'} when the task is sending words to a named WhatsApp chat, {'refuse': why} when the words
    are something Pluto never types, else None."""
    t = NOTE.sub("", task.strip()).strip().rstrip(".!")
    t = re.sub(r"^(?:hey pluto,?\s+)?(?:please\s+|can you\s+|could you\s+|just\s+)+", "", t, flags=re.I).strip()
    if not re.search(r"\bwhatsapp\b", t, re.I) or re.search(r"\b(?:telegram|instagram|email|e-mail|gmail|sms|status)\b", t, re.I):
        return None
    for i, form in enumerate(SEND_FORMS):
        m = form.match(t)
        if not m:
            continue
        name, msg = m.group("name"), m.group("msg")
        if i in NAME_LAST and (split := re.match(r"^(.*\S)\s+to\s+(\S.*)$", name, re.I)):
            # "send I'm going to the store to Mom": the chat is after the LAST "to" (the message has "to" in it)
            msg, name = f"{msg} to {split.group(1)}", split.group(2)
        name = re.sub(r"^(?:the|my|our)\s+", "", name.strip(" ,.'\"“”‘’"), flags=re.I)
        name = re.sub(r"(?:'s|’s)?\s+(?:chat|conversation)$|(?:'s|’s)$", "", name, flags=re.I).strip()
        msg = msg.strip().strip(",:- ")
        if i not in NAME_LAST:
            msg = re.sub(r"^to\s+(?=\w)", "", msg, flags=re.I)  # "tell Mom to call me" -> "call me"
        q = re.match(r"""^(["'“‘])(.+)(["'”’])$""", msg)
        msg = (q.group(2) if q else msg).strip()
        if i == 3 and not re.search(rf"\b{SAYING}\b", t, re.I):  # "tell Rahul Sharma I'm late": his whole name
            more = re.match(rf"((?:(?!I\b|{FIRST_WORDS}\b)[A-Z][\w.]*\s+)+)(?=I\b|I'|[a-z])(.+)", msg)
            if more:
                name, msg = f"{name} {more.group(1).strip()}", more.group(2)
        if i == 3 and not q and not re.search(rf"\b{SAYING}\b", t, re.I):  # what's left isn't a message: "text Mom back", "message Rahul Sharma"
            rest = msg.lower().split()
            if name.lower() in ("my", "the", "our", "a") or rest[0] in ("back", "again", "about", "group", "something", "anything", "regarding") or (
                    len(rest) == 1 and rest[0].strip(".!?") not in SHORT_MSGS):
                return None
        if i == 3 and SELF.match(name):
            return None  # "tell me what Mom said on WhatsApp": a question, not a message to yourself
        if i in NAME_LAST and re.match(r"(?:to|and)\s", msg, re.I) and re.search(r"\b(?:saying|that says)\b", msg, re.I):
            # "send a message to Mom saying I gave the keys to Rahul on WhatsApp": to Mom, not Rahul
            x = re.match(r"to\s+(.+?)\s+(?:saying|that says)\s+(.+)$", f"{msg} to {name}", re.I)
            if not x:
                return None
            name, msg = x.group(1), x.group(2)
        if i == 3 and re.search(r"\b(?:saying|that says)\b", msg, re.I) and re.match(r"[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*\s+(?:saying|that says)\s", msg):
            x = re.match(r"([A-Z][\w.]*(?:\s+[A-Z][\w.]*)*)\s+(?:saying|that says)\s+(.+)$", msg)  # "message Rahul Sharma saying I'm late"
            name, msg = f"{name} {x.group(1)}", x.group(2)
        if not name or not msg or EMPTY_MSG.match(msg) or len(name) > 40 or len(msg) > 700 or "whatsapp" in name.lower():
            continue  # this wording didn't fit ("send a message to Mom saying hi"): another one may
        if re.search(r"\b(?:photo|picture|image|video|file|document|pdf|voice|sticker|gif|location|contact card)s?\b",
                     msg, re.I) and len(msg.split()) <= 4:
            return None  # "send the photo to Mom": an attachment, not words (the step-by-step helper does those)
        if browser_agent.SENSITIVE.search(msg) or LONG_NUMBER.search(msg):
            return {"refuse": "[calm] I don't send passwords, codes, card or ID numbers. Please send that one yourself."}
        if i in NAME_LAST and not q and not re.search(rf"\b{SAYING}\b", t, re.I) and (ABOUT_IT.match(t) or DESCRIBED.fullmatch(msg)):
            return None  # "send a joke to Mom", "send my address to Sam": what to send, not the words (it sent "joke")
        return {"name": name, "msg": " ".join(msg.split()), "self": bool(SELF.match(name))}
    return None


def same(a, b, cut=0.86):
    """Two chat names are the same (OCR may drop a letter or the space in 'alex lee')."""
    if not a or not b:
        return False
    if a == b or a.replace(" ", "") == b.replace(" ", ""):
        return True
    return min(len(a), len(b)) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= cut


def contains(hay, needle):
    """The typed words show in the box: the best stretch of hay is close to needle (OCR may misread a letter)."""
    hay, needle = hay.replace(" ", ""), needle.replace(" ", "")[:60]
    if not needle:
        return True
    if needle in hay:
        return True
    n = len(needle)
    return any(difflib.SequenceMatcher(None, hay[i:i + n], needle).ratio() >= 0.85 for i in range(0, max(1, len(hay) - n + 1)))


class Screen:
    """WhatsApp's window, read with OCR a part at a time: the chat list on the left, the open chat's name at the top,
    its message box at the bottom (a dim "Type a message" is only read reliably in a small part). The open chat's
    messages are never read. Positions are worked out from the search box, so any window size or zoom works."""

    def __init__(self, ag, h):
        self.ag, self.h = ag, h
        self.rect = uia.window_rect(h)
        self.lines, self.search, self.split = [], None, None

    def _ocr(self, rect):
        try:
            return ocr.read(rect)
        except OSError as e:
            self.ag.log("whatsapp: couldn't read the screen", repr(e)[:80])
            return []

    def read(self):
        """The chat list side: the search box, the chats (or search results)."""
        right = self.split if self.split else (self.rect[0] + self.rect[2]) / 2
        self.lines = self._ocr((self.rect[0], self.rect[1], right, self.rect[3]))
        found = next((ln for ln in self.lines if re.search(r"search or start a new chat|^q?\s*search$", ln["text"], re.I)),
                     None)
        if found:
            self.search = found
        if self.search and self.split is None:
            self.split = self.search["x"] + self.search["w"] * 1.7  # where the chat list ends and the open chat begins
        return self.lines

    @property
    def unit(self):
        """One line of text, in pixels (from the search box's words, not its icon)."""
        if not self.search:
            return 25
        return max([w["h"] for w in self.search.get("words", []) if len(w["text"]) >= 3] or [self.search["h"]])

    def box(self, lines):
        """The empty message box ("Type a message"): low in the chat, on its left (your own messages sit on the right)."""
        found = [ln for ln in lines if BOX.search(ln["text"].strip()) and len(ln["text"]) <= 40
                 and ln["x"] < self.split + (self.rect[2] - self.split) * 0.4]
        return max(found, key=lambda ln: ln["y"], default=None)

    def header(self):
        """The open chat's name: the top line of the right-hand side, above the search box's level."""
        if not self.search:
            return None
        band = self._ocr((self.split, self.rect[1] + 1.6 * self.unit, self.rect[2], self.search["y"]))
        return min(band, key=lambda ln: (ln["y"], ln["x"]), default=None)

    def rows(self, top=None):
        """Chat-list lines below the search box (names, snippets), down to a 'Messages' results heading."""
        if not self.search:
            return []
        out = []
        for ln in self.lines:
            if ln["y"] <= (top if top is not None else self.search["y"] + 1.5 * self.unit) or \
                    not (self.search["x"] - self.unit < ln["x"] < self.split):
                continue
            if re.match(r"^messages$", ln["text"].strip(), re.I):
                break  # below this are messages that mention the name, not chats
            if not UI_WORDS.match(ln["text"].strip()):
                out.append(ln)
        return out

    def bottom(self, rows=10):
        """Lines at the bottom of the open chat: the message box (what's typed in it) and just above it."""
        return self._ocr((self.split, self.rect[3] - rows * self.unit, self.rect[2], self.rect[3]))

    def in_front(self):
        return desktop.front_window()[0] == self.h


def _whatsapp(ag, steps):
    """WhatsApp's own window (not a WhatsApp Web tab), in front. None if it can't be opened."""
    def find():
        h, title = desktop.find_app("whatsapp", strict=True)
        ok = h and not desktop.BROWSER_APP.search(desktop.app_of(title)) and title.strip().lower().startswith("whatsapp")
        return h if ok else None
    ag.now_doing = "opening WhatsApp"
    ag.progress("Opening WhatsApp")
    h = find()
    if not h:
        if not (ag.open_app and ag.open_app("whatsapp")):
            return None
        for _ in range(20):  # it may take a few seconds to start
            h = find()
            if h or ag.cancel.wait(0.5):
                break
    if not h:
        return None
    desktop.to_front(h)
    for _ in range(12):
        if desktop.front_window()[0] == h:
            break
        if ag.cancel.wait(0.25):
            return None
    else:
        return None
    steps.append("Opened WhatsApp -> done")
    scr = Screen(ag, h)
    for i in range(12):  # wait for its chat list and search box
        scr.read()
        if scr.search or ag.cancel.wait(0.5):
            break
        if i == 3:
            desktop.press("esc")  # a search or a panel left open hides the box: Esc closes it
    if not scr.search:
        steps.append("Couldn't find WhatsApp's search box on the screen")
        return None
    return scr


def _pick(ag, scr, job, steps):
    """Find the chat in WhatsApp's list. Returns the line to click, a final message, or None."""
    want = norm(job["name"])
    wants = {want, re.sub(r"\s+(?:group|grp|chat)$", "", want)}  # "STME group" may be called "STME"
    if job["self"]:  # your own chat: WhatsApp's New chat list starts with you, "<name> (You)" / "Message yourself"
        desktop.press("ctrl+n")
        for _ in range(6):
            if ag.cancel.wait(0.5):
                return None
            scr.read()
            mine = [ln for ln in scr.rows(top=scr.rect[1] + 2 * scr.unit) if YOU.search(ln["text"])]
            if mine:
                steps.append("Opened WhatsApp's New chat list -> done")
                return min(mine, key=lambda ln: ln["y"])
        desktop.press("esc")
        steps.append("Your own chat didn't show in WhatsApp's New chat list")
        return None
    queries = [job["name"]]
    if len(job["name"].split()) > 1:
        queries.append(job["name"].split()[0])  # 'alex lee' may be saved as '@alex_lee': search the first word too
    for query in queries:
        ag.now_doing = f"looking for {job['name']} in WhatsApp"
        ag.progress(f"Looking for {job['name']}")
        if not scr.in_front():  # you clicked into something else meanwhile: never type over that
            return None
        desktop.click(*ocr.centre(scr.search))
        time.sleep(0.25)
        desktop.press("ctrl+a")
        desktop.type_text(query)
        steps.append(f'Typed "{query}" in WhatsApp\'s search box -> done')
        exact, near = [], []
        for _ in range(6):  # results appear as you type
            if ag.cancel.wait(0.5):
                return None
            scr.read()
            exact, near = [], []
            for ln in scr.rows():
                n = row_name(ln["text"])
                if any(n.replace(" ", "") == w.replace(" ", "") for w in wants):  # (Priyank isn't Priyanka: a look-alike is asked about)
                    exact.append(ln)
                elif any(n.startswith(w + " ") or same(n, w) for w in wants):
                    near.append(ln)
            if exact or near:
                break
        if exact:
            return min(exact, key=lambda ln: ln["y"])
        names = list(dict.fromkeys(YOU.sub("", ln["text"]).strip(" @") for ln in near))
        verb = "send it" if job["msg"] else "open it"
        if len(names) == 1:
            if ag._confirm(f'The closest WhatsApp chat I found is "{names[0]}". Is that who you mean?'):
                return min(near, key=lambda ln: ln["y"])
            return f"[calm] Okay, I didn't {verb}."
        if len(names) > 1:
            return (f"[calm] I found a few chats for {job['name']}: " + ", ".join(names[:3]) +
                    f". Tell me the full name and I'll {verb}.")
    steps.append(f'No chat called "{job["name"]}" showed up in WhatsApp\'s search')
    return None


def open_chat(ag, job, steps):
    """Open the chat the job names and check it's the right one. Returns (screen, shown name, header line), a final
    message, or None (the step-by-step helper can carry on: nothing has been typed in a chat)."""
    scr = _whatsapp(ag, steps)
    if not scr:
        return None
    row = _pick(ag, scr, job, steps)
    if not isinstance(row, dict):
        return row
    shown = YOU.sub("", row["text"]).strip()
    shown = (TIME.sub("", shown) or shown).strip(" @")[:40]
    ag.now_doing = f"opening {shown}"
    ag.progress(f"Opening {shown}")
    desktop.click(*ocr.centre(row))
    ag.typed_into = shown
    for _ in range(8):  # the chat opens: its name shows at the top
        if ag.cancel.wait(0.4):
            return None
        head = scr.header()
        if head and same(row_name(head["text"]), row_name(row["text"])) and \
                (not job["self"] or YOU.search(head["text"])):
            steps.append(f'Opened the chat "{shown}" -> done')
            ag.log("whatsapp: opened", shown)
            if not job["self"] and scr.in_front():  # WhatsApp keeps the search: clear it, so your chat list isn't left filtered
                desktop.click(*ocr.centre(scr.search))
                time.sleep(0.15)
                desktop.press("ctrl+a")
                desktop.press("backspace")
            return scr, shown, head
    steps.append(f'Clicked "{shown}" in WhatsApp, but its chat didn\'t open')
    return None


def send(ag, task, steps):
    """The whole job. Returns what to say when it's finished, or None (the step-by-step helper does it instead)."""
    job = send_job(task)
    if not job:
        return None
    if "refuse" in job:
        return job["refuse"]
    if ag.cancel.is_set() or desktop.screen_locked():
        return None
    opened = open_chat(ag, job, steps)
    if not isinstance(opened, tuple):
        return opened
    scr, shown, head = opened
    box = None
    for _ in range(6):  # the chat may take a moment to draw its box
        lines = scr.bottom()
        box = scr.box(lines)
        stop = next((ln for ln in lines if CANT_SEND.search(ln["text"])), None)
        if stop:
            return f'[calm] I can\'t send messages in {shown}. WhatsApp says: "{stop["text"][:80]}".'
        if box or ag.cancel.wait(0.4):
            break
    if not box:
        return (f"[calm] I opened {shown} in WhatsApp, but its message box isn't empty (maybe an unsent draft), so I "
                f"didn't type anything. Your chat is open if you'd like to send it yourself.")
    allowed = getattr(ag, "send_ok", None)  # a test can limit sending to one chat
    if allowed and not allowed(head["text"], job["msg"]):
        return "[calm] I stopped before typing: that chat isn't one I'm allowed to send to."
    if ag.cancel.is_set() or not scr.in_front():
        return None
    ag.now_doing = f"typing your message to {shown}"
    ag.progress(f"Typing to {shown}")
    desktop.click(*ocr.centre(box))
    time.sleep(0.25)
    desktop.type_text(job["msg"])
    ag.typed_into = "Type a message"
    steps.append(f"Typed the message to {shown} -> done (not sent yet)")
    ag.log("whatsapp: typed a message to", shown, f"({len(job['msg'])} characters)")

    def clear(why):
        if scr.in_front():
            desktop.press("ctrl+a")
            desktop.press("backspace")
        ag.log("whatsapp: not sent:", why)
        return f"[calm] I didn't send it: {why}. I cleared what I typed."

    want, ok = norm(job["msg"]), False
    # A short message ("hi", "ok") must be on the box's own row: the same words in an older message just above it
    # mustn't pass for what was typed. A longer one may wrap upward as the box grows, so it can use the whole strip.
    one_row = len(job["msg"]) <= 30
    for _ in range(4):  # check what's in the box before pressing Enter
        if ag.cancel.wait(0.4):
            return clear("you stopped the task")
        head_now = scr.header()  # still the same chat
        if not head_now or not same(row_name(head_now["text"]), row_name(head["text"])):
            continue
        lines = scr.bottom()
        typed = [ln for ln in lines if not one_row or abs(ln["y"] - box["y"]) <= 1.5 * scr.unit]
        if not scr.box(lines) and contains(" ".join(norm(ln["text"]) for ln in typed), want):
            ok = True
            break
    if not ok:
        return clear(f"I couldn't see your words in {shown}'s message box")
    if ag.cancel.is_set():
        return clear("you stopped the task")
    if not scr.in_front():
        return clear("WhatsApp wasn't in front any more")
    desktop.press("enter")
    steps.append(f"Pressed Enter to send it to {shown}")
    for _ in range(6):  # sent: the box is empty again
        time.sleep(0.4)
        if scr.box(scr.bottom()):
            ag.log("whatsapp: sent to", shown)
            short = job["msg"] if len(job["msg"]) <= 60 else job["msg"][:57] + "..."
            return f'[happy] Sent "{short}" to {shown} on WhatsApp.'
    ag.log("whatsapp: pressed Enter, but the box didn't clear", shown)
    return f"[calm] I pressed send in {shown}'s chat, but couldn't confirm it went. Please take a quick look."
