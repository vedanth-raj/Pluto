"""Your own routines: one phrase that does several things.

  "When I say study time, open VS Code and set the volume to 20."   teaches Pluto one
  "Study time."                                                     runs it
  "What are my routines?"   "Forget the study time routine."

Kept in cache/routines.json, on this PC. A routine is only words: Pluto does each step just as if you had said it, so
whatever asks first still asks.
"""
import difflib
import json
import os
import re

import timers

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "cache", "routines.json")
MOST, STEPS = 30, 8  # routines, and steps in one

VERBS = (r"(?:open|close|quit|launch|start|stop|set|turn|switch|mute|unmute|play|pause|resume|skip|minimi[sz]e|maximi[sz]e|hide|show|"
         r"check|read|send|reply|text|message|tell|ask|search|google|find|look|remind|increase|decrease|raise|lower|dim|brighten|"
         r"lock|take|go|put|make|create|write|type|call|say|summari[sz]e|download|clean|empty|delete|refresh|book|order)")
_LEAD = r"^(?:(?:hey|okay|ok|please|and|pluto)[ ,]+)*(?:from now on[ ,]+)?(?:when(?:ever)?|every time|if) i say[ ,:]+"
_SO = r"(?:(?:then|you should|you|i want you to|please|just)\s+)*"
# With a pause after the phrase (a comma), the steps can be anything; without one, they start at the first doing word
TEACH = [re.compile(_LEAD + r"[\"“‘']?(?P<say>[\w' -]{2,40}?)[\"”’']?\s*[,:;.]+[\"”’']?\s*" + _SO + r"(?P<do>" + VERBS + r"\b.{2,300}?)[.\s]*$", re.I),
         re.compile(_LEAD + r"[\"“‘']?(?P<say>[\w' -]{2,40}?)[\"”’']?\s+" + _SO + r"(?P<do>" + VERBS + r"\b.{2,300}?)[.\s]*$", re.I)]
LIST = re.compile(r"(?:(?:what|which|list|show(?: me)?|tell me)(?: are| is)?(?: all)?(?: of)?(?: my| the)? routines(?: do i have| have i got)?|"
                  r"(?:do i have|are there) any routines|my routines)")
FORGET = re.compile(r"(?:forget|delete|remove|cancel)(?: the| my)? (?:routine (?:called |named )?(?P<b>.+)|(?P<a>.+?) routine)")
FORGET_ALL = re.compile(r"(?:forget|delete|remove|clear)(?: all)?(?: of)?(?: my| the)? routines")
SPLIT = re.compile(r"\s*(?:,\s*|\b(?:and then|and also|and|then|also|after that)\s+)+(?=" + VERBS + r"\b)", re.I)
NEVER = {"yes", "yeah", "no", "okay", "ok", "stop", "wait", "cancel", "thanks", "thank you", "please", "hello", "hey", "hi", "bye"}


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", str(text or "").lower())).strip()


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            items = json.load(f)
        return [x for x in items if isinstance(x, dict) and isinstance(x.get("say"), str) and isinstance(x.get("do"), str)][:MOST]
    except (OSError, ValueError, TypeError):
        return []


def save(items):
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(tmp, FILE)
        return True
    except OSError:
        return False


def steps(do):
    """'open VS Code, set the volume to 20 and mute the mic' -> its steps. 'and' only splits before a doing word, so
    'search for salt and pepper' stays whole."""
    return [s.strip(" .,") for s in SPLIT.split(do) if s.strip(" .,")][:STEPS]


def expand(text):
    """The steps of the routine you named ("study time", "run study time", "start my study time routine"), or None."""
    t = re.sub(r"^(?:(?:hey|okay|ok|please|pluto) )+|(?: (?:please|pluto|now))+$", "", plain(text))
    items = load() if t else []
    t2 = re.sub(r"^(?:run|start|do|begin|activate)(?: the| my)? ", "", re.sub(r" routine$", "", t))
    for x in items:
        name = plain(x["say"])
        if name in (t, t2):
            return steps(x["do"])
    for x in items:  # nearly the same words (a mishearing): never a shorter or longer sentence
        name = plain(x["say"])
        if len(name) >= 8 and len(name.split()) == len(t2.split()) and difflib.SequenceMatcher(None, name, t2).ratio() >= 0.88:
            return steps(x["do"])
    return None


def handle(text, taken=lambda phrase: False):
    """Teach, list or forget a routine -> (reply, action); None if it's about something else. taken(phrase): is it
    something Pluto already understands?"""
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    t = re.sub(r"^(?:(?:hey|okay|ok|please|pluto) )+|(?: (?:please|pluto|now))+$", "", plain(raw))
    m = next((x for x in (p.match(raw) for p in TEACH) if x), None)
    if m:
        say, do = plain(m.group("say")), m.group("do").strip()
        if say in NEVER or len(say) < 4 or len(say.split()) > 6 or taken(say):
            return f"[calm] I already use \"{say}\" for something. Pick another phrase for that routine.", "routine:taken"
        items = [x for x in load() if plain(x["say"]) != say]
        if len(items) >= MOST:
            return "[calm] You already have thirty routines. Ask me to forget one first.", "routine:full"
        if not save(items + [{"say": say, "do": do}]):
            return "[sympathetic] Sorry, I couldn't save that routine.", "routine:failed"
        doing = timers.you(do)
        return f"[happy] Got it. When you say {say}, I'll {doing[:1].lower() + doing[1:]}.", "routine:taught"
    if LIST.fullmatch(t):
        items = load()
        if not items:
            return ("[warm] You don't have any routines yet. Try: when I say study time, open VS Code and set the volume "
                    "to 20."), "routine:none"
        names = [x["say"] for x in items]
        return "[warm] Your routines are: " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]) + ".", "routine:list"
    if FORGET_ALL.fullmatch(t):
        n = len(load())
        save([])
        return (f"[calm] Okay, I've forgotten all {n} of your routines." if n > 1 else "[calm] Okay, forgotten.") if n else \
            "[calm] You don't have any routines.", "routine:forgot"
    m = FORGET.fullmatch(t)
    if m:
        want, items = plain(m.group("a") or m.group("b")), load()
        gone = next((x for x in items if plain(x["say"]) == want), None) or \
            next((x for x in items if difflib.SequenceMatcher(None, plain(x["say"]), want).ratio() >= 0.8), None)
        if not gone:
            return f"[calm] You don't have a routine called {want}.", "routine:none"
        save([x for x in items if x is not gone])
        return f"[calm] Okay, I've forgotten the {gone['say']} routine.", "routine:forgot"
    return None
