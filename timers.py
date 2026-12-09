"""Timers, reminders and alarms, at once and offline: "set a timer for 5 minutes", "remind me in 20 minutes to call Mom",
"remind me to call Mom at 6 pm", "wake me up at 7", "how much time is left?", "cancel the timer", "snooze".

They're kept in cache/timers.json, so a restart doesn't lose them. When one is due, Pluto beeps and says it (during a call,
only a silent notification). If the laptop was asleep or Pluto was off, it's said as soon as it can be, as late.

handle() only reads the words and keeps the list; Pluto plugs in on_due to say them (see Pluto._timer_due).
"""
import datetime
import json
import os
import re
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "cache", "timers.json")
MOST = 20                  # timers and reminders at a time
LONGEST = 7 * 24 * 3600    # how far ahead (a week)
STALE = 12 * 3600          # missed by more than this (Pluto was off all day): dropped, not said
ASK_WINDOW = 30            # seconds to answer "For how long?" / "When should I remind you?"

NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40,
             "fifty": 50, "sixty": 60, "ninety": 90}
UNITS = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": 3600, "hr": 3600, "h": 3600}
UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
PART = re.compile(rf"(\d+(?:\.\d+)?) ?({UNIT})\b")
TDAY = r"(?:today|tonight|tomorrow(?: morning| evening| night)?|this (?:morning|afternoon|evening))"
POLITE = re.compile(r"^(?:(?:hey|hi|okay|ok|pluto|please|can you|could you|would you|will you|just|kindly|i want you to|"
                    r"i need you to|go ahead and|so|and|also)\s+)+")
KINDS = {"timer": "timer", "timers": "timer", "reminder": "reminder", "reminders": "reminder", "alarm": "alarm", "alarms": "alarm"}


def clean(text):
    t = (text or "").lower().replace("p.m.", " pm").replace("a.m.", " am").replace("o'clock", "oclock")
    t = re.sub(r"[^\w\s:'-]", " ", t).replace("-", " ")
    t = re.sub(r"\b([ap]) m\b", r"\1m", t)  # "6 p m"
    t = re.sub(r"\s+", " ", t).strip(" '")
    t = POLITE.sub("", t)
    return re.sub(r"(?:\s+(?:please|for me|thanks|thank you|pluto|now))+$", "", t).strip()


def _words_to_digits(s):
    s = re.sub(r"\b(twenty|thirty|forty|fourty|fifty) (one|two|three|four|five|six|seven|eight|nine)\b",
               lambda m: str(NUM_WORDS[m.group(1)] + NUM_WORDS[m.group(2)]), s)
    s = re.sub(r"\ba couple(?: of)?\b", "2", s)
    return re.sub(r"\b(" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")\b(?= (?:and a half )?" + UNIT + r"\b)",
                  lambda m: str(NUM_WORDS[m.group(1)]), s)


def duration(s):
    """'5 minutes', 'an hour and a half', '1 hour 30 minutes', 'ten minute' -> seconds, or None if s isn't only a duration."""
    s = re.sub(r"^(?:for|of|in|after) ", "", (s or "").strip())
    s = re.sub(r"\bhalf an? (hour|minute)\b", lambda m: "30 " + ("minutes" if m.group(1) == "hour" else "seconds"), s)
    s = re.sub(r"\b(?:an?|one|1) (hour|minute) and a half\b", lambda m: "90 " + ("minutes" if m.group(1) == "hour" else "seconds"), s)
    s = re.sub(r"\b(?:one|1) and a half (hour|minute)s?\b", lambda m: "90 " + ("minutes" if m.group(1) == "hour" else "seconds"), s)
    s = _words_to_digits(s)
    parts = PART.findall(s)
    if not parts or re.sub(r"\band\b|,", " ", PART.sub(" ", s)).strip():
        return None
    total = sum(float(n) * UNITS[u.rstrip("s") if u.rstrip("s") in UNITS else u] for n, u in parts)
    return int(total) if 1 <= total <= LONGEST else None


def clock(s, now=None):
    """'5 pm', '5:30 pm', '5 30', '17:30', 'noon', '7 oclock', 'tomorrow at 9 am' -> the next such time (a datetime), or
    None. Without am / pm it's the next time it comes round ('at 5' at 2 pm is 5 pm; at 6 pm it's 5 tomorrow morning)."""
    now = now or datetime.datetime.now()
    s = re.sub(r"\s+", " ", (s or "").strip())
    day = 1 if re.search(r"\btomorrow\b", s) else 0
    eve = bool(re.search(r"\b(tonight|evening|night|afternoon)\b", s))
    s = re.sub(rf"\b{TDAY}\b|\b(?:at|by|on)\b", " ", s).strip()
    s = re.sub(r"\s+", " ", s)
    if s in ("noon", "midday", "12 noon"):
        h, m, ap = 12, 0, "pm"
    elif s in ("midnight", "12 midnight"):
        h, m, ap = 0, 0, "am"
    else:
        x = re.fullmatch(r"(\d{1,2})(?:[: ](\d{2}))?(?: ?oclock)? ?(am|pm)?", s)
        if not x:
            return None
        h, m, ap = int(x.group(1)), int(x.group(2) or 0), x.group(3)
        if h > 23 or m > 59 or (ap and not 1 <= h <= 12):
            return None
    if ap:
        h = h % 12 + (12 if ap == "pm" else 0)
    elif eve and h < 12:
        h += 12
    base = (now + datetime.timedelta(days=day)).replace(hour=h % 24, minute=m, second=0, microsecond=0)
    if day or ap or h >= 13 or h == 0:
        return base if base > now else (base + datetime.timedelta(days=1) if not day else None)
    for cand in (base, base + datetime.timedelta(hours=12), base + datetime.timedelta(days=1)):  # 'at 5': 5 or 17, next
        if cand > now:
            return cand
    return None


def say_secs(n):
    n = int(round(n))
    h, rest = divmod(n, 3600)
    m, s = divmod(rest, 60)
    out = [f"{h} hour" + ("s" if h != 1 else "")] if h else []
    out += [f"{m} minute" + ("s" if m != 1 else "")] if m else []
    out += [f"{s} second" + ("s" if s != 1 else "")] if s and not h else []
    return " and ".join(out) if len(out) <= 2 else f"{out[0]}, {out[1]}"


def say_left(n):
    """Time left, as a person says it: to the nearest minute while there are minutes to go ('30 minutes', not '29 minutes
    and 59 seconds'), to the second in the last two."""
    n = max(1, int(round(n)))
    return say_secs(n if n < 120 else int(round(n / 60)) * 60)


def timer_name(n):
    """'a 5 minute timer', '1 hour 30 minute': the timer's length as a describing word (no plural s)."""
    return re.sub(r"(hour|minute|second)s\b", r"\1", say_secs(n)).replace(" and ", " ")


def say_time(when, now=None):
    now = now or datetime.datetime.now()
    t = when.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if when.date() == now.date():
        return t
    if when.date() == (now + datetime.timedelta(days=1)).date():
        return t + " tomorrow"
    return t + when.strftime(" on %A")


def you(text):
    """The reminder in Pluto's words: 'call my mom' -> 'call your mom'."""
    swaps = {"my": "your", "me": "you", "i": "you", "i'm": "you're", "im": "you're", "mine": "yours", "myself": "yourself",
             "i've": "you've", "i'll": "you'll", "am": "are"}
    return re.sub(r"\b(?:my|me|i|i'm|im|mine|myself|i've|i'll|am)\b", lambda m: swaps[m.group(0).lower()], text or "",
                  flags=re.I)


def about(text):
    """How a reminder is put: 'to call your mom' / 'about the meeting'."""
    t = you(text)
    return t if re.match(r"(?:about|that) ", t, re.I) else f"to {t}"


def original(text, what):
    """'what' (found in the lower-cased words) as it was written in text, so names keep their capitals."""
    words = re.findall(r"[\w']+", what)
    if not words:
        return what
    m = re.search(r"\W+".join(map(re.escape, words)), text or "", re.I)
    return m.group(0) if m else what


class Timers:
    def __init__(self, path=FILE, clock_fn=time.time):
        self.path, self.now = path, clock_fn
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.items, self.on_due, self.waiting, self.last = [], None, None, None
        self._load()

    # ---- the list ----
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                items = json.load(f)
            # only well-formed ones: a hand-edited or damaged entry ('due' as text) would stop the timer thread
            self.items = [x for x in items if isinstance(x, dict) and isinstance(x.get("id"), str) and
                          x.get("kind") in ("timer", "alarm", "reminder") and isinstance(x.get("due"), (int, float)) and
                          not isinstance(x.get("due"), bool) and isinstance(x.get("text", ""), str) and
                          isinstance(x.get("secs", 0), (int, float))][:MOST]
        except (OSError, ValueError, TypeError):
            self.items = []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.items, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def add(self, kind, due, text="", secs=0):
        with self.lock:
            if len(self.items) >= MOST:
                return None
            item = {"id": uuid.uuid4().hex[:8], "kind": kind, "due": due, "text": text[:200], "secs": secs, "made": self.now()}
            self.items.append(item)
            self._save()
        self.wake.set()
        return item

    def remove(self, items):
        ids = {x["id"] for x in items}
        with self.lock:
            self.items = [x for x in self.items if x["id"] not in ids]
            self._save()
        self.wake.set()

    def pending(self, kind=None):
        with self.lock:
            return sorted((x for x in self.items if kind is None or x["kind"] == kind), key=lambda x: x["due"])

    # ---- when they're due ----
    def start(self, on_due, stop=None):
        self.on_due = on_due
        threading.Thread(target=self._loop, args=(stop,), daemon=True).start()
        return self

    def _loop(self, stop):
        while not (stop and stop.is_set()):
            try:
                self.tick()
                nxt = min((x["due"] for x in self.pending()), default=None)
                wait = (nxt - self.now()) if nxt else 30.0
            except Exception:  # noqa: BLE001  (one bad moment must never end every timer and reminder for good)
                wait = 5.0
            # at most 30 s: after the laptop sleeps, the clock has jumped and due ones are said within half a minute
            self.wake.wait(max(0.2, min(30.0, wait)))
            self.wake.clear()

    def tick(self):
        """Say the ones that are due (stale ones are dropped). Returns how many were said."""
        now = self.now()
        due = [x for x in self.pending() if x["due"] <= now]
        if not due:
            return 0
        self.remove(due)
        n = 0
        for x in due:
            late = now - x["due"]
            if late > STALE:
                continue
            self.last = (x, now)
            n += 1
            if self.on_due:
                try:
                    self.on_due(x, late)
                except Exception:  # noqa: BLE001  (saying it must never stop the others)
                    pass
        return n

    # ---- the words ----
    def handle(self, text, now=None):
        """A timer / reminder command -> (reply, action), or None if it isn't one. Changes only this list."""
        t = clean(text)
        if not t:
            return None
        now_dt = now or datetime.datetime.fromtimestamp(self.now())
        ask = self.waiting if self.waiting and self.now() - self.waiting["t"] < ASK_WINDOW else None
        self.waiting = None
        if ask:  # the answer to "For how long?" / "When should I remind you?"
            got = self._when(re.sub(r"^(?:in|for|after|at|it'?s|make it|set it for) ", "", t), now_dt,
                             timer=ask["kind"] != "reminder", day=ask.get("day", ""))
            if got:
                return self._make(ask["kind"], got[0], ask.get("text", ""), now_dt, got[1])
        for parse in (self._cancel, self._left, self._snooze, self._alarm, self._timer):
            out = parse(t, now_dt)
            if out:
                return out
        return self._reminder(t, now_dt, text)

    def _when(self, s, now_dt, timer=False, day=""):
        """A duration ('10 minutes') or, for a reminder, a clock time ('6 pm') -> (seconds from now, 'in' or 'at'), or
        None."""
        secs = duration(s)
        if secs and not day:
            return secs, "in"
        if timer:
            return None
        when = clock(f"{day} {s}".strip(), now_dt)
        if when:
            secs = (when - now_dt).total_seconds()
            return (secs, "at") if 0 < secs <= LONGEST else None
        return None

    def _make(self, kind, secs, text, now_dt, how="in"):
        due = self.now() + secs
        item = self.add(kind, due, text, int(secs) if kind == "timer" else 0)
        if not item:
            return "[calm] You already have twenty timers and reminders. Cancel some first.", "timer:full"
        at = say_time(now_dt + datetime.timedelta(seconds=secs), now_dt)
        if kind == "timer":
            return (f"[happy] Okay, {text + ' timer' if text else 'timer'} set for {say_secs(secs)}, starting now.",
                    "timer:set")
        if kind == "alarm":
            return f"[happy] Alarm set for {at}. Keep the laptop on and awake for it.", "timer:alarm"
        when = f"in {say_secs(secs)}" if how == "in" and secs < 6 * 3600 else f"at {at}"
        return f"[happy] Okay, I'll remind you {when}" + (f" {about(text)}." if text else "."), "timer:remind"

    def _timer(self, t, now_dt):
        m = re.fullmatch(r"(?:(?:set|start|put|create|make)(?: up)?(?: a| an| the| my)? )?(?:(?P<label>[a-z]+(?: [a-z]+)?) )?"
                         r"timer(?: (?:for|of|to) (?P<dur>.+?))?(?: for (?:the |my )?(?P<label2>[a-z][a-z ]{0,30}))?", t) or \
            re.fullmatch(r"(?:(?:set|start|put|create|make)(?: up)?(?: a| an)? )?(?P<dur>.+?) timer(?: for (?:the |my )?"
                         r"(?P<label2>[a-z][a-z ]{0,30}))?", t) or \
            re.fullmatch(r"(?:wake me(?: up)?|count down|time me)(?: in| for| from)? (?P<dur>.+)", t)
        if not m:
            return None
        g = m.groupdict()
        label = (g.get("label2") or g.get("label") or "").strip()
        if label in ("a", "an", "the", "my", "new", "quick", "another", "one more"):
            label = ""
        dur = g.get("dur")
        if dur is None:
            if not re.match(r"(?:set|start|put|create|make)\b", t) and label:
                return None  # "kitchen timer" alone isn't a request
            self.waiting = {"kind": "timer", "text": label, "t": self.now()}
            return "[curious] Sure. For how long?", "timer:ask"
        secs = duration(dur)
        if not secs:
            if g.get("label2") is None and duration(dur.rsplit(" for ", 1)[0]):  # "10 minutes for the rice"
                secs, label = duration(dur.rsplit(" for ", 1)[0]), dur.rsplit(" for ", 1)[1]
            else:
                return None
        return self._make("timer", secs, label, now_dt)

    def _alarm(self, t, now_dt):
        m = re.fullmatch(r"(?:(?:set|make|create|put)(?: an?| my| the)? )?alarm (?:for|at) (?P<at>.+?)"
                         rf"(?: (?P<day>{TDAY}))?", t) or \
            re.fullmatch(rf"wake me(?: up)?(?: (?P<day0>{TDAY}))? (?:at|by) (?P<at>.+?)(?: (?P<day>{TDAY}))?", t)
        if not m:
            return None
        g = m.groupdict()
        day, at = g.get("day0") or g.get("day") or "", g["at"]
        hour = re.fullmatch(r"(\d{1,2})(?:[: ]\d{2})?(?: ?oclock)?", at)
        if t.startswith("wake") and hour and 1 <= int(hour.group(1)) <= 11 and "tonight" not in day:
            at += " am"  # "wake me up at 7" is the morning
        when = clock(f"{day} {at}", now_dt)
        if not when:
            return None
        return self._make("alarm", (when - now_dt).total_seconds(), "", now_dt, "at")

    def _reminder(self, t, now_dt, text=""):
        m = re.match(r"(?:(?P<pre>(?:in|after) .+?|(?:at|by) .+?|(?:tomorrow|tonight)(?: (?:at|by) .+?)?) )?"
                     r"(?:remind me|set a reminder|add a reminder|create a reminder|give me a reminder|"
                     r"don'?t let me forget|do not let me forget)\b(?P<rest>.*)$", t)
        if not m:
            return None
        rest = m.group("rest").strip()
        if re.match(r"(?:of |what|who|where|why|how|which|when (?!to\b))", rest):
            return None  # "remind me what we talked about", "remind me of her name": a question, not a reminder
        got, what = None, ""
        if m.group("pre"):
            got = self._when(m.group("pre"), now_dt)
            if got is None:
                return None
            what = re.sub(r"^to\b ?", "", rest)
        else:
            # "in 10 minutes to call Mom" / "at 6 pm to call Mom" / "to call Mom in 10 minutes" / "to put the cake in
            # the oven at 6": the time is at the start or at the end (the last ' in ' / ' at ' that makes a time)
            lead = re.match(r"(?:(?P<w>(?:in|after|at|by|tomorrow|tonight)\b.*?) )?(?P<what>(?:to|that|about)\b.*)$", rest)
            if lead and lead.group("w"):
                got = self._when(lead.group("w"), now_dt)
                if got is not None:
                    what = re.sub(r"^to\b ?", "", lead.group("what"))
            if got is None:
                body = re.sub(r"^to\b ?", "", rest)
                for x in reversed(list(re.finditer(r"\b(?:in|after|at|by|tomorrow|tonight)\b", body))):
                    w = self._when(body[x.start():], now_dt)
                    if w is not None:
                        got, what = w, body[:x.start()].strip()
                        break
                else:
                    what = body
                    if re.fullmatch(r"(?:in|after|at|by) .+", rest):  # "remind me at blah": a time that didn't parse
                        return None
        what = original(text, re.sub(r"\s+(?:please|okay)$", "", what).strip(" ,"))
        if got is None:
            day = re.search(rf"\s*\b({TDAY})$", what, re.I)
            if day:
                what = what[:day.start()].strip()
            self.waiting = {"kind": "reminder", "text": what, "t": self.now(), "day": day.group(1).lower() if day else ""}
            return (f"[curious] Sure. What time {day.group(1).lower()}?" if day else
                    "[curious] Sure. When should I remind you?"), "timer:ask"
        return self._make("reminder", got[0], what, now_dt, got[1])

    def _cancel(self, t, now_dt):
        m = re.fullmatch(r"(?:cancel|stop|delete|remove|clear|turn off|end|kill|forget|never ?mind)(?P<all> all| every)?(?: of)?"
                         r"(?: the| my| that| this| those| these)?(?: (?P<label>[a-z ]{1,30}?))? (?P<kind>timers?|reminders?|alarms?)"
                         r"(?: (?:for|about|to) (?P<about>.+))?", t)
        if not m:
            return None
        kind = KINDS[m.group("kind")]
        mine = self.pending(kind)
        if not mine:
            return f"[calm] You don't have any {kind}s right now.", "timer:none"
        words = set((m.group("label") or "").split() + (m.group("about") or "").split()) - {"the", "my", "a", "for"}
        if m.group("all") or m.group("kind").endswith("s"):
            gone = mine
        elif words:
            gone = [x for x in mine if words & set(x.get("text", "").split())][:1] or [max(mine, key=lambda x: x["made"])]
        else:
            gone = [max(mine, key=lambda x: x["made"])]  # "the timer": the one set last
        self.remove(gone)
        if len(gone) > 1:
            return f"[calm] Okay, cancelled all {len(gone)} {kind}s.", "timer:cancel"
        x = gone[0]
        what = (f"your {x['text']} timer" if kind == "timer" and x.get("text") else
                f"your {timer_name(x['secs'])} timer" if kind == "timer" and x.get("secs") else
                f"the reminder {about(x['text'])}" if x.get("text") else f"your {kind}")
        return f"[calm] Okay, cancelled {what}.", "timer:cancel"

    def _left(self, t, now_dt):
        if not re.fullmatch(r"(?:how much|how long)(?: time)?(?: is| do i have)? (?:left|remaining)(?: (?:on|in|for) (?:the|my) .*)?|"
                            r"(?:what|which|list|show me|tell me|read)(?: are| is)?(?: all)?(?: of)?(?: my| the)? (?:timers?|reminders?|"
                            r"alarms?)(?: do i have)?(?: set| on)?|(?:do i have|are there|is there) any (?:timers?|reminders?|"
                            r"alarms?)(?: set| on)?|any (?:timers|reminders|alarms)|(?:what|which) (?:timers?|reminders?|alarms?)"
                            r"(?: are| is)? (?:set|on|running|left)", t):
            return None
        kind = next((KINDS[k] for k in re.findall(r"timers?|reminders?|alarms?", t)), None)
        mine = self.pending(kind)
        if not mine:
            return f"[calm] You don't have any {kind + 's' if kind else 'timers or reminders'} right now.", "timer:none"
        named = re.search(r"\b(?:on|in|for) (?:the|my) (.+?)(?: (?:timer|reminder|alarm)s?)?$", t)
        label = named.group(1) if named and named.group(1) not in ("timer", "timers", "reminder", "reminders", "alarm",
                                                                    "alarms") else ""
        only = [x for x in mine if label and label in ((x.get("text") or "").lower() or timer_name(x.get("secs") or 0))]
        mine = only or mine  # "on the pasta timer": just that one (a name that fits none: all of them)
        now = self.now()
        said = []
        for x in mine[:4]:
            left = say_left(x["due"] - now)
            if x["kind"] == "timer":
                said.append(f"{left} left on your " + (f"{x['text']} timer" if x.get("text") else
                                                       f"{timer_name(x['secs'])} timer" if x.get("secs") else "timer"))
            elif x["kind"] == "alarm":
                said.append("an alarm at " + say_time(datetime.datetime.fromtimestamp(x["due"]), now_dt))
            else:
                said.append(f"at {say_time(datetime.datetime.fromtimestamp(x['due']), now_dt)}, a reminder" +
                            (f" {about(x['text'])}" if x.get("text") else ""))
        more = f" And {len(mine) - 4} more." if len(mine) > 4 else ""
        return "[calm] " + "; ".join(said)[:1].upper() + "; ".join(said)[1:] + "." + more, "timer:list"

    def _snooze(self, t, now_dt):
        m = re.fullmatch(r"snooze(?: it| that)?(?: for (?P<dur>.+))?|remind me (?:again|later)(?: in (?P<dur2>.+))?", t)
        if not m or not self.last or self.now() - self.last[1] > 15 * 60:
            return None
        secs = duration(m.group("dur") or m.group("dur2") or "5 minutes")
        if not secs:
            return None
        x = self.last[0]
        self.last = None
        if x["kind"] == "timer":
            return self._make("timer", secs, x.get("text", ""), now_dt)
        return self._make("reminder", secs, x.get("text", ""), now_dt)


def spoken(item, late, name="friend"):
    """What Pluto says when it's due."""
    sorry = "[sympathetic] Sorry, this is late: the laptop was asleep or I was off. " if late > 120 else ""
    to = f"{name}, " if name and name.lower() != "friend" else ""
    if item["kind"] == "timer":
        what = (f"your {item['text']} timer" if item.get("text") else
                f"your {timer_name(item['secs'])} timer" if item.get("secs") else "your timer")
        return f"{sorry}[happy] {(to + what)[:1].upper() + (to + what)[1:]} is done!"
    if item["kind"] == "alarm":
        at = datetime.datetime.fromtimestamp(item["due"]).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
        return f"{sorry}[happy] {to}it's {at}. This is your alarm." if to else f"{sorry}[happy] It's {at}. This is your alarm."
    if item.get("text"):
        t = you(item["text"])
        body = f"a reminder {t}" if re.match(r"(?:about|that) ", t, re.I) else f"a reminder: {t}"
    else:
        body = "here's the reminder you asked for"
    return f"{sorry}[warm] {(to + body)[:1].upper() + (to + body)[1:]}."


def title(item):
    return {"timer": "Timer done", "alarm": "Alarm", "reminder": "Reminder"}.get(item["kind"], "Reminder")
