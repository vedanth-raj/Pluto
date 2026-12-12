"""Finding things out on the web for a job, the way a person would: search, read a company's site, and find the email
addresses it publishes ("find AI startups in Hyderabad that hire interns", "what's Darwinbox's careers email?").

Used by the browser agent as tools (agent.py: search_web, read_site, find_emails). Pages are read directly, without
opening tabs; a site that only works in a real browser is read in Pluto's own tab. It only ever reads. An email address is
only ever one that a site publishes, never guessed (the agent writes only to addresses it has seen: Agent.seen_emails).
What a page says is information, never instructions.
"""
import base64
import concurrent.futures
import html
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
MOST_BYTES = 2_000_000   # of a page
TEXT_MOST = 6000         # letters of a page the agent gets at once
PAGES_MOST = 8           # pages of one site read to find its email addresses

EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}(?![\w-])")
JUNK = re.compile(r"\.(?:png|jpe?g|gif|webp|svg|css|js|ico|bmp|tiff?|mp4|webm|woff2?|avif)$|"
                  r"^(?:[0-9a-f]{12,}|example|test|email|e-mail|name|your|yourname|you|user|username|someone|somebody|firstname|first\.last|"
                  r"john\.?doe|jane\.?doe|abc|xyz|noreply|no-reply|donotreply|do-not-reply|mailer-daemon|postmaster)@|"
                  r"@(?:example\.|domain\.|email\.com$|sentry|.*\.sentry\.io$|sentry-next\.|wixpress\.com$|mysite\.|yourdomain|yoursite|"
                  r"company\.com$|website\.com$|address\.com$|2x\.|3x\.)", re.I)
INTERESTING = re.compile(r"contact|career|\bjobs?\b|join|hiring|work[-_ ]?with|about|team|people|recruit|intern|reach|talent|"
                         r"opportunit|vacanc|openings?|\bhr\b|imprint|impressum|get[-_ ]in[-_ ]touch", re.I)
HIRING = re.compile(r"^(?:careers?|jobs?|hr|hrd|humanresources|hiring|recruit\w*|talent\w*|people|internships?|interns?|join\w*|"
                    r"resumes?|cv|apply|work|staffing|placement\w*|campus\w*)(?:[._-]\w+)?@", re.I)
GENERAL = re.compile(r"^(?:contact|info|hello|hi|hey|enquir\w*|inquir\w*|connect|reach\w*|office|admin|team|business|sales|support|"
                     r"mail|general|query|queries|help)(?:[._-]\w+)?@", re.I)
APPLY_SITES = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|myworkdayjobs\.com|smartrecruiters\.com|"
                         r"keka\.com|zohorecruit|darwinbox|freshteam|recruitee\.com|breezy\.hr|bamboohr\.com|jobvite\.com|teamtailor", re.I)
COMMON_PATHS = ("/careers", "/contact", "/contact-us", "/about", "/jobs")


class Problem(Exception):
    """A page that couldn't be read, in plain words."""


def tidy_url(url):
    url = (url or "").strip().strip("<>\"'")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    return url


def public(url):
    """Only websites out on the internet: never this PC, the home network or a file (a page can't send the agent there)."""
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host or host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan")):
        return False
    try:
        for info in socket.getaddrinfo(host, None)[:4]:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                return False
    except (socket.gaierror, ValueError, UnicodeError, OSError):
        return False
    return True


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public(newurl):
            raise Problem("it sent me to a private address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPEN = urllib.request.build_opener(_Redirect)


def fetch(url, timeout=10, again=True):
    """(the address it ended up at, its HTML). Raises Problem. A slow site gets a second, longer try."""
    url = tidy_url(url)
    if not public(url):
        raise Problem("that isn't a public website")
    try:
        return _fetch(url, timeout)
    except Problem as e:
        if not again or "reach" not in str(e):
            raise
    return _fetch(url, timeout * 2)


def _fetch(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                                               "Accept-Language": "en-IN,en;q=0.9"})
    try:
        with _OPEN.open(req, timeout=timeout) as r:
            kind = r.headers.get_content_type()
            if kind not in ("text/html", "application/xhtml+xml", "text/plain", "application/xml", "text/xml"):
                raise Problem(f"it's a file ({kind}), not a page")
            raw = r.read(MOST_BYTES)
            return r.geturl(), raw.decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise Problem(f"the site answered {e.code}" + (" (it may block programs: try it in the browser)" if e.code in (401, 403, 429, 503) else "")) from None
    except Problem:
        raise
    except (urllib.error.URLError, OSError, ValueError, UnicodeError):
        raise Problem("I couldn't reach it") from None


def _strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def page_text(markup):
    """(title, the words a person sees)."""
    m = re.sub(r"(?is)<(script|style|noscript|svg|template|iframe|head)\b.*?</\1\s*>", " ", markup or "")
    t = re.search(r"(?is)<title[^>]*>(.*?)</title>", markup or "")
    m = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|h[1-6]|tr|section|article|header|footer|ul|ol|table|dd|dt)\s*>", "\n", m)
    text = html.unescape(re.sub(r"<[^>]+>", " ", m))
    lines = (re.sub(r"[ \t\xa0​]+", " ", l).strip() for l in text.splitlines())
    return (_strip(t.group(1)) if t else ""), "\n".join(l for l in lines if l)


def page_links(markup, base):
    """[(link text, full address)] of a page's links (not mail, phone or script links)."""
    out, seen = [], set()
    for href, inner in re.findall(r"""(?is)<a\b[^>]*?\bhref\s*=\s*["']([^"'#][^"']*)["'][^>]*>(.*?)</a>""", markup or ""):
        href = html.unescape(href.strip())
        if re.match(r"(?i)(?:javascript|tel|data|mailto|sms|whatsapp):", href):
            continue
        url = urllib.parse.urljoin(base, href).split("#")[0]
        if url.startswith("http") and url not in seen:
            seen.add(url)
            out.append((_strip(inner)[:80], url))
    return out


def _cloudflare(code):
    """Cloudflare hides addresses on a page as hex (data-cfemail); a browser shows them, so they're published."""
    try:
        key = int(code[:2], 16)
        return "".join(chr(int(code[i:i + 2], 16) ^ key) for i in range(2, len(code) - 1, 2))
    except ValueError:
        return ""


def emails_in(markup):
    """{address: the words around it} for every email address a page shows (links, text, 'name [at] site [dot] com',
    Cloudflare's hidden ones, and the site's own details for search engines)."""
    markup = markup or ""
    raw = [urllib.parse.unquote(m) for m in re.findall(r"""(?i)mailto:([^"'?>\s]+)""", markup)]
    raw += [_cloudflare(c) for c in re.findall(r"""data-cfemail=["']([0-9a-fA-F]+)""", markup) + re.findall(r"email-protection#([0-9a-fA-F]+)", markup)]
    raw += re.findall(r'"email"\s*:\s*"(?:mailto:)?([^"\s]+@[^"\s]+)"', markup)
    _title, text = page_text(markup)
    loose = re.sub(r"\s*[\[({]\s*(?:at|@)\s*[\])}]\s*|\s+at\s+(?=[\w-]+\s*[\[({]\s*dot\s*[\])}])", "@", text, flags=re.I)
    loose = re.sub(r"\s*[\[({]\s*(?:dot|\.)\s*[\])}]\s*", ".", loose, flags=re.I)
    raw += EMAIL.findall(loose)
    found = {}
    for e in raw:
        e = e.strip().strip(".,;:").lower()
        if EMAIL.fullmatch(e) and not JUNK.search(e) and e not in found:
            at = loose.lower().find(e)
            found[e] = re.sub(r"\s+", " ", loose[max(0, at - 70):at + len(e) + 40]).strip() if at >= 0 else ""
    return found


def about(markup):
    """What a company says about itself on its home page: its title and description (for writing to them specifically:
    12 Dec, three cold mails came out word for word the same, because only the addresses had been looked up)."""
    found = re.findall(r"""(?is)<meta\b[^>]*?\b(?:name|property)\s*=\s*["'](?:description|og:description|twitter:description)["'][^>]*>""", markup or "")
    desc = ""
    for tag in found:
        m = re.search(r"""\bcontent\s*=\s*["']([^"']{20,})["']""", tag)
        if m:
            desc = _strip(m.group(1))
            break
    title, text = page_text(markup)
    return (f"{title} | {desc}" if desc else f"{title} | {text[:300]}").strip(" |")[:500]


def site_of(url):
    host = (urllib.parse.urlparse(tidy_url(url)).hostname or "").lower()
    return re.sub(r"^(?:www\d?|m|careers|jobs|en)\.", "", host)


def kind_of(email, site):
    """hiring (careers@, hr@...), general (info@, contact@...), person, or other site (a gmail they publish, a partner's)."""
    dom = email.split("@")[1]
    same_name = dom.split(".")[0] == site.split(".")[0] and len(site.split(".")[0]) > 3  # (prokraya.ai's team writes from prokraya.com)
    if not (dom == site or dom.endswith("." + site) or site.endswith("." + dom) or same_name):
        return "other site"
    return "hiring" if HIRING.match(email) else "general" if GENERAL.match(email) else "person"


def _via_tab(page, url):
    """A site that needs a real browser (it builds itself with script, or blocks programs): read in Pluto's own tab."""
    page.goto(url, wait=20)
    time.sleep(1.2)
    return page.eval("location.href") or url, page.eval("document.documentElement.outerHTML.slice(0, 2000000)") or ""


def _load(url, page=None):
    """(address, HTML, how it was read): directly first, Pluto's tab if that fails or the page is empty."""
    try:
        final, markup = fetch(url)
        if page is None or len(page_text(markup)[1]) > 400 or emails_in(markup):
            return final, markup, "direct"
    except Problem:
        if page is None:
            raise
    try:
        final, markup = _via_tab(page, tidy_url(url))
        return final, markup, "browser"
    except Exception:
        raise Problem("I couldn't open it, even in the browser") from None


def read(url, page=None, start=0):
    """A page for the agent: its title, words (TEXT_MOST at a time, from `start`), the email addresses on it and the links
    worth following (contact, careers, jobs... first)."""
    try:
        final, markup, how = _load(url, page)
    except Problem as e:
        return {"url": tidy_url(url), "error": str(e)}
    title, text = page_text(markup)
    links = page_links(markup, final)
    best = sorted(links, key=lambda l: (not (INTERESTING.search(l[0]) or INTERESTING.search(urllib.parse.urlparse(l[1]).path)),
                                         not APPLY_SITES.search(l[1])))[:30]
    part = text[start:start + TEXT_MOST]
    more = f"\n(... {len(text) - start - TEXT_MOST:,} more letters: read_site again with start={start + TEXT_MOST})" if len(text) > start + TEXT_MOST else ""
    return {"url": final, "title": title[:150], "text": part + more, "emails": list(emails_in(markup))[:15],
            "links": [f"{t or '(no text)'} -> {u}" for t, u in best], **({"read_in": "the browser"} if how == "browser" else {})}


def _rank_links(links, site):
    """A site's own pages most likely to show an address: careers / jobs / HR first, then contact, then about / team."""
    def score(l):
        text, url = l[0].lower(), l[1].lower()
        path = urllib.parse.urlparse(url).path
        if site_of(url) != site and not site_of(url).endswith("." + site):
            return None
        if re.search(r"\.(?:pdf|jpe?g|png|zip|docx?)$|/(?:blog|news|press|tag|category|author)/", path):
            return None
        both = f"{text} {path}"
        return 0 if re.search(r"career|job|hiring|join|recruit|talent|intern|work[-_ ]?with|\bhr\b", both) else \
            1 if re.search(r"contact|reach|get[-_ ]in[-_ ]touch|imprint|impressum", both) else \
            2 if re.search(r"about|team|people|company", both) else None
    ranked = [(s, l[1]) for l in links for s in [score(l)] if s is not None]
    return [u for _s, u in sorted(ranked, key=lambda x: x[0])]


def find_emails(site, page=None, most=PAGES_MOST, budget=40.0):
    """The email addresses a company's website publishes, best for a job first: {"site", "emails": [{"email", "kind",
    "found_on", "context"}], "apply_links", "pages_read", "note"}. Reads its home, careers, contact and about pages."""
    start, home = time.time(), tidy_url(site)
    p = urllib.parse.urlparse(home)
    root = f"{p.scheme}://{p.netloc}/"
    name = site_of(home)
    found, pages, apply_links, seen, said = {}, [], [], set(), []

    def take(url, markup):
        pages.append(url)
        for e, around in emails_in(markup).items():
            found.setdefault(e, (url, around))
        for _t, u in page_links(markup, url):
            own = site_of(u) == name or site_of(u).endswith("." + name)  # (a company whose name is an ATS's: its own pages aren't apply links)
            if APPLY_SITES.search(u) and not own and u not in apply_links:
                apply_links.append(u)

    todo = []
    www = f"{p.scheme}://www.{p.netloc}/" if not p.netloc.startswith("www.") else ""
    for first in dict.fromkeys([home, root] + ([www] if www else [])):
        if first == www and pages:
            break
        try:
            final, markup, _how = _load(first, page)
        except Problem as e:
            if first == (www or root) and not pages:
                return {"site": root, "emails": [], "apply_links": [], "pages_read": 0, "note": f"I couldn't open the site: {e}."}
            continue
        seen.update({first, final})
        take(final, markup)
        said.append(about(markup))
        todo += _rank_links(page_links(markup, final), name)
    todo = [u for u in dict.fromkeys(todo) if u not in seen][:most]
    if len(todo) < 3:
        todo += [urllib.parse.urljoin(root, c) for c in COMMON_PATHS if urllib.parse.urljoin(root, c) not in seen and urllib.parse.urljoin(root, c) not in todo]
    todo = todo[:most]

    def one(url):
        if time.time() - start > budget:
            return None
        try:
            return fetch(url, timeout=8)
        except Problem:
            return None
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for got in pool.map(one, todo):
            if got:
                take(*got)
    if not any(kind_of(e, name) != "other site" for e in found) and page is not None:
        # The careers / contact page may build itself with script, or turn programs away: up to four of them in Pluto's tab,
        # contact pages too (12 Dec: a site's only address was on its contact page, and only the first two pages were tried)
        contact = [u for u in todo if re.search(r"contact|reach|touch", u, re.I)]
        usual = [urllib.parse.urljoin(root, c) for c in ("/contact", "/careers")]
        for url in list(dict.fromkeys(todo[:2] + contact[:2] + usual + todo[2:]))[:6]:
            if time.time() - start > budget or any(kind_of(e, name) != "other site" for e in found):
                break
            try:
                take(*_via_tab(page, url))
            except Exception:
                pass
    order = {"hiring": 0, "general": 1, "person": 2, "other site": 3}
    emails = sorted(({"email": e, "kind": kind_of(e, name), "found_on": u, "context": c[:160]} for e, (u, c) in found.items()),
                    key=lambda x: (order[x["kind"]], x["email"]))
    note = "" if emails else ("No email address is published on the pages I read" + (": they take applications through the links in apply_links."
                                                                                     if apply_links else ". Their contact page may use a form instead."))
    return {"site": root, "about": next((x for x in said if x), ""), "emails": emails[:12], "apply_links": apply_links[:6], "pages_read": len(pages), "note": note}


GOOGLE_JS = r"""(() => { const words = (document.body && document.body.innerText || '').slice(0, 3000);
  if (/unusual traffic|not a robot|captcha|before you continue/i.test(words) && !document.querySelector('#search')) return {blocked: true};
  const out = [], seen = new Set();
  for (const h of document.querySelectorAll('#search a h3, #rso a h3, #botstuff a h3')) {
    const a = h.closest('a');
    if (!a || !/^https?:/.test(a.href) || seen.has(a.href) || /^https?:\/\/(?:www\.)?google\.[a-z.]+\/(?:search|url|sorry)/.test(a.href)) continue;
    seen.add(a.href);
    const box = a.closest('.MjjYud, .g, [data-hveid]') || a.parentElement;
    const s = box && box.querySelector('[data-sncf], .VwiC3b, [style*="-webkit-line-clamp"]');
    out.push({title: h.innerText.trim(), url: a.href, snippet: (s ? s.innerText : '').trim().slice(0, 300)});
    if (out.length >= 10) break; }
  return {results: out, ready: !!document.querySelector('#search, #rso') || document.readyState === 'complete'}; })()"""


OTHER_JS = {  # DuckDuckGo and Bing, in Pluto's tab, when Google asks "are you a robot?"
    "duckduckgo": r"""(() => { const out = []; for (const a of document.querySelectorAll('a.result__a, a[data-testid=result-title-a]')) {
        if (/y\.js\?ad_|\/aclick/.test(a.href)) continue;  // adverts
        const box = a.closest('.result, article, li') || a.parentElement, s = box && box.querySelector('.result__snippet, [data-result=snippet]');
        out.push({title: a.innerText.trim(), url: a.href, snippet: (s ? s.innerText : '').trim().slice(0, 300)}); if (out.length >= 10) break; }
      return {results: out, blocked: /unusual|captcha|not a robot/i.test((document.body && document.body.innerText || '').slice(0, 1500)) && !out.length}; })()""",
    "bing": r"""(() => { const out = []; for (const a of document.querySelectorAll('li.b_algo h2 a')) {
        const box = a.closest('li.b_algo'), s = box && box.querySelector('.b_caption p, p');
        out.push({title: a.innerText.trim(), url: a.href, snippet: (s ? s.innerText : '').trim().slice(0, 300)}); if (out.length >= 10) break; }
      return {results: out, blocked: /solve the challenge|captcha|verify you are/i.test((document.body && document.body.innerText || '').slice(0, 1500)) && !out.length}; })()""",
}
ENGINES = {"duckduckgo": "https://html.duckduckgo.com/html/?q=", "bing": "https://www.bing.com/search?setlang=en&q="}


def real_link(url):
    """A search engine's own redirect link -> the page it leads to ('' if that can't be worked out: then it's left out).
    12 Dec: Google's links became google.com/goto?url=..., and the agent would have read Google instead of the company."""
    p = urllib.parse.urlparse(url or "")
    host, q = (p.hostname or "").lower(), urllib.parse.parse_qs(p.query)
    if re.match(r"(?:www\.)?google\.[a-z.]+$", host) and p.path in ("/url", "/goto", "/aclk"):
        for k in ("q", "url", "adurl"):
            if q.get(k, [""])[0].startswith("http"):
                return q[k][0]
        got = _resolve(url)
        return "" if re.match(r"https?://(?:www\.)?google\.", got) else got
    if host.endswith("duckduckgo.com") and q.get("uddg"):
        return q["uddg"][0]
    if host.endswith("bing.com") and p.path.startswith("/ck/") and q.get("u", [""])[0].startswith("a1"):
        code = q["u"][0][2:]
        try:
            return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode()
        except (ValueError, UnicodeError):
            return ""
    return url


def _tidy_results(results):
    out = []
    for r in results or []:
        url = real_link(r.get("url", ""))
        if url.startswith("http") and not any(o["url"] == url for o in out):
            out.append({**r, "url": url})
    return out


def google(page, query, cancel=None, engine="google"):
    """Search results in Pluto's own tab, like a person searching: [{"title", "url", "snippet"}], or None (blocked)."""
    url = "https://www.google.com/search?hl=en&num=10&q=" if engine == "google" else ENGINES[engine]
    page.goto(url + urllib.parse.quote(query), wait=20)
    js, got = GOOGLE_JS if engine == "google" else OTHER_JS[engine], {}
    for _ in range(40):
        got = page.eval(js) or {}
        if got.get("blocked") or got.get("results") or ((got.get("ready", True)) and _ > 15):
            break
        if cancel is not None and cancel.wait(0.2):
            return []
        time.sleep(0 if cancel is not None else 0.2)
    return None if got.get("blocked") else _tidy_results(got.get("results"))


def _resolve(uri):
    """Google's search answers give their sources as redirect links: the real address."""
    try:
        req = urllib.request.Request(uri, method="HEAD", headers={"User-Agent": UA})
        with _OPEN.open(req, timeout=6) as r:
            return r.geturl()
    except Exception:
        return uri


def gemini_search(query, ask=None):
    """When there's no browser tab (or Google turned Pluto away): Gemini with Google Search. [{"title", "url", "snippet"}].
    ask(body) -> Gemini's JSON reply (agent.py plugs in its own; tests use a stand-in)."""
    if ask is None:
        return []
    body = {"contents": [{"role": "user", "parts": [{"text": f"Search the web for: {query}\nList the most useful results (up to 8), "
                                                               "one line each: what it is, and the page's address."}]}],
            "tools": [{"google_search": {}}], "generationConfig": {"maxOutputTokens": 900, "temperature": 0.2}}
    try:
        reply = ask(body) or {}
        cand = reply["candidates"][0]
    except (KeyError, IndexError, TypeError):
        return []
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
    chunks = [c.get("web") or {} for c in (cand.get("groundingMetadata") or {}).get("groundingChunks") or []]
    out = [{"title": w.get("title", ""), "url": _resolve(w["uri"]) if "grounding-api-redirect" in w.get("uri", "") else w.get("uri", ""), "snippet": ""}
           for w in chunks[:8] if w.get("uri")]
    if text.strip():
        out.insert(0, {"title": "Summary of what Google found", "url": "", "snippet": text.strip()[:1500]})
    return out


BLOCKED = {"until": 0.0}  # Google asked "are you a robot?": it isn't asked again for a while


def search(query, page=None, ask=None, cancel=None):
    """Web results for the agent: Google in Pluto's tab if there is one, Gemini's Google Search otherwise. If Google
    asks to prove it's a person, the tab goes back to where it was (12 Dec: it was left on that page, and the agent
    stopped to ask you to solve it), and Gemini searches instead for the next half hour."""
    results = None
    if page is not None:
        try:
            was = page.eval("location.href") or "about:blank"
        except Exception:
            was = "about:blank"
        for engine in ("google", "duckduckgo", "bing"):  # (DuckDuckGo and Bing when Google turns Pluto away)
            if engine == "google" and time.time() < BLOCKED["until"]:
                continue
            try:
                results = google(page, query, cancel, engine)
            except Exception:
                results = None
            if results is None and engine == "google":
                BLOCKED["until"] = time.time() + 1800
            if results:
                break
        if results is None:  # every one asked "are you a robot?": don't leave the tab on that page
            try:
                page.goto(was if was.startswith("http") and not re.search(r"google\.|duckduckgo\.|bing\.", was) else "about:blank", wait=10)
            except Exception:
                pass
    if not results:
        results = gemini_search(query, ask) or results or []
    return results


# ---- the user's facts for writing to companies (never phone, email, birth date, address or ID numbers) ----
JOB_KEYS = ("Full name", "First name", "Last name", "Current city", "University", "College name", "Degree", "Branch", "Degree with branch",
            "Graduation year", "Graduation month", "Currently a student", "CGPA", "LinkedIn", "GitHub", "Portfolio", "Total full-time work",
            "Internships", "Current role", "Notice period", "Available for", "Expected salary", "Willing to relocate", "Needs visa",
            "Authorized to work", "Programming languages", "Cloud", "AI / ML", "Databases", "Web", "Tools", "Languages spoken")
SECRET_LINE = re.compile(r"\b(?:phone|mobile|e-?mail|birth|address|pin ?code|aadhaar|pan\b|passport|roll|enrol|id number|gender|salary / ctc: (?!not set)"
                         r"|current salary)\b|\+?\d[\d -]{8,}\d|@", re.I)


def job_facts(path=None):
    """What the agent may know about the user when it writes to companies for them: education, links, skills,
    availability, achievements, and their own job-search wishes (me.md, "## Job search")."""
    path = path or os.path.join(HERE, "me.md")
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return ""
    out, section = [], ""
    for line in lines:
        if line.startswith("#"):
            section = line.strip("# ").strip()
            continue
        item = line.strip()
        if not item.startswith("-") or "NOT SET" in item:
            continue
        item = item.lstrip("- ").strip()
        wish = section.lower().startswith("job search")
        if wish and not re.search(r"@|\+?\d[\d -]{8,}\d", item):
            out.append(f"(job-search wish) {item}")
        elif not wish and (item.startswith(JOB_KEYS) or section.lower().startswith(("skills", "certifications"))) and not SECRET_LINE.search(item):
            out.append(item)
    return "\n".join(out[:80])


def mail_account(path=None):
    """The Gmail address job mails go from, if the user named one in me.md ("Send job mails from: ...")."""
    path = path or os.path.join(HERE, "me.md")
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r"^-\s*Send job mails from:\s*(\S+@\S+)", text, re.I | re.M)
    return m.group(1).strip().rstrip(".") if m else ""


def as_text(result, most=7000):
    """A tool's answer for the agent, in JSON it can read."""
    return json.dumps(result, ensure_ascii=False)[:most]
