"""Hindi and Telugu: Pluto understands them, and answers in the language you spoke.

  "Hey Pluto, व्हाट्सऐप खोलो"    "Hey Pluto, సౌండ్ కొంచెం తగ్గించు"

Heard and spoken on this PC (the same speech model and voice as English). Common commands are known here and done at
once, with no internet; for anything else the brain works out what was meant. This file only knows words: it keeps
nothing, and reads and writes no files.
"""
import difflib
import re

NAMES = {"hi": "Hindi", "te": "Telugu"}
BLOCK = {"hi": "ऀ-ॣ०-ॿ", "te": "ఀ-౿"}  # their letters (not the Hindi full stop)
WORDS = re.compile(r"[a-z0-9'ऀ-ॣ०-ॿఀ-౿]+")  # words in any of the three (\w splits Hindi at its vowel signs)

# What the speech model is shown first, so names and everyday requests come out right
HINTS = {"hi": "हे प्लूटो, व्हाट्सऐप खोलो। यूट्यूब पर गाना चलाओ। क्रोम बंद करो। अलार्म लगाओ। आवाज़ कम करो।",
         "te": "హే ప్లూటో, వాట్సాప్ ఓపెన్ చెయ్యి. యూట్యూబ్ లో పాట పెట్టు. క్రోమ్ క్లోజ్ చెయ్యి. అలారం పెట్టు. సౌండ్ తగ్గించు."}
# Whisper's guesses for silence, as it makes "Thanks for watching" in English
NOISE = {"hi": ("धन्यवाद", "सब्सक्राइब", "प्रस्तुत"), "te": ("ధన్యవాదాలు", "సబ్స్క్రైబ్")}


class Local(str):
    """A line that came from your own things on this PC (your mails, your reminders): said as it is, never sent to
    Google to be translated."""


def script(text):
    """'hi' or 'te' if the text is written in Hindi or Telugu letters ('WhatsApp खोलो' too), else ''."""
    text = text or ""
    latin = len(re.findall(r"[A-Za-z]", text))
    best = max(BLOCK, key=lambda x: len(re.findall(f"[{BLOCK[x]}]", text)))
    n = len(re.findall(f"[{BLOCK[best]}]", text))
    return best if n >= 2 and n >= latin * 0.25 else ""


def words(text):
    return WORDS.findall((text or "").lower())


# ---- which language was that? ----
# Languages the speech model takes Telugu for (it hardly ever says "Telugu" itself: 10 Dec, 0 of 14 made-up lines)
NEAR = ("te", "ta", "kn", "ml", "hi", "ur", "gu", "mr", "th", "bn", "pa", "ne", "si", "sa")


def choose(probs, langs):
    """The speech model's guess at each language -> 'en', one of langs, or '' (some other language)."""
    en = probs.get("en", 0.0)
    if en >= 0.2 or not langs:  # (measured: English 0.88 or more, also with a strong accent; Hindi and Telugu 0.1 or less)
        return "en"
    hindi = probs.get("hi", 0.0) + probs.get("ur", 0.0)  # the same language to listen to
    if "te" not in langs:
        return "hi" if "hi" in langs and hindi >= 0.4 else ""
    if "hi" in langs and hindi >= 0.7:  # (measured: Hindi 0.87 to 0.99, Telugu up to 0.61)
        return "hi"
    return "te" if hindi < 0.7 and sum(probs.get(x, 0.0) for x in NEAR) >= 0.3 else ""


# ---- "Hey Pluto" in Hindi and Telugu letters ----
CALLED = re.compile(r"^\W*(?:(?:हे|हाय|हेलो|हैलो|अरे|ओके|ओ|ही|हेय|हि|హే|హాయ్|హలో|హెలో|ఏ|ఓకే|ఓ|ఒరే|హై|hey|hi|ok|okay|hello)[\s,.!।]+)?"
                    r"(?:प्लूटो|प्लुटो|प्लूतो|प्लुतो|ब्लूटो|ब्लुटो|प्लेटो|पलूटो|पलुटो|ప్లూటో|ప్లుటో|ప్లూటొ|ప్లుటొ|బ్లూటో|ప్లూతో|పులూటో|pluto)"
                    r"(?:[\s,.!?।]+|$)", re.I)


def after_wake(text):
    """'हे प्लूटो, व्हाट्सऐप खोलो' -> 'व्हाट्सऐप खोलो'; None if it doesn't start with the call."""
    m = CALLED.match(text or "")
    return text[m.end():].strip(" .,!?;:-।") if m else None


# ---- rough spelling, to match words however they were heard ----
_C = dict(zip("कखगघङचछजझञटठडढणतथदधनऩपफबभमयरऱलळऴवशषसह",
              "k k g g n ch ch j j n t t d d n t t d d n n p f b b m y r r l l l v s s s h".split()))
_V = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "e", "ओ": "o", "औ": "o", "ऑ": "o", "ऎ": "e", "ऒ": "o", "ऋ": "ri"}
_M = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "e", "ो": "o", "ौ": "o", "ॉ": "o", "ॆ": "e", "ॊ": "o", "ृ": "ri", "ॅ": "e"}


def rough(text):
    """Any of the three scripts -> rough English letters, so different spellings of a word look the same:
    'वाट्सऐप', 'వాట్సాప్' and 'WhatsApp' all come out close to 'vatsap'."""
    out, s, telugu = [], (text or "").lower(), script(text) == "te"
    s = "".join(chr(ord(c) - 0x300) if "ఀ" <= c <= "౿" else c for c in s)  # Telugu's table runs alongside Hindi's
    s = s.replace("़", "")  # the dot under a letter
    for i, c in enumerate(s):
        nxt = s[i + 1] if i + 1 < len(s) else " "
        if c in _C:
            out.append(_C[c])
            if nxt not in _M and nxt != "्" and (telugu or nxt in _C or nxt in "ंँ" or nxt in _V):
                out.append("a")
        elif c in _M or c in _V:
            out.append(_M.get(c) or _V[c])
        elif c in "ंँ":
            out.append("m" if telugu and not "ऄ" <= nxt <= "ॣ" else "n")  # (ends a Telugu word: an 'm')
        elif "०" <= c <= "९":
            out.append(str(ord(c) - 0x966))
        elif c == "्" or c == "ः":
            pass
        else:
            out.append(c if c.isalnum() else " ")
    t = "".join(out)
    if re.search(r"[a-z]", s):  # English letters in it: the same simple spelling
        t = re.sub(r"\bwh|w", "v", t)
        for a, b in (("ph", "f"), ("ck", "k"), ("sh", "s"), ("ee", "i"), ("oo", "u"), ("ai", "e"), ("au", "o"), ("x", "ks"), ("q", "k"), ("z", "j")):
            t = t.replace(a, b)
        t = re.sub(r"c(?!h)", "k", t)
        t = re.sub(r"([kgtdbpj])h", r"\1", t)
    t = re.sub(r"n(?=[pb])", "m", t.replace("ai", "e").replace("au", "o"))  # 'saund' and 'sond', 'taimar' and 'temar': one spelling
    t = re.sub(r"([a-z])\1+", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


APPS = ["WhatsApp", "YouTube", "Chrome", "Google", "Telegram", "Spotify", "Instagram", "Facebook", "Gmail", "Settings", "Notepad",
        "Calculator", "VS Code", "File Explorer", "Word", "Excel", "PowerPoint", "Claude", "Discord", "LinkedIn", "Netflix", "Amazon",
        "Flipkart", "Camera", "Paint", "Maps"]
_SOUNDS = {"WhatsApp": ["vatsap", "vatsep", "vatsab", "vatasap", "vatasep"], "YouTube": ["yutyub", "yutub"], "Chrome": ["krom"], "VS Code": ["vies kod", "vi es kod"],
           "Calculator": ["kelkuletar", "kalkuletar", "kelkyuletar"], "Facebook": ["fesbuk"], "Gmail": ["jimel"], "Word": ["vard"],
           "File Explorer": ["fail eksplorar", "fails"], "Instagram": ["instagram", "insta"], "Camera": ["kemera", "kemara"], "Claude": ["klod"],
           "Settings": ["setings", "setingas"], "Spotify": ["spotifai"], "PowerPoint": ["pavar point"], "Paint": ["pent"], "Google": ["gugal", "gugul"]}


def app(heard):
    """The app a (rough) name means: 'vatsab' -> 'WhatsApp'; '' if it isn't clearly one of them."""
    heard = heard.strip()
    if len(heard) < 4 or heard in ("kamara", "kamra", "kamare", "varld"):  # (a room, not the Camera; the world, not Word)
        return ""
    marks = sorted(((max(difflib.SequenceMatcher(None, heard, rough(x)).ratio() for x in _SOUNDS.get(a, []) + [a]), a) for a in APPS), reverse=True)
    return marks[0][1] if marks[0][0] >= 0.78 and marks[0][0] - marks[1][0] >= 0.08 else ""


# ---- commands Pluto knows at once ----
NUMBERS = {"hi": "ek do tin char panch chah sat at nov das gyarah barah terah chodah pandrah solah satrah atarah unis bis".split(),
           "te": "oka rendu mudu nalugu aidu aru edu enimidi tomidi padi padakondu panendu padamudu padnalugu padihenu padaharu "
                 "padihedu padenimidi pandomidi iravi".split()}
TENS = {"hi": {"pachis": 25, "tis": 30, "chalis": 40, "pentalis": 45, "pachas": 50, "satar": 70, "asi": 80, "nabe": 90, "so": 100},
        "te": {"mupe": 30, "mupai": 30, "nalabe": 40, "nalabai": 40, "yabe": 50, "yabai": 50, "arave": 60, "arabai": 60, "debe": 70, "debai": 70,
               "enabe": 80, "enabai": 80, "tombe": 90, "tombai": 90, "vanda": 100}}


def number(t, lang):
    """The number in a (rough) line: '10 minit' or 'das minit' -> 10; None if there's none."""
    m = re.search(r"\b(\d{1,3})\b", t)
    if m:
        return int(m.group(1))
    for w in t.split():
        if w in TENS[lang]:
            return TENS[lang][w]
        if w in NUMBERS[lang]:
            return NUMBERS[lang].index(w) + 1
    return None


_HI_POLITE = re.compile(r"\b(?:pluto|jara|toda|todi|tode|plij|please|ab|abi|mere liye|mujhe|mera|meri|mere|to|ji|akadam|apna|apni|yar|bai)\b")
_TE_POLITE = re.compile(r"\b(?:pluto|konchem|koncham|kunchem|kuncham|konchan|kunchan|konchen|plij|please|naku|na|inka|ipudu|dayachesi|kasta)\b")
_HI_DO = r"(?:kar?o|kar? ?do|kar? ?de|kar? ?dijiy?e|kariy?e|kijiy?e|karna|karna he)"
_HI_SOUND, _HI_LIGHT = r"\b(?:avaja?|valyum|volyum|volum|vlyum|saund)", r"\b(?:rosani|rosni|braitanes|braitnes|chamak)"
_HI_LESS = rf"\b(?:(?:kam|dimi|dime|dire|nichi|niche) {_HI_DO}|gata ?o|gata ?do|gata dijiy?e|gata de)"
_HI_MORE = rf"\b(?:(?:tej|jyada|jada|upar|unchi|unche|badi) {_HI_DO}|bada ?o|bada ?do|bada dijiy?e|bada de|bade)"
_HI_SET = rf"(?:lagao|laga do|laga de|laga dijiy?e|lagana|rako|rak do|chalao|(?:set|suru|chalu|start|on|an) {_HI_DO})"
_HI_OPEN = re.compile(rf"(?P<app>.+?) (?:kolo|kol ?do|kol ?dijiye|kolie|koliye|kolna|opan {_HI_DO}|open {_HI_DO}|calu {_HI_DO}|chalu {_HI_DO}|start {_HI_DO})")
_HI_CLOSE = re.compile(rf"(?P<app>.+?) (?:band {_HI_DO}|banda {_HI_DO}|kloj {_HI_DO}|klos {_HI_DO}|close {_HI_DO}|hatao)")
_TE_DO = r"(?:che[iy]?i?|cheyu|cheyandi|cheyandi|chesey?i?|chesi)"
_TE_SOUND = r"\b(?:saund|savand|savandu|saundu|saunadu|valyumu?|volyum|volum|volyumu|sabdam|sabdan)(?: ?(?:ni|nu))?"
_TE_LIGHT = r"\b(?:veluturu|velutru|braitnes|braitanes)(?: ?(?:ni|nu))?"
_TE_LESS = rf"\b(?:tagi?nchu|tagi?nchandi|tagi?nche?yi?|tagichu|takuva (?:{_TE_DO}|petu|petandi))"
_TE_MORE = rf"\b(?:penchu|penchandi|penche?yi?|pentu|(?:ekuva|pedaga|pedada) (?:{_TE_DO}|petu|petandi))"
_TE_SET = rf"(?:petu|petandi|peti|petey?i?|tetu|(?:set|start|an) {_TE_DO}|modalu petu)"
# Not asking, or asking for the opposite: "व्हाट्सऐप मत खोलो" (don't open it), "आवाज़ कम क्यों है" (why is it low?).
_NEVER = {"hi": re.compile(r"\b(?:mat|na|nahin?|bina)\b"),
          "te": re.compile(r"\b(?:vadu|vodu|(?:chey|chy|pet|terav|ap|pench|taginch|muy|mus|tiy|vey|pamp)\w*aku\w*|\w+akandi|\w+(?:o|a)du)\b")}
_WHY = {"hi": re.compile(r"\b(?:kyon?|kyu|kyun|kya|kese|kesa|kesi|kab|kahan?|kon|kita?n[aei])\b"),
        "te": re.compile(r"\b(?:enduku|ela|evaru|ekada|epudu|emiti|enti|enta|ayindi|undi)\b")}
_ASKED = {"what time is it", "what's the date", "what's my battery"}  # the questions it knows at once
# Numbers that come out spelled the same: 60 and 7 in Hindi, 5 and 7 in Telugu
_SAME = [(re.compile(p), n) for p, n in ((r"साठ(?![ऀ-ॿ])", "60"), (r"(?<![ఀ-౿])(?:ఐదు|అయిదు|ఐయిదు)(?![ఀ-౿])", "5"), (r"(?<![ఀ-౿])ఏడు(?![ఀ-౿])", "7"))]
_TE_OPEN = re.compile(rf"(?P<app>.+?)(?: ni| nu)? (?:o?u?pen {_TE_DO}|opan {_TE_DO}|upan {_TE_DO}|terav?u?|teruvu|tiyi|start {_TE_DO}|an {_TE_DO})")
_TE_CLOSE = re.compile(rf"(?P<app>.+?)(?: ni| nu)? (?:kloj {_TE_DO}|klos {_TE_DO}|close {_TE_DO}|muse?y?i?|musi|apeyi?)")

# (what it sounds like, what it is in English); {n}: the number in it
_RULES = {
    "hi": [(r"(?:ruko|ruk ja|ruk jao|bas|bas karo|bas kar|chup|chup ho jao|chup raho|band karo|rehne do|rahne do|mat karo|kensal karo|stap|stop)", "stop"),
           (r"(?:bai|bai bai|bay|ala?vida|bas itana hi|aj ke liye bas|fir milenge|pir milenge)", "bye"),
           # (each needs the asking word at the end: "आवाज़ कम करो" asks, "आवाज़ कम आ रही है" only tells you something)
           (rf"(?:.* )?{_HI_SOUND} .*{_HI_LESS}|{_HI_SOUND} {_HI_LESS}|{_HI_SOUND} kam|{_HI_LESS} {_HI_SOUND}", "turn the volume down"),
           (rf"(?:.* )?{_HI_SOUND} .*{_HI_MORE}|{_HI_SOUND} {_HI_MORE}|{_HI_MORE} {_HI_SOUND}", "turn the volume up"),
           (rf"(?:.* )?{_HI_SOUND}(?: ko)? \d+(?: (?:parsent|para?sent|pratisat))?(?: (?:par|pe|tak|ki|me))?(?: (?:set )?(?:{_HI_DO}|rako|rak do|lagao|laga do|le jao))?",
            "set the volume to {n}"),
           (rf"{_HI_SOUND}(?: ko)? (?:vapas |fir se )?(?:calu|chalu|on|an|start) {_HI_DO}|(?:.* )?myut (?:hatao|hata do|hata dijie|kolo|kol do|band {_HI_DO}|of {_HI_DO})|"
            rf"(?:an ?myut|anamyut)(?: {_HI_DO})?", "unmute"),
           (rf"(?:.* )?{_HI_SOUND}(?: ko)? (?:bilkul |puri )?(?:band|of|myut) {_HI_DO}|(?:(?:leptap|leptop|sistam|kampyutar) (?:ko )?)?myut(?: {_HI_DO})?", "mute"),
           (rf"(?:.* )?{_HI_LIGHT}(?: ko)? \d+(?: (?:parsent|para?sent|pratisat))?(?: (?:par|pe|tak))?(?: (?:set )?(?:{_HI_DO}|rako))?", "set the brightness to {n}"),
           (rf"(?:.* )?{_HI_LIGHT} .*{_HI_LESS}|{_HI_LIGHT} {_HI_LESS}", "turn the brightness down"),
           (rf"(?:.* )?{_HI_LIGHT} .*{_HI_MORE}|{_HI_LIGHT} {_HI_MORE}", "turn the brightness up"),
           (r"(?:abi )?(?:kita?ne baje(?: hen?| he)?|(?:taim|samay|vakt) kya (?:he|hua|hua he|ho raha he|ho gaya))(?: abi)?|kya (?:taim|samay) (?:he|hua|hua he)", "what time is it"),
           (r"(?:aj )?(?:ki )?(?:tarik|det|dinank) kya he|aj (?:kon ?sa|kya) din he|aj kya (?:tarik|det) he|aj kon si tarik he", "what's the date"),
           *[(rf"(?:ek )?\d+ {unit}(?: (?:ka|ki|ke|ke lie|ke liye))? (?:ek )?taim[ae]r(?: {_HI_SET})?|taim[ae]r {_HI_SET} \d+ {unit}(?: (?:ka|ke lie|ke liye))?",
              f"set a timer for {{n}} {name}") for unit, name in (("min[ia]?t", "minutes"), ("gant[ea]", "hours"), ("sek[iae]nd", "seconds"))],
           (r"(?:gana|gane|myujik|vidiyo|video)(?: ko)? (?:roko|rok do|pos karo|band karo|band kar do)|pos karo|pos kar do", "pause"),
           (r"(?:gana|gane|myujik|vidiyo|video)(?: ko)? (?:fir se )?(?:chalao|chala do|chalu karo|ple karo)|ple karo", "resume the music"),
           (r"(?:agala|dusara|agla|dusra|nekst) (?:gana|song|song chalao|gana chalao|gana lagao)", "next song"),
           (r"(?:pichala|pichla) (?:gana|song)(?: chalao| lagao)?", "previous song"),
           (r"skrina? ?s[ao]t (?:lo|le lo|lijiye)", "take a screenshot"),
           (r"(?:betari|betri|beteri|batari) kita?ni (?:he|bachi he)|(?:betari|betri|beteri) kita?na he", "what's my battery"),
           (rf"(?:l[ea]pa?t[ao]p|skrin|kampyutar)(?: ko)? lok {_HI_DO}", "lock my laptop"),
           (rf"tai?ping band {_HI_DO}|likana band {_HI_DO}", "stop typing"),
           (r"(?:jo )?men? (?:bolu|bol rahi hu|bol raha hu|bolun|jo bolu)(?:n)? (?:vah|vo|use)? ?(?:likho|taip karo|likte jao)|dikteshan (?:suru|chalu|start) karo", "start dictation")],
    "te": [(r"(?:agu|agandi|apu|apeyi|apandi|chalu|chalu le|vadu|vodu|stap|stop|kensil cheyi)", "stop"),
           (r"(?:bai|bai bai|bay|untanu|velostanu|velotanu|inka chalu|tarvata kaludam)", "bye"),
           (rf"(?:.* )?{_TE_SOUND} .*{_TE_LESS}|{_TE_SOUND} {_TE_LESS}", "turn the volume down"),
           (rf"(?:.* )?{_TE_SOUND} .*{_TE_MORE}|{_TE_SOUND} {_TE_MORE}", "turn the volume up"),
           (rf"(?:.* )?{_TE_SOUND} \d+(?: (?:satam|satan|parsent|para?sent))?(?: ?(?:ki|ku|lo))?(?: (?:petu|petandi|peti|set {_TE_DO}|{_TE_DO}|unchu))?", "set the volume to {n}"),
           (rf"{_TE_SOUND} (?:mali )?an {_TE_DO}|(?:{_TE_SOUND} )?(?:myut|miyut) (?:tiy\w*|tise\w*|apu|apeyi|apey|ap {_TE_DO}|af {_TE_DO})|an ?(?:myut|miyut)(?: {_TE_DO})?", "unmute"),
           (rf"(?:{_TE_SOUND} )?(?:myut|miyut)(?: {_TE_DO}| petu)?|{_TE_SOUND} (?:apu|apeyi|apey|apandi|ap {_TE_DO}|af {_TE_DO}|band {_TE_DO})", "mute"),
           (rf"(?:.* )?{_TE_LIGHT} \d+(?: (?:satam|satan|parsent|para?sent))?(?: ?(?:ki|ku|lo))?(?: (?:petu|petandi|peti|set {_TE_DO}|{_TE_DO}))?", "set the brightness to {n}"),
           (rf"(?:.* )?{_TE_LIGHT} .*{_TE_LESS}|{_TE_LIGHT} {_TE_LESS}", "turn the brightness down"),
           (rf"(?:.* )?{_TE_LIGHT} .*{_TE_MORE}|{_TE_LIGHT} {_TE_MORE}", "turn the brightness up"),
           (r"(?:ipudu )?(?:taim|tain|taimu|samayam|samayan) enta(?: ?(?:indi|ayindi|yindi|undi|avutundi))?|(?:ipudu )?ganta enta(?: ?(?:indi|ayindi))?", "what time is it"),
           (r"(?:i ?roju|ivala) (?:tedi|tariku|det|e roju|e varam)(?: enti| emiti| enta)?", "what's the date"),
           *[(rf"(?:oka )?\d+ ?{unit}\w*(?: (?:ki|ku|patu|sepu|lo))? (?:oka )?taim[ae]ru?(?: {_TE_SET})?|taim[ae]ru? {_TE_SET} \d+ ?{unit}\w*(?: (?:ki|ku|patu))?",
              f"set a timer for {{n}} {name}") for unit, name in (("nimis", "minutes"), ("gant", "hours"), ("sek", "seconds"))],
           (r"(?:pata|patalu|myujik|vidiyo|paata) (?:apu|apeyi|apandi|pos cheyi)|pos cheyi", "pause"),
           (r"(?:pata|patalu|myujik|vidiyo) (?:ple cheyi|plei cheyi|modalu petu)|ple cheyi", "resume the music"),
           (r"(?:tarvata|tarvati|taruvata|tadupari|nekst|inko) (?:pata|song)(?: petu| ple cheyi)?", "next song"),
           (r"(?:mundu|munduti|venakati|paata|previyas) (?:pata|song)(?: petu| ple cheyi)?", "previous song"),
           (r"skrin ?(?:sat|shat|sot) (?:tiyi|tiyandi|tisuko|tiy|chyi)", "take a screenshot"),
           (r"(?:byatari|byatri|betari|batari|byateri) enta(?: ?undi| ?vundi)?", "what's my battery"),
           (rf"(?:l(?:e|a|ya)pt[ao]p|skrin|kampyutar) lak {_TE_DO}|lak {_TE_DO}", "lock my laptop"),
           (rf"tai?ping apu|rayadam apu|tai?ping apeyi", "stop typing"),
           (r"nenu chepedi (?:rayi|raayi|taip cheyi)|dikteshan (?:modalu petu|start cheyi)", "start dictation")]}
_RULES = {k: [(re.compile(p.replace("ai", "e").replace("au", "o")), e) for p, e in v] for k, v in _RULES.items()}  # (as rough() spells)


def quick(text, lang):
    """A common request in Hindi or Telugu -> the same in English ('आवाज़ कम करो' -> 'turn the volume down'), or None
    when it's anything else (the brain works that out)."""
    for pat, n in _SAME:
        text = pat.sub(n, text or "")
    t = rough(text)
    if not t or len(t.split()) > 10:
        return None
    if lang == "hi":
        t = re.sub(r"(?<=\w) na$", "", t)  # "खोलो ना" is "do open it"; "ना खोलो" is "don't"
    never, why = bool(_NEVER[lang].search(t)), bool(_WHY[lang].search(t))
    t = re.sub(r"\s+", " ", (_HI_POLITE if lang == "hi" else _TE_POLITE).sub(" ", t)).strip() or t
    for w in t.split():  # 'das minit' -> '10 minit'
        n = number(w, lang)
        if n and not w.isdigit() and re.search(rf"\b{w} (?:minit|minat|mint|gant|nimis|sek|pars?a?sent|para?sent|pratisat|satam)", t):
            t = re.sub(rf"\b{w}\b", str(n), t, count=1)
    for pat, english in _RULES[lang]:
        if pat.fullmatch(t):
            n, sure = re.findall(r"\d+", t), english == "stop" or not (never or why and english not in _ASKED)
            return (english.format(n=n[0]) if n else english) if sure and (len(n) == 1 or "{n}" not in english) else None
    if len(t.split()) <= 5 and not never and not why:
        for pat, verb in (((_HI_OPEN, "open"), (_HI_CLOSE, "close")) if lang == "hi" else ((_TE_OPEN, "open"), (_TE_CLOSE, "close"))):
            m = pat.fullmatch(t)
            name = app(m.group("app")) if m else ""
            if name:
                return f"{verb} {name}"
    return None


# ---- yes and no ----
# A yes has only yes-words in it ("ठीक है, रहने दो" begins like one, and means leave it)
_YES = set("""han ha ji tik he bilkul jarur avasy sahi acha achcha chalo ok oke yes yeah sure kar do karo dijie dijiye kijie kijiye bej bejo bejie dilit
abi ise use isko usko unko inko vah ye plij plise pluto avunu aunu avnu sare sarey alage tapakunda kanivu kanivandi cheyi cheyandi cheseyi cheseyandi
pampinchu pampinchandi pampu pampandi pampeyi pampeyandi petu petandi ipudu dani dini adi idi""".split())
_YES_HEART = set("""han ha ji tik bilkul jarur avasy sahi ok oke yes yeah sure karo bejo avunu aunu avnu sare sarey alage tapakunda kanivu kanivandi cheyi
cheyandi cheseyi cheseyandi pampinchu pampinchandi pampu pampandi pampeyi do dijie dijiye kijie kijiye""".split())
_NO = re.compile(r"\b(?:nahin?|ne|mat|ruk\w*|ra?ha?ne|rehne|chodo?|jane do|band|mana|rad|k[ey]\w*ns[aei]l|kan\w*el|bad me\w?|lekin|magar|"
                 r"vad[ua]\w*|vodu\w*|kadu|ledu|agu|agandi|apu|apandi|apeyi\w*|tarvata|\w+(?:aku|akandi|odu|odandi)|"
                 r"no|not|nope|nah|stop|never|but)\b|^na(?: (?:kar|bej|do)\w*\b|$)|\bna$")
_NO_ENGLISH = re.compile(r"\b(?:no|not|nope|nah|don'?t|never|stop|wait|cancel|hold|later|but|leave)\b", re.I)


def yes_no(text):
    """'yes', 'no' or '' (neither clearly) for a short answer in any of the three languages, however it was spelled."""
    t = rough(text)
    words_ = t.split()
    if not words_ or len(words_) > 5:
        return ""
    if _NO.search(t) or _NO_ENGLISH.search(text):
        return "no"
    return "yes" if set(words_) <= _YES and set(words_) & _YES_HEART else ""


# "Remember that ..." and "forget that ...": the memory only changes when you ask for it
REMEMBER = re.compile(r"याद रख|याद रक|भूलना मत|मत भूल|नोट कर|గుర్తు పెట్టు|గుర్తుపెట్టు|గుర్తుంచు|మర్చిపో(?:కు|వద్దు)|నోట్ చే|నా పేరు|मेरा नाम")
FORGET = re.compile(r"भूल जा|याद मत रख|మర్చిపో(?!కు|వద్దు)|మరిచిపో")


# ---- requests read back before they're done ----
# Speech in Hindi or Telugu is heard less surely than English, so what can't be undone is asked about first
RISKY = re.compile(r"\b(?:send|reply|forward|post|tweet|delete|remove|erase|unsubscribe|empty|uninstall|buy|order|pay|transfer|"
                   r"recharge|shut ?down|restart|reboot|log ?out|sign ?out|message|text|e?mail|call|whatsapp|ping|trash|bin|clear|wipe|format|book|submit|"
                   r"share|unfollow|block|cancel)\b", re.I)
_LOOKING = re.compile(r"^(?:please )?(?:read|open|show|check|find|look|what|who|when|how|is|are|do|did|search|summari[sz]e|close|play|tell me)\b"
                      r"(?!.* and (?!(?:if (?:so|yes|there is(?: one| any)?),? )?(?:then )?(?:also )?(?:tell|let me|read|show|see|check|find|say|give me|what|when|which|who)\b))", re.I)
_SURELY = re.compile(r"\b(?:send|reply|forward|delete|remove|erase|unsubscribe|uninstall|buy|order|pay|transfer|recharge|shut ?down|restart|reboot|trash|wipe)\b", re.I)


def risky(english):
    """Would this send, delete, buy, or change something for good? ('read my new messages' wouldn't)"""
    return bool((_SURELY if _LOOKING.match(english or "") else RISKY).search(english or ""))


# ---- asking the brain, and its answers ----
ENGLISH = re.compile(r"\[\[\s*EN\s*:?\s*(.+?)\s*\]\]", re.I | re.S)  # the brain's "in English, they asked for this"
ASK = re.compile(r"\[\[\s*ASK\s*:?\s*(.+?)\s*\]\]", re.I | re.S)  # ...and the question to ask them first
# "I'll set it", "I've opened it", said by the brain instead of handing the request over: then nothing was done
PROMISE = re.compile(r"(?:लगा|कर|खोल|भेज|चला|डाल|लिख|ढूँढ|ढूंढ|पढ़|हटा|मिटा|बना)\s*(?:देती|दूँगी|दूंगी|रही हूँ|रही हूं|दिया|दी है|चुकी)|"
                     r"(?:పెడతాను|పెడుతున్నాను|పెట్టాను|చేస్తాను|చేస్తున్నాను|చేశాను|తెరుస్తాను|తెరుస్తున్నాను|పంపిస్తాను|పంపిస్తున్నాను|పంపాను|"
                     r"వేస్తాను|వేస్తున్నాను|తీసేస్తాను|వెతుకుతాను|చదువుతాను)")
MIND = {"hi": "आपने कहा: {0}. कर दूँ?", "te": "మీరు అడిగింది: {0}. చేయమంటారా?"}
OKAY_NOT = {"hi": "[calm] ठीक है, नहीं करती।", "te": "[calm] సరే, చెయ్యను."}
LIVE = re.compile(r"समाचार|खबर|ख़बर|मौसम|स्कोर|कीमत|दाम|भाव|मैच|चुनाव|వార్త|వాతావరణ|వాటావర|వాతావర్|స్కోర్|ధర|మ్యాచ్|రేటు")  # news, weather, scores, prices


def note(lang, first=False):
    """What the brain is told about a line said in Hindi or Telugu."""
    n, letters = NAMES[lang], {"hi": "Devanagari", "te": "Telugu"}[lang]
    she = " You're a woman, so use the feminine forms." if lang == "hi" else ""
    return (f"(They said this in {n}. Speech recognition wrote it down, and it mishears {n} more than English: go by what it sounds "
            f"like they meant.{' They had just called you by name, so it is most likely for you.' if first else ''}\n"
            f"If they want anything done on the laptop (opened, played, found, read, set, an alarm, a timer, a message), your whole reply "
            f"is [[EN: that request in plain English, as they'd say it to you]]. Never say you'll do it or have done it instead: without "
            f"that line, nothing happens. Keep names as they are, and the words of any message they want sent exactly as they said "
            f"them, in {n}. If it would send, post, delete, buy or switch off something, add [[ASK: one short question in {n} that says "
            f"exactly what you'll do and asks if you should]].\n"
            f"If they're just talking or asking something, answer in simple, everyday, polite spoken {n}, written in {letters} letters "
            f"(app names and English words too), in one or two short sentences, after the mood tag.{she} If it's really the other "
            f"language, Hindi or Telugu, written in the wrong letters, answer in that one.)")


def mixed(langs):
    """For the brain, about lines heard as English: what short half-English requests turn into."""
    names = " and ".join(NAMES[x] for x in langs)
    return (f" They also speak {names}, and a short mixed request can be written down as odd English: 'What's up, Kolo?' is 'WhatsApp "
            f"kholo' (open WhatsApp), and 'What's up, Obitchy?' or 'Chrome closed tree' is 'WhatsApp open cheyyi', 'Chrome close "
            f"cheyyi' (open WhatsApp, close Chrome)." if langs else "")


def reply_in(lang):
    return f"(Answer in simple, everyday spoken {NAMES[lang]}, written in {'Devanagari' if lang == 'hi' else 'Telugu'} letters.)" if lang in NAMES else ""


def to_english_prompt(text):
    return "Translate what someone said to a voice assistant into plain English. Only the translation, nothing else.\n\n" + text


def to_tongue_prompt(text, lang):
    she = " The speaker is a woman." if lang == "hi" else ""
    you = {"hi": "'आप'", "te": "'మీరు'"}[lang]
    return (f"Put this line of a voice assistant into simple, everyday, polite spoken {NAMES[lang]} (say {you} for you), in "
            f"{'Devanagari' if lang == 'hi' else 'Telugu'} letters (app names too).{she} Keep a tag like [happy] as it is, at the start. "
            f"Only the {NAMES[lang]}, nothing else.\n\n{text}")


# ---- Pluto's own fixed lines ----
def _part(h, ap, lang):
    """The part of the day a time is in: 'शाम', 'రాత్రి'..."""
    if lang == "hi":
        return "रात" if ap == "PM" and h in (8, 9, 10, 11) or ap == "AM" and h in (12, 1, 2, 3) else "शाम" if ap == "PM" and 4 <= h <= 7 else \
            "दोपहर" if ap == "PM" else "सुबह"
    return "రాత్రి" if ap == "PM" and h in (7, 8, 9, 10, 11) or ap == "AM" and h in (12, 1, 2, 3) else "సాయంత్రం" if ap == "PM" and 4 <= h <= 6 else \
        "మధ్యాహ్నం" if ap == "PM" else "ఉదయం"


def _times(m, lang):
    h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    part = _part(h, ap, lang)
    if lang == "hi":
        return f"[calm] {part} के {h} बजकर {mi} मिनट हुए हैं।" if mi else f"[calm] {part} के {h} बजे हैं।"
    return f"[calm] ఇప్పుడు {part} {h} గంటల {mi} నిమిషాలు." if mi else f"[calm] ఇప్పుడు {part} {h} గంటలు."


_DAYS = {d: (hi, te) for d, hi, te in (("Monday", "सोमवार", "సోమవారం"), ("Tuesday", "मंगलवार", "మంగళవారం"), ("Wednesday", "बुधवार", "బుధవారం"), ("Thursday", "गुरुवार", "గురువారం"),
                                       ("Friday", "शुक्रवार", "శుక్రవారం"), ("Saturday", "शनिवार", "శనివారం"), ("Sunday", "रविवार", "ఆదివారం"))}


def _when(s, lang):
    """When a reminder or an alarm is for ('at 6:30 AM tomorrow', 'in 20 minutes', 'every Monday at 9 AM'), in Hindi or
    Telugu; '' when it's some other way of saying it."""
    hi = lang == "hi"
    m = re.fullmatch(r"in (\d+) (minute|hour|day)s?(?: and (\d+) (minute|second)s?)?", s)
    if m:
        unit = {"hi": {"minute": "मिनट", "hour": "घंटे", "day": "दिन", "second": "सेकंड"}, "te": {"minute": "నిమిషాల", "hour": "గంటల", "day": "రోజుల", "second": "సెకన్ల"}}[lang]
        more = f" {m.group(3)} {unit[m.group(4)]}" if m.group(3) else ""
        return f"{m.group(1)} {unit[m.group(2)]}{more}" + (" में" if hi else "లో")
    m = re.fullmatch(r"every (?:(\d+) )?(minute|hour)s?", s)
    if m:
        n, gap = m.group(1) or "1", {"hi": {"minute": "मिनट", "hour": "घंटे"}, "te": {"minute": "నిమిషాలకి", "hour": "గంటలకి"}}[lang][m.group(2)]
        return f"हर {n} {gap} में" if hi else f"ప్రతి {n} {gap}"
    often, day = "", ""
    m = re.fullmatch(r"every (day|weekday|week|month|[A-Z]\w+day)(?: at (.+))?", s)
    if m:
        often = {"day": ("रोज़", "ప్రతి రోజూ"), "weekday": ("सोमवार से शुक्रवार", "సోమవారం నుంచి శుక్రవారం వరకు"), "week": ("हर हफ़्ते", "ప్రతి వారం"), "month": ("हर महीने", "ప్రతి నెలా"),
                 **{d: (f"हर {x}", f"ప్రతి {y}") for d, (x, y) in _DAYS.items()}}.get(m.group(1), ("", ""))[0 if hi else 1]
        s = m.group(2) or ""
        if not often or not s:
            return often
    m = re.fullmatch(r"(?:at )?(\d+)(?::(\d+))? (AM|PM)(?: (tomorrow)| on (\w+day)(?:, (\d+) (\w+))?)?", s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(6):
        month = dict(zip("January February March April May June July August September October November December".split(), zip(
            "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split(), "జనవరి ఫిబ్రవరి మార్చి ఏప్రిల్ మే జూన్ జూలై ఆగస్టు సెప్టెంబర్ అక్టోబర్ నవంబర్ డిసెంబర్".split())))
        if m.group(7) not in month:
            return ""
        day = f"{m.group(6)} {month[m.group(7)][0]} को" if hi else f"{month[m.group(7)][1]} {m.group(6)}న"
    elif m.group(4) or m.group(5):
        day = ("कल" if hi else "రేపు") if m.group(4) else _DAYS.get(m.group(5), ("", ""))[0] + " को" if hi else _DAYS.get(m.group(5), ("", ""))[1]
    part = _part(h, m.group(3), lang)
    at = (f"{part} {h} बजकर {mi} मिनट पर" if mi else f"{part} {h} बजे") if hi else (f"{part} {h} గంటల {mi} నిమిషాలకి" if mi else f"{part} {h} గంటలకి")
    return " ".join(x for x in (often or day, at) if x)


def _set_for(hindi, telugu):
    """A fixed line with a time in it: {0} is when, {1} the rest."""
    def line(m, lang):
        when = _when(m.group(1), lang)
        rest = (m.group(2) or "").strip(" .") if m.re.groups > 1 else ""
        out = (hindi if lang == "hi" else telugu).format(when, f": {rest}" if rest else "") if when else ""
        return out + ("।" if lang == "hi" else ".") if out else ""
    return line


_UNIT = {"hi": {"minute": "मिनट", "hour": "घंटे", "second": "सेकंड"}, "te": {"minute": "నిమిషాల", "hour": "గంటల", "second": "సెకన్ల"}}
_T = r"(\d+) (minute|hour|second)s?"
_FIXED = [
    (r"Yes\?|Yeah\?", "[warm] जी?", "[warm] చెప్పండి?"),
    (r"Hey! What's up\?", "[happy] जी, बोलिए?", "[happy] హాయ్! చెప్పండి?"),
    (r"I'm listening\.", "[warm] मैं सुन रही हूँ।", "[warm] వింటున్నాను."),
    (r"Hmm, let me think\.|Let me think about that\.|Ooh, good question\. Let me see\.", "[curious] हम्म, सोचने दीजिए।", "[curious] ఒక్క క్షణం, ఆలోచిస్తున్నాను."),
    (r"One sec\.|Just a moment\.|One sec, looking\.", "[warm] एक सेकंड।", "[warm] ఒక్క క్షణం."),
    (r"Let me check\.|Let me take a look\.|Ooh, let me see\.", "[calm] देखती हूँ।", "[calm] చూస్తాను."),
    (r"Sorry, I didn't quite catch that\. Could you say it again\?|Sorry, say that once more\?|Hmm, I missed that\. One more time\?",
     "[curious] माफ़ कीजिए, ठीक से सुनाई नहीं दिया। एक बार फिर बोलिए?", "[curious] సారీ, సరిగ్గా వినిపించలేదు. ఇంకోసారి చెప్తారా?"),
    (r"Okay, bye!|Talk soon!|Bye for now!|See you!", "[happy] ठीक है, फिर मिलते हैं!", "[happy] సరే, మళ్ళీ కలుద్దాం!"),
    (r"Okay\.|Got it\.|Okay, stopping it\.|Okay, stopping the task\.|Okay, I stopped the task\.", "[calm] ठीक है।", "[calm] సరే."),
    (r"Done\.|Done!", "[happy] हो गया।", "[happy] అయిపోయింది."),
    (r"Opening (.+?)\.", "[happy] {0} खोल रही हूँ।", "[happy] {0} ఓపెన్ చేస్తున్నాను."),
    (r"Closing (.+?)\.", "[calm] {0} बंद कर रही हूँ।", "[calm] {0} క్లోజ్ చేస్తున్నాను."),
    (r"Volume (\d+) percent\.", "[calm] आवाज़ {0} प्रतिशत है।", "[calm] సౌండ్ {0} శాతం."),
    (r"Sound's back on, at (\d+) percent\.", "[happy] आवाज़ चालू है, {0} प्रतिशत पर।", "[happy] సౌండ్ మళ్ళీ వచ్చింది, {0} శాతం."),
    (r"Muted\.", "[calm] आवाज़ बंद कर दी।", "[calm] సౌండ్ ఆపేశాను."),
    (r"Brightness (\d+) percent\.", "[calm] रोशनी {0} प्रतिशत है।", "[calm] వెలుతురు {0} శాతం."),
    (r"Next one\.", "[happy] अगला गाना।", "[happy] తర్వాత పాట."),
    (r"Going back one\.", "[calm] पिछला गाना।", "[calm] ముందు పాట."),
    (r"Locked\.", "[calm] लॉक कर दिया।", "[calm] లాక్ చేశాను."),
    (r"Got it\. It's saved in Pictures, in the Screenshots folder\.", "[happy] ले लिया। पिक्चर्स में स्क्रीनशॉट्स फ़ोल्डर में है।",
     "[happy] తీశాను. పిక్చర్స్ లో, స్క్రీన్ షాట్స్ ఫోల్డర్ లో ఉంది."),
    (r"On it! I'll tell you when it's done\.|On it, with my offline brain\. I'll tell you when it's done\.", "[happy] कर रही हूँ! हो जाए तो बताती हूँ।",
     "[happy] చేస్తున్నాను! అయిపోగానే చెప్తాను."),
    (r"Sending it on WhatsApp\.", "[happy] व्हाट्सऐप पर भेज रही हूँ।", "[happy] వాట్సాప్ లో పంపిస్తున్నాను."),
    (r"Checking your Gmail\.", "[calm] आपका जीमेल देख रही हूँ।", "[calm] మీ జీమెయిల్ చూస్తున్నాను."),
    (r"Sure, I'll do that right after I finish what I'm doing now\.", "[warm] ठीक है, यह काम ख़त्म करके करती हूँ।", "[warm] సరే, ఈ పని అయ్యాక అది చేస్తాను."),
    (r"I'm already doing that\. I'll tell you as soon as it's done\.", "[warm] वही कर रही हूँ। हो जाए तो बताती हूँ।", "[warm] అదే చేస్తున్నాను. అయిపోగానే చెప్తాను."),
    (r"Okay\. I'll keep working and tell you when it's done\.", "[warm] ठीक है। काम चलता रहेगा, हो जाए तो बताती हूँ।", "[warm] సరే. పని చేస్తూ ఉంటాను, అయిపోగానే చెప్తాను."),
    (r"Your laptop's locked right now\. Unlock it and ask me again\.", "[calm] लैपटॉप अभी लॉक है। खोलकर फिर से कहिए।", "[calm] లాప్టాప్ లాక్ అయి ఉంది. తెరిచి మళ్ళీ చెప్పండి."),
    (r"Searching YouTube for (.+?)\.", "[happy] यूट्यूब पर {0} ढूँढ रही हूँ।", "[happy] యూట్యూబ్ లో {0} వెతుకుతున్నాను."),
    (r"Searching Google for (.+?)\.", "[happy] गूगल पर {0} ढूँढ रही हूँ।", "[happy] గూగుల్ లో {0} వెతుకుతున్నాను."),
    (r"Go ahead, I'll type what you say\. Say stop typing when you're done\.", "[warm] बोलिए, मैं लिखती जाऊँगी। रुकना हो तो कहिए, टाइपिंग बंद करो।",
     "[warm] చెప్పండి, నేను రాస్తాను. ఆపాలంటే, టైపింగ్ ఆపు అని చెప్పండి."),
    (r"Okay, I've stopped typing\.", "[warm] ठीक है, लिखना बंद कर दिया।", "[warm] సరే, రాయడం ఆపేశాను."),
    (rf"Okay, timer set for {_T}, starting now\.", "[happy] ठीक है, {0} {1} का टाइमर शुरू।", "[happy] సరే, {0} {1} టైమర్ మొదలైంది."),
    (rf"(?:\w+, )?[Yy]our {_T} timer is done!", "[happy] आपका {0} {1} का टाइमर पूरा हो गया!", "[happy] మీ {0} {1} టైమర్ అయిపోయింది!"),
    (r"Okay, I'll remind you ((?:in|at|every) .+?)(?: (?:to|about|that) (.+?))?\.", *[_set_for("[happy] ठीक है, {0} याद दिलाऊँगी{1}", "[happy] సరే, {0} గుర్తు చేస్తాను{1}")] * 2),
    (r"Alarm set for (.+?)\. Keep the laptop on and awake for it\.", *[_set_for("[happy] {0} का अलार्म लगा दिया। लैपटॉप चालू रखिएगा", "[happy] {0} అలారం పెట్టాను. లాప్టాప్ ఆన్ లో ఉంచండి")] * 2),
    (r"Okay, ((?:in|at|every) .+?) I'll (.+?)\.", *[_set_for("[happy] ठीक है, {0} कर दूँगी{1}", "[happy] సరే, {0} చేస్తాను{1}")] * 2),
    (r"Sure\. For how long\?", "[curious] ज़रूर। कितनी देर का?", "[curious] సరే. ఎంతసేపటికి?"),
    (r"Sure\. (?:What time(?: .+)?|When should I remind you)\?", "[curious] ज़रूर। कितने बजे?", "[curious] సరే. ఎన్ని గంటలకి?"),
    (r"Okay, cancelled .+\.", "[calm] ठीक है, हटा दिया।", "[calm] సరే, తీసేశాను."),
    (r"You don't have (?:any .+|anything scheduled) right now\.", "[calm] अभी कुछ लगा हुआ नहीं है।", "[calm] ఇప్పుడు ఏమీ పెట్టలేదు."),
    (r"It's (\d+):(\d+) (AM|PM)\.", _times, _times)]
_FIXED = [(re.compile(p), hi, te) for p, hi, te in _FIXED]


def fixed(plain, lang):
    """One of Pluto's own lines (without its mood tag) in Hindi or Telugu, or '' when it isn't one of those known here."""
    for pat, hi, te in _FIXED:
        m = pat.fullmatch((plain or "").strip())
        if m:
            line = hi if lang == "hi" else te
            if callable(line):
                return line(m, lang)
            return line.format(*[_UNIT[lang].get(g, g) for g in m.groups()])
    return ""


# ---- the voice ----
def phonemes(tokenizer, text, lang):
    """The sounds of a Hindi or Telugu sentence, for Pluto's voice (Kokoro)."""
    if lang == "te":
        text = re.sub(r"ం(?![ఀ-౿])", "మ్", text)  # at the end of a word it's an 'm' ('kosam'); it was said 'kosan'
    text = re.sub("[​-‍]", "", text.replace("।", "."))
    said = re.sub(r"\([a-z-]{2,6}\)", "", tokenizer.phonemize(text, lang))  # (marks where it switched to English, not sounds)
    return said.replace("ɭ", "l")
