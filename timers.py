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
LONGEST = 366 * 24 * 3600  # how far ahead (a year)
STALE = 12 * 3600          # missed by more than this (Pluto was off all day): dropped, not said
ASK_WINDOW = 30            # seconds to answer "For how long?" / "When should I remind you?"

NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40,
             "fifty": 50, "sixty": 60, "ninety": 90}
UNITS = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": 3600, "hr": 3600, "h": 3600, "day": 86400, "week": 604800}
UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
PART = re.compile(rf"(\d+(?:\.\d+)?) ?({UNIT})\b")
WEEK = "monday tuesday wednesday thursday friday saturday sunday".split()
WEEKDAY = "(?:" + "|".join(WEEK) + ")"
_PART = r"(?: morning| afternoon| evening| night)?"
TDAY = (rf"(?:today|tonight|(?:the )?day after tomorrow|tomorrow{_PART}|this (?:morning|afternoon|evening)|"
        rf"(?:(?:on|next|this|coming) )?{WEEKDAY}{_PART})")
MONTHS = "january february march april may june july august september october november december".split()
MONTH = "(?:" + "|".join(f"{m}" if len(m) < 5 else f"{m[:3]}(?:{m[3:]})?" for m in MONTHS) + ")"
DATE = rf"(?:(?:on )?(?:the )?(\d{{1,2}})(?:st|nd|rd|th)(?: (?:of )?({MONTH}))?|(?:on )?({MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?)"
DAY = "(?:" + TDAY + "|" + re.sub(r"\((?!\?)", "(?:", DATE) + ")"  # a day, however it's said: "tomorrow", "on Monday", "the 15th"
POLITE = re.compile(r"^(?:(?:hey|hi|okay|ok|pluto|please|can you|could you|would you|will you|just|kindly|i want you to|"
                    r"i need you to|go ahead and|so|and|also)\s+)+")
KINDS = {"timer": "timer", "timers": "timer", "reminder": "reminder", "reminders": "reminder", "alarm": "alarm", "alarms": "alarm",
         "job": "job", "jobs": "job", "schedule": "job", "schedules": "job"}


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
    wd = re.search(rf"\b(next )?({WEEKDAY})\b", s)
    days = 2 if "day after tomorrow" in s else 1 if re.search(r"\btomorrow\b", s) else \
        0 if re.search(r"\b(?:today|this (?:morning|afternoon|evening))\b", s) else None  # None: not said
    if wd and days is None:
        days = (WEEK.index(wd.group(2)) - now.weekday()) % 7
        days = 7 if wd.group(1) and days == 0 else days
    dt = re.search(rf"\b{DATE}\b", s) if days is None else None
    if dt:  # "on the 15th", "15th December", "December 15"
        on, month = int(dt.group(1) or dt.group(4)), dt.group(2) or dt.group(3)
        y, mo = now.year, next(i for i, x in enumerate(MONTHS, 1) if x.startswith(month[:3])) if month else now.month
        try:
            that = datetime.date(y, mo, on)
            while that < now.date():  # the next one there is
                y, mo = (y + 1, mo) if month else (y + mo // 12, mo % 12 + 1)
                that = datetime.date(y, mo, on)
        except ValueError:
            return None
        days, s = (that - now.date()).days, s[:dt.start()] + " " + s[dt.end():]
    night, late = bool(re.search(r"\b(?:tonight|night)\b", s)), bool(re.search(r"\b(?:evening|afternoon)\b", s))
    early = bool(re.search(r"\bmorning\b", s))
    part = (re.findall(r"\b(?:afternoon|evening)\b", s) or [""])[-1]
    s = re.sub(rf"\b{TDAY}\b|\bin the (?:morning|afternoon|evening)\b|\bat night\b|\b(?:at|by|on|for)\b", " ", s).strip()
    s = re.sub(r"\s+", " ", s)
    if not s:  # "tomorrow afternoon", "in the evening", with no hour: the one people mean, and it's said back
        s = "9 am" if early else "2 pm" if part == "afternoon" else "6 pm" if part == "evening" else "9 pm" if night else ""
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
    plain = not ap and h <= 12
    if ap:
        h = h % 12 + (12 if ap == "pm" else 0)
    elif night and h <= 12:
        h = h % 12 if h == 12 or h <= 4 else h + 12  # 12 at night is midnight, and "3 tonight" is 3 in the morning
    elif late and h < 12:
        h += 12
    elif early and h == 12:
        h = 0
    elif plain and not early and (days or 0) >= 1 and 1 <= h <= 6:
        h += 12  # "tomorrow at 5": in the afternoon
    sure = not plain or night or late or early
    one = datetime.timedelta(days=1)
    base = (now + (days or 0) * one).replace(hour=h % 24, minute=m, second=0, microsecond=0)
    if night and h < 5 and (days or 0) >= 1:
        base += one  # "tomorrow night at 12"
    if days is None:
        if sure or h >= 13 or h == 0:
            return base if base > now else base + one
        return next((c for c in (base, base + one / 2, base + one) if c > now), None)  # 'at 5': 5 or 17, next
    if base <= now and days == 0:
        if not sure and (base + one / 2).date() == base.date():
            base += one / 2  # "today at 5"
        elif night and h < 5:
            base += one
    return base if base > now else base + 7 * one if wd else None


def say_secs(n):
    n = int(round(n))
    if n >= 86400 and n % 86400 == 0:
        return f"{n // 86400} day" + ("s" if n > 86400 else "")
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
    far = (when.date() - now.date()).days > 6
    return t + when.strftime(" on %A") + (when.strftime(", ") + str(when.day) + when.strftime(" %B") if far else "")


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


EVERY = re.compile(r"\b(?:(?P<day>every ?day|each day|daily)|every (?P<part>morning|evening|night|afternoon)|every (?P<big>week|month)|"
                   r"(?P<wk>every weekday|(?:on )?weekdays)|(?:every|on) (?P<dow>" + "|".join(WEEK) + r")s(?=\s|$)|"
                   r"every (?P<dow1>" + "|".join(WEEK) + r")|every (?:(?P<n>\d+|half an|half|couple of|[a-z]+) )?(?P<unit>hours?|minutes?))\b")
LEAST = 300  # seconds between repeats
OFTEN = ("day", "weekday", "week", "month", *WEEK)


def find_every(t):
    """'every day', 'on Mondays', 'daily'... where it says how often (EVERY's match), or None where it's only part of a
    name or a question ('show me the daily news', 'is it open on Sundays?')."""
    m = EVERY.search(t)
    if not m:
        return None
    before, after, word = t[:m.start()].strip(), t[m.end():].strip(), m.group(0)
    asked = re.search(r"\b(?:remind me|wake me(?: up)?)\b", t)
    if word == "daily" and before and after and not re.match(r"(?:at|by) ", after) and not re.search(r"\b(?:remind me|wake me(?: up)?)$", before):
        return None
    if (word.startswith("on ") or word == "weekdays") and before and not asked and not re.search(r"\bat \d", t):
        return None
    return m


def with_part(rest, part):
    """'at 8' in a sentence about every morning / night: 'at 8 am' / 'at 8 pm' (12 to 4 at night is after midnight)."""
    def put(m):
        h = int(m.group(2))
        return f"{m.group(1)} {'am' if part == 'morning' or (part == 'night' and (h == 12 or h <= 4)) else 'pm'}"
    return re.sub(rf"\b((?:at|for|by) (\d{{1,2}})(?:[: ]\d{{2}})?)(?! ?(?:am|pm|\d|{UNIT}))(?: oclock)?\b", put, rest, count=1) if part else rest


def repeating(t):
    """'remind me every day at 8 to drink water' -> ('remind me at 8 to drink water', 'day'); None if it doesn't repeat.
    What repeats: 'day', 'weekday', 'monday'..., or a number of seconds ('every 2 hours')."""
    if not re.search(r"\b(?:remind|reminder|alarm|wake me)\b", t):
        return None
    m = find_every(t)
    if not m:
        return None
    g = m.groupdict()
    rest = re.sub(r"\s+", " ", t[:m.start()] + " " + t[m.end():]).strip()
    if g["unit"]:
        secs = duration(f"{g['n'] or 'one'} {g['unit']}".replace("half hour", "half an hour"))
        if not secs:
            return None
        secs = max(LEAST, secs)
        if not re.search(r"\bremind me\b", rest):
            return None  # "an alarm every hour" makes no sense
        return re.sub(r"\bremind me\b", f"remind me in {secs} seconds", rest, count=1), secs
    return with_part(rest, g["part"]), g["dow"] or g["dow1"] or g["big"] or ("weekday" if g["wk"] else "day")


# Jobs on a schedule: "every morning at 8, check my mail", "in 20 minutes, lock my laptop"
DOING = (r"(?:open|close|quit|launch|start|stop|set|turn|switch|mute|unmute|play|pause|check|read|send|message|search|google|find|look|lock|take|"
         r"show|tell me|give me|summari[sz]e|download|clean|empty|dim|brighten|increase|decrease|lower|raise|shut|put|delete|archive)")
# With the time at the end and no "every", only plainly "do this then" ("lock my laptop in 20 minutes"); "book a cab at 6" isn't
AT_THE_END = re.compile(r"(?:open|close|lock|mute|unmute|turn (?:on|off|up|down)|play|pause|resume|check|read|send|take a screenshot|shut)\b(?!.*\b(?:and|search|book|"
                        r"find|ticket|tickets|flights?|trains?|meeting|appointment|table|that|saying|says?|said|i'?ll|i'?m|i am|i will|we|we'?re|he|she|they|who|"
                        r"which|whether|if|what|what'?s|got|came|sent|saved|received|weather|calendar|free|match|movie|show|class|event|news|score|i|about|address|details|links?|invite|invitation|interview|exam|lecture|"
                        r"webinar|party|dinner|lunch|recording|traffic)\b)")
# The time may belong to the thing itself, not to when to do it ("at 5 put dentist on my calendar")
ABOUT_A_TIME = re.compile(r"(?:put|set|add|make|create|book|schedule)\b.*\b(?:calendar|meeting|event|appointment|call|reservation)\b")


def scheduled(t):
    """'every day at 8 check my mail' -> ('at 8 check my mail', 'day'); 'in 20 minutes lock my laptop' -> (the same, None);
    None if it's about a reminder, an alarm or a timer."""
    if re.search(r"\b(?:remind|reminder|reminders|alarm|alarms|timer|timers|wake me)\b", t):
        return None
    m = find_every(t)
    if not m:
        return None if EVERY.search(t) else (t, None)
    g, rest = m.groupdict(), re.sub(r"\s+", " ", t[:m.start()] + " " + t[m.end():]).strip()
    before = t[:m.start()].strip()
    if before and re.search(r"\b(?:how (?:many|much|often|long)|what|which|who|why|if|whether|when|people|babies)\b", t):
        return None  # "tell me how many people die every minute": a question, not something to keep doing
    if g["unit"] and before and re.match(r"(?:tell me|search|look up|find|show me|give me|google)\b", before):
        return None
    if g["unit"]:
        secs = duration(f"{g['n'] or 'one'} {g['unit']}".replace("half hour", "half an hour"))
        return (f"in {max(LEAST, secs)} seconds {rest}", max(LEAST, secs)) if secs else None
    if g["part"]:
        rest = with_part(rest, g["part"])
    else:  # "every weekday at 9": in the morning (Pluto says which, so it can be put right)
        rest = re.sub(r"\b(at (?:[5-9]|1[01])(?:[: ]\d{2})?)(?! ?(?:am|pm|\d))(?: oclock)?(?=\s|$)", r"\1 am", rest, count=1)
    return rest, g["dow"] or g["dow1"] or g["big"] or ("weekday" if g["wk"] else "day")


def every_words(every):
    """'every day', 'every weekday', 'every Monday', 'every 2 hours'."""
    if isinstance(every, int):
        return "every hour" if every == 3600 else f"every {say_secs(every)}"
    return "every " + (every.title() if every in WEEK else every)


def next_time(due, every, now):
    """When a repeating one is due next, after now."""
    if isinstance(every, int):
        return due + every * (int(max(0, now - due) // every) + 1)
    d = datetime.datetime.fromtimestamp(due)
    if every == "month":
        day = d.day
        while d.timestamp() <= now or d.timestamp() <= due:
            y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
            last = (datetime.date(y + m // 12, m % 12 + 1, 1) - datetime.timedelta(days=1)).day
            d = d.replace(year=y, month=m, day=min(day, last))
        return d.timestamp()
    if every == "week":
        while d.timestamp() <= now or d.timestamp() <= due:
            d += datetime.timedelta(days=7)
        return d.timestamp()
    for _ in range(400):
        d += datetime.timedelta(days=1)
        if d.timestamp() > now and right_day(d, every):
            return d.timestamp()
    return now + 86400


def right_day(d, every):
    return every in ("day", "week", "month") or (every == "weekday" and d.weekday() < 5) or (every in WEEK and d.weekday() == WEEK.index(every))


def job_words(text):
    """A job in Pluto's words: 'Read me my new mails' -> 'read you your new mails'."""
    t = you(text)
    return t[:1].lower() + t[1:] if not re.match(r"[A-Z]{2}", t) else t


def original(text, what):
    """'what' (found in the lower-cased words) as it was written in text, so names keep their capitals."""
    words = re.findall(r"[\w']+", what)
    if not words:
        return what
    m = re.search(r"\W+".join(map(re.escape, words)), text or "", re.I)
    return m.group(0) if m else what


def shown_day(day):
    """'monday' -> 'Monday', for saying it."""
    return re.sub(rf"\b({WEEKDAY}|{MONTH})", lambda x: x.group(0).title(), day)


# Words that don't say which one ("cancel the reminder to call Mom": it's "Mom")
NOT_NAMES = set("""the my a an for to at of about that this those these call in on and or am pm oclock o'clock timer timers reminder reminders alarm
alarms minute minutes hour hours second seconds min mins scheduled job jobs schedule set one ones please now take do get go me i it is tell read check""".split())


def clock_words(s):
    """Clock times said in a few words: 'for 7:30 am' -> [(7, 30, 'am')] ((hour on the 24-hour clock when am or pm was said)."""
    out = []
    for x in re.finditer(r"\b(\d{1,2})(?:[: ](\d{2}))? ?(am|pm|oclock)?\b(?! ?(?:minutes?|mins?|hours?|hrs?|seconds?|secs?))", s):
        h, m, ap = int(x.group(1)), int(x.group(2) or 0), x.group(3) if x.group(3) in ("am", "pm") else ""
        if h < 24 and m < 60:
            out.append((h % 12 + (12 if ap == "pm" else 0) if ap else h, m, ap))
    return out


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
                          x.get("kind") in ("timer", "alarm", "reminder", "job") and isinstance(x.get("due"), (int, float)) and
                          not isinstance(x.get("due"), bool) and isinstance(x.get("text", ""), str) and
                          isinstance(x.get("secs", 0), (int, float))][:MOST]
            for x in self.items:
                e = x.get("every")
                if e is not None and not (e in OFTEN if isinstance(e, str) else type(e) is int and e >= LEAST):
                    x.pop("every")  # unreadable: it comes once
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

    def add(self, kind, due, text="", secs=0, every=None):
        with self.lock:
            if len(self.items) >= MOST:
                return None
            item = {"id": uuid.uuid4().hex[:8], "kind": kind, "due": due, "text": text[:200], "secs": secs, "made": self.now()}
            if every:
                item["every"] = every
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

    def for_phone(self):
        """The one just set was asked for on your phone: it's told there too."""
        with self.lock:
            if self.items and self.now() - self.items[-1].get("made", 0) < 5:
                self.items[-1]["phone"] = True
                self._save()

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
        again = [{**x, "due": next_time(x["due"], x["every"], now)} for x in due if x.get("every")]
        if again:
            with self.lock:
                self.items += again
                self._save()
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
        self.waiting, self.every = None, ask.get("every") if ask else None
        try:
            return self._understand(t, text, now_dt, ask)
        finally:
            if self.waiting and self.every:
                self.waiting["every"] = self.every  # "remind me every day to drink water": "What time?"
                part = re.search(r"\bevery (morning|afternoon|evening|night)\b", t)  # ("8": in the morning, then)
                if part and not self.waiting.get("day"):
                    self.waiting["day"] = "at night" if part.group(1) == "night" else f"in the {part.group(1)}"
            self.every = None

    every = None  # what the one being set repeats ('day', 'monday', a number of seconds...), while its words are read

    def _understand(self, t, text, now_dt, ask):
        if ask:  # the answer to "For how long?" / "When should I remind you?"
            got = self._when(re.sub(r"^(?:in|for|after|at|it'?s|make it|set it for) ", "", t), now_dt,
                             timer=ask["kind"] == "timer", day=ask.get("day", ""))
            if got:
                return self._make(ask["kind"], got[0], ask.get("text", ""), now_dt, got[1])
            day = re.fullmatch(rf"(?:on |for )?({DAY})", t) if ask["kind"] != "timer" else None
            if day:  # "When should I remind you?" "Tomorrow."
                self.waiting = {**ask, "t": self.now(), "day": day.group(1)}
                return f"[curious] Sure. What time {shown_day(day.group(1))}?", "timer:ask"
        self.every = None
        gone = self._cancel(t, now_dt)  # ("cancel my daily reminder" isn't a new daily one)
        if gone:
            return gone
        again = repeating(t)
        if again:
            t, self.every = again
            for parse in (self._alarm, lambda t, now_dt: self._reminder(t, now_dt, text)):
                out = parse(t, now_dt)
                if out:
                    return out
            self.every = None
            return None  # not one Pluto can read: the brain puts it in other words
        for parse in (self._cancel, self._left, self._snooze, self._alarm, self._timer):
            out = parse(t, now_dt)
            if out:
                return out
        return self._reminder(t, now_dt, text) or self._job(t, now_dt, text)

    def _job(self, t, now_dt, text=""):
        """Something to do later, or again and again: "every day at 8 read me my new mails", "in 20 minutes lock my laptop"."""
        found = scheduled(t)
        if not found:
            return None
        rest, every = found
        got = do = None
        m = re.match(rf"(?P<when>(?:in|after|at|by|{TDAY})\b.*?) (?:please )?(?P<do>{DOING}\b.+)$", rest)
        if m and ABOUT_A_TIME.match(m.group("do")):
            return None
        if m:  # the time first
            got, do = self._when(re.sub(r"^(?:by|after) ", lambda x: {"by ": "at ", "after ": "in "}[x.group(0)], m.group("when")), now_dt), m.group("do")
        if got is None and (every or AT_THE_END.match(rest)):  # the time at the end
            for x in re.finditer(rf"\b(?:in|at|{TDAY})\b", rest):  # (the longest that makes a time: "tomorrow at 5", not "at 5")
                w = self._when(rest[x.start():], now_dt)
                if w is not None and re.match(DOING + r"\b", rest):
                    got, do = w, rest[:x.start()].strip()
                    break
        if do and re.search(r"\b(?:about|for|from|of|to|with|and|the|a|an|till|until)$", do):
            return None  # "send a message to Anu about tomorrow at 5": the time is part of it
        if got is None and isinstance(every, str) and re.match(DOING + r"\b.+", rest) and not re.match(r"(?:search|google|find|look|show|tell me)\b", rest) and \
                not re.search(r"\b(?:every ?day|daily) (?:by|from)\b", t):  # "every morning check my mail"
            self.every = every
            self.waiting = {"kind": "job", "text": original(text, rest), "t": self.now(), "day": ""}
            return "[curious] Sure. What time?", "timer:ask"
        if got is None or not do or len(do.split()) < 2:
            return None
        self.every = every
        return self._make("job", got[0], original(text, do), now_dt, got[1])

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
        due, every = self.now() + secs, self.every if kind != "timer" else None
        if isinstance(every, str):
            d = datetime.datetime.fromtimestamp(due)
            if not right_day(d, every):
                due = next_time(due, every, self.now())
        item = self.add(kind, due, text, int(secs) if kind == "timer" else 0, every)
        if not item:
            return "[calm] You already have twenty timers and reminders. Cancel some first.", "timer:full"
        at = say_time(now_dt + datetime.timedelta(seconds=secs), now_dt)
        if every:
            clock_at = (now_dt + datetime.timedelta(seconds=secs)).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
            often = every_words(every) + (f" at {clock_at}" if isinstance(every, str) else "")
            if kind == "alarm":
                return f"[happy] Alarm set for {often}. Keep the laptop on and awake for it.", "timer:alarm"
            if kind == "job":
                return f"[happy] Okay, {often} I'll {job_words(text)}.", "timer:job"
            return f"[happy] Okay, I'll remind you {often}" + (f" {about(text)}." if text else "."), "timer:remind"
        if kind == "timer":
            return (f"[happy] Okay, {text + ' timer' if text else 'timer'} set for {say_secs(secs)}, starting now.",
                    "timer:set")
        if kind == "alarm":
            return f"[happy] Alarm set for {at}. Keep the laptop on and awake for it.", "timer:alarm"
        when = f"in {say_secs(secs)}" if how == "in" and secs < 6 * 3600 else f"at {at}"
        if kind == "job":
            return f"[happy] Okay, {when} I'll {job_words(text)}.", "timer:job"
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
        hour = re.fullmatch(rf"(?:{TDAY} )?(?:at )?(\d{{1,2}})(?:[: ]\d{{2}})?(?: ?oclock)?", at)
        if hour and 1 <= int(hour.group(1)) <= 11 and not re.search(r"\b(?:tonight|night|evening|afternoon)\b", f"{day} {at}") and \
                (t.startswith("wake") or self.every or re.search(r"tomorrow|day\b", f"{day} {at}")):
            at += " am"  # "wake me up at 7", "an alarm for tomorrow at 5": the morning
        when = clock(f"{day} {at}", now_dt)
        if not when:
            return None
        return self._make("alarm", (when - now_dt).total_seconds(), "", now_dt, "at")

    def _reminder(self, t, now_dt, text=""):
        m = re.match(rf"(?:(?P<pre>(?:in|after) .+?|(?:at|by) .+?|{DAY}(?: (?:at|by) .+?)?) )?"
                     r"(?:remind me|set (?:me )?a reminder|add a reminder|create a reminder|give me a reminder|"
                     r"don'?t let me forget|do not let me forget)\b(?P<rest>.*)$", t)
        if not m:
            return None
        rest = m.group("rest").strip()
        if re.match(r"(?:of |what|who|where|why|how|which|when (?!to\b))", rest):
            return None  # "remind me what we talked about", "remind me of her name": a question, not a reminder
        got, what, on = None, "", ""  # on: the day, when only that was said ("remind me tomorrow to...")
        if m.group("pre"):
            got = self._when(m.group("pre"), now_dt)
            if got is None:
                if not re.fullmatch(DAY, m.group("pre")):
                    return None
                on = m.group("pre")
            what = re.sub(r"^to\b ?", "", rest)
        else:
            # "in 10 minutes to call Mom" / "at 6 pm to call Mom" / "to call Mom in 10 minutes" / "to put the cake in
            # the oven at 6": the time is at the start or at the end (the longest ending that makes a time: "tomorrow at
            # 5", never just its "at 5": 11 Dec, "call Mom tomorrow at 5" rang today)
            lead = re.match(rf"(?:(?P<w>(?:in|after|at|by|on|for|{DAY})\b.*?) )?(?P<what>(?:to|that|about)\b.*)$", rest)
            if lead and lead.group("w"):
                when = re.sub(r"^for ", "", lead.group("w"))
                got = self._when(when, now_dt)
                if got is not None or re.fullmatch(DAY, when):
                    what, on = re.sub(r"^to\b ?", "", lead.group("what")), "" if got else when
            if got is None and not on:
                body = re.sub(r"^to\b ?", "", rest)
                for x in re.finditer(rf"\b(?:in|after|at|by|on|{DAY})\b", body):
                    w = self._when(body[x.start():], now_dt)
                    if w is not None:
                        got, what = w, body[:x.start()].strip()
                        break
                else:
                    what = body
                    if re.fullmatch(r"(?:in|after|at|by) .+", rest):  # "remind me at blah": a time that didn't parse
                        return None
        what = original(text, re.sub(r"\s+(?:please|okay)$", "", what).strip(" ,"))
        if re.search(r"\b(?:next (?:week|month|year)|every year|\d{1,2}(?:st|nd|rd|th))\b", what, re.I):
            return None  # a date it can't read: never set for the wrong day
        if got is None and re.search(r"\bwhen\b", what, re.I):
            return None  # "on the day when the bus is": the brain may know when that is, from what you talked about
        if got is None:
            day = re.search(rf"\s*\b({DAY})$", what, re.I) if not on else None
            if day:
                what, on = what[:day.start()].strip(), day.group(1).lower()
            self.waiting = {"kind": "reminder", "text": what, "t": self.now(), "day": on}
            return (f"[curious] Sure. What time {shown_day(on)}?" if on else "[curious] Sure. When should I remind you?"), "timer:ask"
        return self._make("reminder", got[0], what, now_dt, got[1])

    def _cancel(self, t, now_dt):
        m = re.fullmatch(r"(?:cancel|stop|delete|remove|clear|turn off|end|kill|forget|never ?mind)(?P<all> all| every)?(?: of)?"
                         r"(?: the| my| that| this| those| these)?(?: (?P<label>[a-z0-9:' ]{1,40}?))? (?:scheduled )?(?P<kind>timers?|reminders?|alarms?|jobs?|schedules?)"
                         r"(?: (?P<link>for|about|to|at|that) (?P<about>.+))?", t)
        if not m:
            return self._cancel_doing(t)
        kind = KINDS[m.group("kind")]
        mine, said = self.pending(kind), f"{m.group('label') or ''} {m.group('about') or ''}".strip()
        words = set(re.findall(r"[a-z0-9']+", said)) - NOT_NAMES
        on = re.search(r"\b(today|tonight|tomorrow)(?:'s)?\b", said)
        if on and not m.group("all"):  # "cancel tomorrow's alarm"
            then = now_dt.date() + datetime.timedelta(days=1 if on.group(1) == "tomorrow" else 0)
            mine = [x for x in mine if datetime.datetime.fromtimestamp(x["due"]).date() == then] or mine
        if re.search(r"\b(?:next|first)\b", said):
            mine = sorted(mine, key=lambda x: x["due"])[:1]
        words -= {"today", "tonight", "tomorrow", "today's", "tonight's", "tomorrow's", "next", "first", "last", "latest", "current"}
        secs, times = duration(m.group("about") or "") or duration(m.group("label") or ""), clock_words(said)
        if kind in ("alarm", "timer") and self.last and self.last[0]["kind"] == kind and self.now() - self.last[1] < 300 and \
                not words and not secs and not times and not m.group("all"):
            x, self.last = self.last[0], None  # it's ringing now: that's what you mean, not the next one
            again = next((y for y in mine if y["id"] == x["id"]), None)
            at = say_time(datetime.datetime.fromtimestamp(again["due"]), now_dt) if again else ""
            return "[calm] Okay." + (f" The next one is at {at}. To end it for good, say cancel my daily {kind}." if again else ""), "timer:quiet"
        if kind == "job" and not mine:
            return None  # ("cancel the job": the one it's doing now)
        if not mine:
            return f"[calm] You don't have any {kind}s right now.", "timer:none"

        def score(x):
            at = datetime.datetime.fromtimestamp(x["due"])
            n = len(words & set(re.findall(r"[a-z0-9']+", x.get("text", "").lower())))
            n += 5 if secs and x.get("secs") == secs else 0
            n += 5 if any((at.hour == h or (not ap and at.hour % 12 == h % 12)) and at.minute == mi for h, mi, ap in times) else 0
            return n + (1 if x.get("every") and words & {"daily", "every", "day", "weekly", "repeating", "regular", "morning", "night"} else 0)
        best = max(score(x) for x in mine)
        named = bool(words or secs or times)
        if named and not best:
            return f"[calm] I don't have that one. {self._left(f'what {kind}s do i have' if kind != 'job' else 'what is scheduled', now_dt)[0][7:]}", "timer:none"
        if m.group("all") or m.group("kind").endswith("s"):
            gone = [x for x in mine if score(x)] if named else mine
        elif named:
            gone = [max((x for x in mine if score(x) == best), key=lambda x: x["made"])]
        else:
            gone = [max(mine, key=lambda x: x["made"])]  # "the timer": the one set last
        self.remove(gone)
        if len(gone) > 1:
            return f"[calm] Okay, cancelled all {len(gone)} {kind}s.", "timer:cancel"
        x = gone[0]
        what = (f"the job: {job_words(x['text'])}" if kind == "job" else
                f"your {x['text']} timer" if kind == "timer" and x.get("text") else
                f"your {timer_name(x['secs'])} timer" if kind == "timer" and x.get("secs") else
                f"the reminder {about(x['text'])}" if x.get("text") else f"your {kind}")
        if kind == "alarm":
            what = "your " + datetime.datetime.fromtimestamp(x["due"]).strftime("%I:%M %p").lstrip("0").replace(":00 ", " ") + " alarm"
        return f"[calm] Okay, cancelled {what}.", "timer:cancel"

    def _cancel_doing(self, t):
        """"Stop reminding me to drink water", "stop checking my mail every morning": that one, if there is one."""
        m = re.fullmatch(r"(?:please )?(?:stop|quit|don'?t|do not)(?: (?P<how>remind(?:ing)? me)| (?P<verb>[a-z]+ing))(?: (?:to|about|that))?(?: (?P<what>.+?))?"
                         r"(?: every .*| daily| any ?more| again)*", t)
        if not m:
            return None
        words = set(re.findall(r"[a-z0-9']+", f"{m.group('verb') or ''} {m.group('what') or ''}")) - NOT_NAMES
        if m.group("verb") and not re.search(r"\b(?:every|daily|any ?more|again)\b", t):
            return None  # "stop playing music": what's going on now, not the daily job
        if m.group("how") and not words and not (t.startswith(("stop", "quit")) or (self.last and self.now() - self.last[1] < 300)):
            return None  # "don't remind me!"
        mine =[x for x in self.pending("reminder" if m.group("how") else "job") if m.group("how") or x.get("every")]
        hits = [x for x in mine if words & set(re.findall(r"[a-z0-9']+", x.get("text", "").lower()))] if words else mine[:1] if len(mine) == 1 else []
        if not hits:
            return None
        self.remove(hits[:1])
        return f"[calm] Okay, I won't {'remind you ' + about(hits[0]['text']) if m.group('how') else job_words(hits[0]['text'])} any more.", "timer:cancel"

    def _left(self, t, now_dt):
        if not re.fullmatch(r"(?:how much|how long)(?: time)?(?: is| do i have)? (?:left|remaining)(?: (?:on|in|for) (?:the|my) .*)?|"
                            r"(?:what|which|list|show me|tell me|read)(?: are| is)?(?: all)?(?: of)?(?: my| the)? (?:timers?|reminders?|"
                            r"alarms?|scheduled jobs?|schedules?)(?: do i have)?(?: set| on)?|(?:do i have|are there|is there) any (?:timers?|reminders?|"
                            r"alarms?|scheduled jobs?|schedules?)(?: set| on)?|any (?:timers|reminders|alarms)|(?:what|which) (?:timers?|reminders?|alarms?)"
                            r"(?: are| is)? (?:set|on|running|left)|what(?:'s| is)? scheduled", t):
            return None
        kind = "job" if "schedule" in t else next((KINDS[k] for k in re.findall(r"timers?|reminders?|alarms?", t)), None)
        mine = self.pending(kind)
        if not mine:
            return f"[calm] You don't have {'anything scheduled' if kind == 'job' else 'any ' + (kind + 's' if kind else 'timers or reminders')} right now.", "timer:none"
        named = re.search(r"\b(?:on|in|for) (?:the|my) (.+?)(?: (?:timer|reminder|alarm)s?)?$", t)
        label = named.group(1) if named and named.group(1) not in ("timer", "timers", "reminder", "reminders", "alarm",
                                                                    "alarms") else ""
        only = [x for x in mine if label and label in ((x.get("text") or "").lower() or timer_name(x.get("secs") or 0))]
        mine = only or mine  # "on the pasta timer": just that one (a name that fits none: all of them)
        now = self.now()
        said = []
        for x in mine[:4]:
            left = say_left(x["due"] - now)
            at = datetime.datetime.fromtimestamp(x["due"])
            if x["kind"] == "job":
                when = (every_words(x["every"]) + (at.strftime(" at %I:%M %p").replace(" 0", " ").replace(":00 ", " ") if isinstance(x["every"], str) else "")
                        if x.get("every") else "at " + say_time(at, now_dt))
                said.append(f"{when}, I {job_words(x['text'])}")
            elif x["kind"] == "timer":
                said.append(f"{left} left on your " +(f"{x['text']} timer" if x.get("text") else
                                                       f"{timer_name(x['secs'])} timer" if x.get("secs") else "timer"))
            elif x.get("every"):
                often = every_words(x["every"])
                if isinstance(x["every"], str):
                    often += datetime.datetime.fromtimestamp(x["due"]).strftime(" at %I:%M %p").replace(" 0", " ").replace(":00 ", " ")
                said.append(f"{often}, " + ("an alarm" if x["kind"] == "alarm" else "a reminder") +
                            (f" {about(x['text'])}" if x.get("text") else ""))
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
    return {"timer": "Timer done", "alarm": "Alarm", "reminder": "Reminder", "job": "Scheduled job"}.get(item["kind"], "Reminder")
