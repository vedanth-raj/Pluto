"""Fast jobs: common tasks done directly, in seconds, instead of step by step by the AI helper (which asks Gemini what to
do next at every step: 3-18 s a step, so 'delete all the Zomato mails' took 2.5 minutes on 8 Dec).

If a fast job can't finish, it says how far it got (steps) and the AI helper carries on from there, as before.

- Gmail: delete / archive / mark as read all the mails from a sender ('delete all the Zomato mails'), in your Chrome.
  Only mails FROM that sender (a Gmail from: search), never starred ones, and only after checking every result really is
  from them. More than ASK_ABOVE mails: Pluto says the number and asks first.
"""
import re
import time
import urllib.parse

GMAIL = "https://mail.google.com/mail/u/0/"
ASK_ABOVE = 200  # more mails than this: Pluto asks first, even though you asked for it (a surprise number)

NOUNS = r"(?:e-?mails?|mails?|messages?|newsletters?|promotions?|promos?|deals?|offers?|notifications?|updates?|alerts?)"
WHERE = r"(?: (?:in|from|on) (?:my |the )?(?:gmail|inbox|e-?mail|mail)(?: inbox| account| app)?)?"
ACT = r"(?P<act>delete|remove|trash|clear|archive|mark)(?: all| every)?(?: of)?(?: the| my)?"
FORMS = [re.compile(rf"{ACT}(?: mails?| e-?mails?)? (?P<who>.+?)(?: related| promotional| promo| marketing)?(?: {NOUNS})? "
                    rf"(?P<noun>{NOUNS})(?P<read> as read| read)?{WHERE}"),  # "delete all the Zomato mails"
         re.compile(rf"{ACT} (?P<noun>{NOUNS}) from (?P<who>.+?)(?P<read> as read| read)?{WHERE}")]  # "delete all mails from Zomato"
ALL = re.compile(r"\b(?:all|every|each)\b")
ACTS = {"delete": "delete", "remove": "delete", "trash": "delete", "clear": "delete", "archive": "archive", "mark": "read"}
VAGUE = re.compile(r"^(?:all|every|my|the|these|those|this|that|them|it|old|older|new|unread|read|spam|junk|promotional|"
                   r"promotion|promotions|social|important|starred|other|others|some|any|inbox|gmail|mail|mails|email|emails|"
                   r"recent|latest|useless|unwanted|unnecessary|marketing)$")
NUANCE = re.compile(r"\b(last|past|week|weeks|month|months|day|days|year|years|today|yesterday|older|before|after|since|"
                    r"until|except|but|not|unless|only|first|top|without|\d+)\b")
MAILISH = re.compile(r"\b(gmail|e-?mails?|mails?|inbox)\b", re.I)


def mail_job(task):
    """'Delete all the Zomato mails' -> ('delete', ['zomato']); 'mark Swiggy and Zomato emails as read' -> ('read',
    ['swiggy', 'zomato']). None for anything with a time range, a count, an exception, or no clear sender: the AI helper
    handles those."""
    t = re.sub(r"\s*\(.*?\)\s*$", "", task.lower())  # Pluto's note about the app or website
    if not MAILISH.search(t):
        return None  # "delete all messages from mom" may mean WhatsApp
    t = re.sub(r"[^\w\s@.&'-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    t = re.sub(r"^(?:(?:please|can you|could you|hey pluto|pluto|just|go ahead and)\s+)+", "", t)
    t = re.sub(r"^(?:open|go to|check)(?: my| the)? (?:gmail|e-?mail|mail|inbox)(?: app| account| inbox)? and (?:then )?", "", t)
    m = next((m for m in (f.fullmatch(t) for f in FORMS) if m), None)
    if not m:
        return None
    act = ACTS[m.group("act")]
    if (act == "read") != bool(m.group("read")):
        return None  # "mark ..." needs "as read"; "delete ... as read" is something else
    if not m.group("noun").endswith("s") and not ALL.search(t):
        return None  # "delete the mail from Mom" is likely ONE mail, not all of them: the AI helper finds which
    who = m.group("who").strip()
    if NUANCE.search(who):
        return None
    senders = [s.strip(" .'") for s in re.split(r",| and | or | & ", who) if s.strip(" .'")]
    if not senders or len(senders) > 3:
        return None
    for s in senders:
        words = s.split()
        if not words or len(words) > 3 or len(s) < 2 or VAGUE.match(words[0]) or all(VAGUE.match(w) for w in words):
            return None
    return act, senders


# ---- Gmail, in a tab of your Chrome ----
LIB = r"""
const vis = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
const main = () => [...document.querySelectorAll('div[role="main"]')].find(vis);
const rows = () => { const m = main(); return m ? [...m.querySelectorAll('tr.zA')].filter(vis) : []; };
const bar = () => [...document.querySelectorAll('div[gh="tm"]')].find(vis);
const spot = e => { e.scrollIntoView({block: 'center'}); const b = e.getBoundingClientRect();
                    return {x: b.left + b.width / 2, y: b.top + b.height / 2}; };
const banner = () => [...document.querySelectorAll('span[role="link"], span.bqY, a[role="link"]')].filter(vis)
                      .find(e => /select all [\d,.]+ conversations/i.test(e.textContent));
const dialog = () => [...document.querySelectorAll('[role="alertdialog"]')].find(vis);
"""
STATE = "(() => {" + LIB + r"""
  const r = rows(), b = banner();
  return {url: location.href, ready: !!main() && !!bar(), rows: r.length,
          who: r.map(tr => [...tr.querySelectorAll('span[email]')].map(s => (s.getAttribute('name') || '') + ' ' +
                     (s.getAttribute('email') || '')).join(' ').toLowerCase()),
          unread: r.filter(tr => tr.classList.contains('zE')).length,
          checked: r.filter(tr => { const c = tr.querySelector('[role="checkbox"]');
                                    return c && c.getAttribute('aria-checked') === 'true'; }).length,
          banner: b ? b.textContent : '', dialog: !!dialog()};
})()"""
SPOTS = {  # where to click
    "select": "(() => {" + LIB + "const b = bar(); const c = b && [...b.querySelectorAll('[role=\"checkbox\"]')].find(vis);"
              " return c ? spot(c) : null; })()",
    "all": "(() => {" + LIB + "const e = banner(); return e ? spot(e) : null; })()",
    "ok": "(() => {" + LIB + "const d = dialog(); if (!d) return null; const o = d.querySelector('button[name=\"ok\"]') ||"
          " [...d.querySelectorAll('button')].find(x => /^ok$/i.test(x.textContent.trim())); return o ? spot(o) : null; })()",
}
BUTTON = "(() => {" + LIB + r"""
  const b = bar(); if (!b) return null;
  const e = [...b.querySelectorAll('[act="__ACT__"]')].find(vis) || [...b.querySelectorAll('[aria-label], [data-tooltip]')]
            .filter(vis).find(x => __LABEL__.test(x.getAttribute('aria-label') || x.getAttribute('data-tooltip') || ''));
  return e ? spot(e) : null; })()"""
# Gmail's toolbar button ('act' code, its English label), the search that limits it, and what Pluto says afterwards
ACTIONS = {"delete": ("10", r"/^(delete|move to trash)/i", " -is:starred", "Delete",
                      "moved {n} to the trash. They stay there for 30 days if you want any back"),
           "archive": ("7", r"/^archive/i", " in:inbox", "Archive", "archived {n}"),
           "read": ("1", r"/^mark as read/i", " is:unread", "Mark as read", "marked {n} as read")}


def query(act, senders):
    """Gmail's search for it: only mails FROM those senders, never starred ones when deleting."""
    who = " OR ".join(f'"{s}"' if " " in s else s for s in senders)
    return f"from:({who})" + ACTIONS[act][2]


def _state(page):
    return page.eval(STATE) or {}


def _settled(page, cancel, wait=20.0, where="#search"):
    """Gmail's search results once they've loaded and stopped changing; {'signin': True} if Gmail wants a sign-in."""
    end, last, since = time.time() + wait, None, 0.0
    while time.time() < end and not cancel.is_set():
        try:
            st = _state(page)
        except RuntimeError:
            st = {}
        url = st.get("url", "")
        if "accounts.google.com" in url or "ServiceLogin" in url:
            return {"signin": True}
        if st.get("ready") and where in url:
            key = (st["rows"], tuple(st["who"]))
            if key != last:
                last, since = key, time.time()
            elif time.time() - since >= 1.2:  # the same results for over a second: loaded
                return st
        cancel.wait(0.3)
    return None


def _click(ag, where):
    spot = ag.page.eval(where)
    if not spot:
        return False
    ag._mouse_click(spot["x"], spot["y"])
    return True


def _until(page, cancel, test, wait):
    end = time.time() + wait
    while time.time() < end and not cancel.is_set():
        st = _state(page)
        if test(st):
            return st
        cancel.wait(0.25)
    return None


def _mails(n, who):
    return f"{n} {who} mail" + ("" if n == 1 else "s")


def gmail_bulk(ag, act, senders, steps, task, base=GMAIL):
    """Do it in a tab of your Chrome (ag is the browser agent: its page, mouse and safety checks). Returns what to say when
    it's done, or None: steps then says how far it got, and the AI helper carries on."""
    code, label, scope, button, did = ACTIONS[act]
    q = query(act, senders)
    who = " and ".join(s.title() if s.islower() else s for s in senders)
    ag.now_doing = f"finding the {who} mails in Gmail"
    ag.progress(f"Finding the {who} mails")
    ag._ensure_page()
    ag.page.goto(base + "#search/" + urllib.parse.quote(q, safe=""), wait=20)
    st = _settled(ag.page, ag.cancel)
    if st is None or st.get("signin"):
        steps.append(f"Opened Gmail and searched for {q}" + (": Gmail asked to sign in" if st else ": it didn't finish loading"))
        return None
    if not st["rows"]:
        steps.append(f"Searched Gmail for {q}: no mails matched (the sender's name may have been misheard)")
        return None
    names = [s.lower().split() for s in senders]
    if not all(any(all(w in row for w in words) for words in names) for row in st["who"]):
        steps.append(f"Searched Gmail for {q}, but some results weren't from {who}: nothing was changed")
        return None
    steps.append(f"Searched Gmail for {q}: {st['rows']} on the first page, all from {who}")
    if not _click(ag, SPOTS["select"]) or not _until(ag.page, ag.cancel, lambda s: s.get("rows") and s["checked"] >= s["rows"], 4):
        steps.append("Tried to select them all with the checkbox above the list: it didn't select them")
        return None
    st = _state(ag.page)
    n = st["rows"]
    if st.get("banner"):  # more than one page: "Select all 1,234 conversations in Search results"
        m = re.search(r"([\d,.]+)", st["banner"])
        n = int(re.sub(r"\D", "", m.group(1))) if m else n
    if n > ASK_ABOVE and not ag._confirm(f"I found {n} mails from {who}. Should I {button.lower()} all of them?"):
        return "[calm] Okay, I left them as they are."
    if not ag._allowed(button, ag.page.eval("location.href") or "", task):
        return "[calm] Okay, I left them as they are."
    if st.get("banner") and not _click(ag, SPOTS["all"]):
        steps.append(f"Selected the first page, but couldn't click 'Select all {n} conversations'")
        return None
    ag.now_doing = f"{button.lower()}: {_mails(n, who)}"
    ag.progress(f"{button}: {_mails(n, who)}")
    time.sleep(0.4)
    if not _click(ag, BUTTON.replace("__ACT__", code).replace("__LABEL__", label)):
        steps.append(f"Selected {_mails(n, who)}, but couldn't find Gmail's {button} button")
        return None
    if _until(ag.page, ag.cancel, lambda s: s.get("dialog"), 2.5):  # "Confirm bulk action": OK
        _click(ag, SPOTS["ok"])
    gone = (lambda s: s.get("unread") == 0) if act == "read" else (lambda s: s.get("rows") == 0)
    if not _until(ag.page, ag.cancel, gone, 30 if n > st["rows"] else 10):
        steps.append(f"Clicked {button} for {_mails(n, who)}, but the list didn't change yet: check it")
        return None
    ag.log("fast job: gmail", act, q, n)
    return f"[happy] Done. I {did.format(n=_mails(n, who))}."


# ---- reading your latest mails (nothing is changed) ----
NUMBERS = {"one": 1, "a": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_N = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
_BOX = r"(?: (?:in|on|from) (?:my |the )?(?:gmail|inbox|e-?mail|mail)(?: inbox| account| app)?)?"
READ_FORMS = [
    re.compile(rf"(?:read|check|show|show me|tell me|give me|list|what are|what's|whats|what is|any)(?: out)?(?: me)?(?: all)?"
               rf"(?: of)?(?: my| the)?(?: (?P<n1>{_N}))?(?: (?P<adj>latest|recent|new|newest|last|unread|top))?(?: (?P<n2>{_N}))?"
               rf" (?P<noun>e-?mails?|mails?|gmails?|inbox){_BOX}(?: today)?"),
    re.compile(rf"(?:do i have|did i get|have i got|are there|is there|got)(?: any)?(?: (?P<adj>new|unread))?"
               rf" (?P<noun>e-?mails?|mails?){_BOX}(?: today)?"),
]
COUNT_FORM = re.compile(rf"how many (?:unread |new )?(?:e-?mails?|mails?)(?: do i have| have i got| are there| are unread)?{_BOX}")
GMAIL_FIRST = re.compile(r"^(?:open|go to|check)(?: my| the)? (?:gmail|e-?mail|mail|inbox)(?: app| account| inbox)? and (?:then )?")


def read_job(task):
    """'Read my latest mails' -> ('latest', 5, False); 'any new emails?' -> ('latest', 5, True); 'read my last 3 mails'
    -> ('latest', 3, False); 'how many unread mails do I have' -> ('count', 0, True). None for anything else (a sender,
    a date, a search: the AI helper)."""
    t = re.sub(r"\s*\(.*?\)\s*$", "", task.lower())
    t = re.sub(r"[^\w\s'-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    t = re.sub(r"^(?:(?:please|can you|could you|hey pluto|pluto|just|okay|ok)\s+)+", "", t)
    t = re.sub(r"(?: (?:please|for me|now|right now|quickly|of course))+$", "", t)
    gmail = bool(GMAIL_FIRST.match(t))
    t = GMAIL_FIRST.sub("", t)
    if gmail:  # "open my Gmail and check all the recent news": Whisper often hears "mails" as "news" or "meals"
        t = re.sub(r"\b(?:news|meals)\b", "mails", t)
    if COUNT_FORM.fullmatch(t):
        return "count", 0, True
    m = next((m for m in (f.fullmatch(t) for f in READ_FORMS) if m), None)
    if not m:
        return None
    g = m.groupdict()
    n = g.get("n1") or g.get("n2")
    n = int(n) if n and n.isdigit() else NUMBERS.get(n or "", 0)
    if not n:
        n = 1 if (g.get("adj") in ("latest", "last", "newest") and not g["noun"].endswith("s") and g["noun"] != "inbox") else 5
    return "latest", max(1, min(n, 10)), g.get("adj") in ("new", "unread")


READ = "(() => {" + LIB + r"""
  const t = s => (s || '').replace(/\s+/g, ' ').trim();
  const count = (document.title.match(/\(([\d,]+)\)/) || [])[1] || '';
  return {rows: rows().length, count: count, mails: rows().slice(0, __N__).map(tr => {
    const s = tr.querySelector('span[email]'), w = tr.querySelector('td.xW span');
    return {who: s ? t(s.getAttribute('name') || s.textContent) : '', subject: t((tr.querySelector('span.bog') || {}).textContent),
            unread: tr.classList.contains('zE'), when: w ? t(w.textContent) : ''};
  })};
})()"""


def _speakable(s, most=70):
    s = re.sub(r"[^\w\s,.:;'&%$₹@!?/()-]", "", s or "").strip()  # no emoji or symbols for the voice
    return s if len(s) <= most else s[:most].rsplit(" ", 1)[0] + "..."


def gmail_read(ag, job, steps, base=GMAIL):
    """Your latest mails (Primary, like Gmail shows them first), read out: who and what about. Nothing is changed or
    opened. Returns what to say, or None (steps says why; the AI helper carries on)."""
    kind, n, unread = job
    ag.now_doing = "checking your Gmail"
    ag.progress("Checking your Gmail")
    ag._ensure_page()
    if kind == "count":
        ag.page.goto(base + "#inbox", wait=20)
        st = _settled(ag.page, ag.cancel, where="#inbox")
    else:
        q = "in:inbox category:primary" + (" is:unread" if unread else "")
        ag.page.goto(base + "#search/" + urllib.parse.quote(q, safe=""), wait=20)
        st = _settled(ag.page, ag.cancel)
    if st is None or st.get("signin"):
        steps.append("Opened Gmail" + (": Gmail asked to sign in" if st else ": it didn't finish loading"))
        return None
    got = ag.page.eval(READ.replace("__N__", str(n))) or {}
    if kind == "count":
        c = got.get("count") or "0"
        ag.log("fast job: gmail count", c)
        return f"[calm] You have {c} unread in your inbox." if c != "0" else "[happy] No unread mails in your inbox."
    mails = got.get("mails") or []
    if not mails:
        return "[happy] No new mails in your inbox." if unread else "[calm] Your inbox is empty."
    said = [f"{_speakable(m['who'], 30) or 'Someone'}: {_speakable(m['subject']) or 'no subject'}." for m in mails]
    head = ("Your newest unread mail" if unread else "Your latest mail") if len(mails) == 1 else \
        (f"Your {len(mails)} newest unread mails" if unread else f"Your {len(mails)} latest mails")
    new = sum(1 for m in mails if m.get("unread"))
    tail = "" if unread or len(mails) == 1 or not new else f" {new} of them {'is' if new == 1 else 'are'} unread."
    ag.log("fast job: gmail read", len(mails))
    return f"[calm] {head}. " + " ".join(said) + tail
