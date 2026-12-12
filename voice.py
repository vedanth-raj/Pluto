"""Ears and mouth, all offline: ffmpeg mic capture, faster-whisper speech-to-text, Kokoro voice with moods.

Recording stops by itself after you stop talking, and drops immediately if a call starts. You can talk over Pluto:
it turns itself down, checks it is really you (not its own voice from the speakers), and stops to listen.
"""
import collections
import difflib
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
import winsound

import numpy as np

import micguard
import tongues

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # speech models are already on disk: never contact the internet

HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL = os.environ.get("LOCALAPPDATA", "")
RATE = 16000
CHUNK = 1600  # 0.1 s of 16-bit mono
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Installed copies keep the voice in <install>\models\kokoro (next to <install>\app); this laptop's dev copy uses ~\.faceless-shorts.
KOKORO_DIR = next((d for d in (os.path.join(os.path.dirname(HERE), "models", "kokoro"),
                                os.path.join(LOCAL, "Pluto", "models", "kokoro"),
                                os.path.join(os.path.expanduser("~"), ".faceless-shorts", "kokoro"))
                   if os.path.exists(os.path.join(d, "kokoro-v1.0.onnx"))), "")


def _find_ffmpeg():
    """ffmpeg on PATH, or where winget puts it (PATH is often not refreshed yet right after setup)."""
    for pattern in (os.path.join(LOCAL, "Microsoft", "WinGet", "Links", "ffmpeg.exe"),
                    os.path.join(LOCAL, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe")):
        hits = glob.glob(pattern)
        if hits:
            return hits[0]
    return "ffmpeg"


FFMPEG = shutil.which("ffmpeg") or _find_ffmpeg()


def list_mics():
    """Every microphone Windows offers, by name (the list in the mic check)."""
    # ffmpeg writes device names in UTF-8. Read with Windows' own code page, "Microphone Array (Intel® Smart Sound
    # Technology)" (most Intel laptops) came back as "Intel® Smart", a name ffmpeg then couldn't open.
    out = subprocess.run([FFMPEG, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN).stderr
    return list(dict.fromkeys(re.findall(r'"([^"]+)" \(audio\)', out or "")))


def mic_device(prefer=None):
    """The mic you picked in the mic check while it's plugged in, else the best one (see pick_mic)."""
    names = list_mics()
    if prefer and prefer in names:
        return prefer
    return pick_mic(names)


BLUETOOTH_MIC = re.compile(r"headset|hands-?free|airpods|buds|airwave|bluetooth|\bbt\b", re.I)


def pick_mic(names):
    """The laptop's own mic first. A Bluetooth earbud mic is used only if there's no other: while it's open, Windows keeps
    the earbuds in call mode (phone-quality sound for everything) and Whisper hears a narrowband voice (8 Dec: Pluto
    picked 'Headset (Noise Airwave Max 5)' just because it came first in the list)."""
    # Not real mics: phone-camera apps, mixers and the silent stand-ins that Teams, Steam and VoiceMeeter install
    real = [n for n in names if not re.search(r"iriun|virtual|stereo mix|\bobs\b|cable|teams audio|steam streaming|"
                                              r"voicemeeter|vb-audio", n, re.I)]
    if not (real or names):
        raise RuntimeError("No microphone found")
    real = real or names
    return next((n for n in real if not BLUETOOTH_MIC.search(n)), real[0])


class Recorder:
    def __init__(self, device=None):
        self.device = device or mic_device()

    def listen(self, max_s=12.0, silence_s=0.9, wait_s=5.0, stop_flag=None):
        """Record one spoken command. Returns float32 audio, or None (nothing said, cancelled or a call started)."""
        p = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "dshow", "-audio_buffer_size", "50",
                              "-i", f"audio={self.device}", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
        frames, noise, spoke, quiet, last_check = [], [], False, 0.0, 0.0
        try:
            while True:
                buf = p.stdout.read(CHUNK * 2)
                if not buf:
                    return None
                x = np.frombuffer(buf, np.int16).astype(np.float32) / 32768
                frames.append(x)
                rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
                t = len(frames) * 0.1  # audio time, counted from the first sound the mic delivers
                if len(frames) <= 3:  # first 0.3 s of audio = background noise level
                    noise.append(rms)
                    continue
                if stop_flag is not None and stop_flag.is_set():
                    return None
                if t - last_check > 0.5:  # a call started while we listen: stop at once
                    last_check = t
                    if micguard.users():
                        return None
                level = max(np.median(noise) * 3.0, 0.012)
                if rms > level:
                    spoke, quiet = True, 0.0
                elif spoke:
                    quiet += 0.1
                    if quiet >= silence_s:
                        break
                if (not spoke and t > wait_s) or t > max_s:
                    break
        finally:
            p.kill()
            p.wait()
        return np.concatenate(frames) if spoke else None


class MicStream:
    """Continuous mic audio. A reader thread timestamps every 0.1 s chunk into a queue."""

    def __init__(self, device):
        self.device, self.p, self.q, self.alive = device, None, queue.Queue(maxsize=600), False

    def start(self):
        self.p = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "dshow", "-audio_buffer_size", "50",
                                   "-i", f"audio={self.device}", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
        self.alive = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while self.alive:
            buf = self.p.stdout.read(CHUNK * 2)
            if len(buf) < CHUNK * 2:
                break
            try:
                self.q.put_nowait((time.time(), np.frombuffer(buf, np.int16).astype(np.float32) / 32768))
            except queue.Full:
                pass
        self.alive = False

    def get(self, timeout=1.0):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self):
        self.alive = False
        if self.p:
            self.p.kill()
            self.p.wait()


class Segmenter:
    """Feed 0.1 s chunks; returns a finished utterance (float32 audio) when someone stops talking."""

    def __init__(self, silence_s=0.7, max_s=8.0, min_s=0.3):
        self.silence_s, self.max_s, self.min_s = silence_s, max_s, min_s
        self.hist = collections.deque(maxlen=60)  # last 6 s of loudness between utterances
        self.pre = collections.deque(maxlen=3)
        self.noise = self.level = 0.0
        self.last_key, self.last_spoke = None, 0.0
        self.reset()

    def reset(self):
        self.buf, self.spoke, self.quiet = [], 0.0, 0.0
        self.gen = getattr(self, "gen", 0) + 1  # a new utterance (or a fresh start): early guesses of the old one don't fit

    @property
    def active(self):
        return bool(self.buf)

    @property
    def key(self):
        """Which utterance, and how much of it has been said: an early guess fits the end only if nothing was said since."""
        return self.gen, round(self.spoke, 1)

    def feed(self, x):
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
        if not self.buf:
            self.hist.append(rms)
        # Background = the quiet end (20th percentile) of the last 6 s. It cannot creep upward the way a
        # running average can (that bug made Pluto slowly go deaf), and the cap means a voice always counts.
        self.noise = float(np.percentile(self.hist, 20)) if len(self.hist) >= 5 else min(rms, 0.01)
        # This laptop's mic is quiet (room ~0.0002, a voice maybe ~0.01), so the floor is low: 0.004.
        level = self.level = min(max(self.noise * 3.0, 0.004), 0.035)
        if rms > level:
            if not self.buf:
                self.buf = list(self.pre)
            self.buf.append(x)
            self.spoke += 0.1
            self.quiet = 0.0
        elif self.buf:
            self.buf.append(x)
            self.quiet += 0.1
            if self.quiet >= self.silence_s:
                return self._end()
        else:
            self.pre.append(x)
        if self.buf and len(self.buf) * 0.1 >= self.max_s:
            return self._end()
        return None

    def _end(self):
        audio, spoke = np.concatenate(self.buf), self.spoke
        self.last_key, self.last_spoke = self.key, spoke
        self.reset()
        return audio if spoke >= self.min_s else None

    def start_with(self, chunks):
        """Carry on an utterance that began while Pluto was still talking (you interrupted it)."""
        self.reset()
        self.buf = list(chunks)
        self.spoke = 0.1 * len(self.buf)


CUDA_DIR = os.path.join(LOCAL, "Programs", "Ollama", "lib", "ollama", "cuda_v12")  # Ollama ships the CUDA libraries
APP_WORDS = ("Claude, ChatGPT, Gemini, WhatsApp, Telegram, Chrome, Gmail, Instagram, YouTube, YouTube Studio, LinkedIn, "
             "Canva, VS Code, Notepad, File Explorer, Settings, Amazon, Naukri, tabs, mails, emails, inbox, unread mails")


def gpu_ok():
    """Can Whisper run on an NVIDIA graphics card here? (uses the CUDA libraries that come with Ollama)"""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
    except Exception:
        return False
    if os.path.isdir(CUDA_DIR) and CUDA_DIR not in os.environ.get("PATH", ""):
        os.environ["PATH"] = CUDA_DIR + os.pathsep + os.environ.get("PATH", "")
    return True


def names_in(text, most=8):
    """The names in what Pluto just said ('It's cold in Chhattisgarh. Shall I tell Mom?' -> ['Chhattisgarh', 'Mom']): hints
    for hearing your reply. Only names, never the sentence: Whisper, unsure of a sound, can repeat its hint as if it had
    heard it. (10 Dec: Pluto's own 'Hey! What's up?' came back that way from Hindi talk nearby, and Pluto answered it.)"""
    out, run, start = [], [], True  # run: the words of the name being read; start: at the first word of a sentence
    for tok in (text or "").split() + ["."]:
        w = re.sub(r"^\W+|\W+$|['’]s\W*$", "", tok)
        inner = re.search(r"[a-z][A-Z]|^[A-Z]{2,}", w)  # WhatsApp, STME: a name even as the first word
        name = w[:1].isupper() and (inner or not start) and w != "OK" and not re.match(r"I(?:['’]|$)", w)
        if name:
            run.append(w)
        if run and (not name or re.search(r"[.!?:,;…]\W*$", tok)):
            whole, run = " ".join(run), []
            if whole.lower() not in [x.lower() for x in out]:
                out.append(whole)
        start = bool(re.search(r"[.!?:…]\W*$", tok)) or (start and not w)
    return out[-most:]


class Ears:
    """Speech to text (faster-whisper). gpu=True: the big, accurate large-v3-turbo on the graphics card when there is
    one (about 0.5 s a command), else small.en on the CPU. Quiet audio is brought up, and app names plus the names in
    what Pluto just said are given as hints, so 'Claude' is not heard as 'cloud'."""

    def __init__(self, model="small.en", threads=4, prompt="Open WhatsApp. Open Telegram. Search Google for.", gpu=False):
        from faster_whisper import WhisperModel
        self.prompt, self.beam, self.device, self.model = prompt, 5, "cpu", None
        self.lock, self.make, self.cpu_model, self.threads = threading.Lock(), WhisperModel, model, threads
        self.on_switch = None  # told why, if the graphics card fails and hearing moves to the CPU
        if gpu and gpu_ok():
            try:
                m = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
                list(m.transcribe(np.zeros(16000, np.float32), language="en")[0])  # proves the CUDA libraries load
                self.model, self.device = m, "cuda"
            except Exception:
                self.model = None  # no turbo model on disk, or the card can't run it: use the CPU
        if self.model is None:
            self.model = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=threads)
            self.beam = 5 if gpu else 1  # commands: careful (beam search); the always-on wake check: fast

    def hear(self, audio, context="", lang="en"):
        """-> (text, sure). sure=False when Whisper itself was unsure (mumbling, noise, someone far away). lang: 'hi' or
        'te' to hear it as Hindi or Telugu."""
        if not len(audio):
            return "", False
        peak = float(np.abs(audio).max())
        if 0 < peak < 0.3:
            audio = audio * (0.5 / peak)  # this laptop's mic is quiet: bring the voice up
        names = names_in(context)
        prompt = (self.prompt + (f" {', '.join(names)}." if names else "")).strip()
        other = () if lang == "en" else (lang,)
        if other:
            prompt = tongues.HINTS[lang]
        with self.lock:  # one at a time: an early guess (made while you pause) and a final hearing never overlap
            try:
                segs = self._transcribe(audio, prompt, *other)
            except Exception as e:
                if self.device != "cuda" or other:  # (the CPU's model knows only English)
                    raise
                # The graphics card failed (out of memory while a game runs, its driver reset after sleep...): every
                # command would fail from now on. Carry on with the CPU model instead, and hear this one again.
                self.model = self.make(self.cpu_model, device="cpu", compute_type="int8", cpu_threads=self.threads)
                self.device = "cpu"
                if self.on_switch:
                    try:
                        self.on_switch(repr(e)[:200])
                    except Exception:
                        pass
                segs = self._transcribe(audio, prompt)
        text = " ".join(s.text for s in segs).strip()
        if not segs:
            return "", False
        lp = float(np.mean([s.avg_logprob for s in segs]))
        sure = lp > -1.0 and all(s.compression_ratio < 2.4 for s in segs) and not (max(s.no_speech_prob for s in segs) > 0.7 and lp < -0.6)
        return text, sure

    def _transcribe(self, audio, prompt, lang="en"):
        segs, _ = self.model.transcribe(audio, language=lang, beam_size=self.beam, vad_filter=True,
                                        initial_prompt=prompt, condition_on_previous_text=False)
        return list(segs)

    def text(self, audio, context=""):
        return self.hear(audio, context)[0]

    def english(self, audio):
        """How sure Whisper is that this is English: 0 to 1. 1.0 when it can't tell (the CPU's model knows only English)."""
        return float(self.languages(audio).get("en", 1.0))

    def which(self, audio, langs):
        """Which language is this? 'en', one of langs ('hi', 'te'), or '' for some other one. 'en' when it can't tell."""
        probs = self.languages(audio)
        return tongues.choose(probs, langs) if probs else "en"

    @property
    def multilingual(self):
        """Can it hear other languages at all? (The CPU's model knows only English.)"""
        return bool(getattr(getattr(self.model, "model", None), "is_multilingual", False))

    def languages(self, audio):
        """How likely each language is: {'en': 0.9, 'hi': 0.05, ...}; {} when it can't tell."""
        if not self.multilingual:
            return {}
        peak = float(np.abs(audio).max()) if len(audio) else 0.0
        if not peak:
            return {}
        try:
            with self.lock:
                _, _, probs = self.model.detect_language(audio * (0.5 / peak) if peak < 0.3 else audio, vad_filter=True)
            return {k: float(v) for k, v in dict(probs or []).items()}
        except Exception:
            return {}  # no speech in it, or the graphics card failed (hear() deals with that)


# ---- Feelings: Pluto's voice follows the mood of what it says ----
# The brain starts each reply with a tag like [happy] or [sympathetic] (it may switch mid-reply). Each mood is a blend
# of Kokoro voices, a speed and a pitch (1.03 = 3% higher at the same pace).
EMOTIONS = {
    "warm": ({"af_heart": 1.0}, 1.05, 1.0),
    "happy": ({"af_heart": 0.75, "af_bella": 0.25}, 1.10, 1.03),
    "excited": ({"af_heart": 0.6, "af_bella": 0.4}, 1.16, 1.05),
    "playful": ({"af_heart": 0.7, "af_sky": 0.3}, 1.12, 1.04),
    "surprised": ({"af_heart": 0.7, "af_bella": 0.3}, 1.10, 1.06),
    "curious": ({"af_heart": 0.85, "af_sky": 0.15}, 1.04, 1.02),
    "calm": ({"af_heart": 0.8, "af_sarah": 0.2}, 0.97, 0.99),
    "serious": ({"af_heart": 0.75, "af_sarah": 0.25}, 1.0, 0.98),
    "sympathetic": ({"af_heart": 0.7, "af_nicole": 0.3}, 0.93, 0.97),
    "sad": ({"af_heart": 0.65, "af_nicole": 0.35}, 0.90, 0.96),
}
INDIAN = {"hf_alpha": 1.0}  # the voice for Hindi and Telugu (each mood's speed and pitch still count)
MOOD_ALIAS = {"neutral": "warm", "friendly": "warm", "kind": "warm", "cheerful": "happy", "glad": "happy", "proud": "happy",
              "enthusiastic": "excited", "thrilled": "excited", "funny": "playful", "teasing": "playful", "amazed": "surprised",
              "shocked": "surprised", "thoughtful": "calm", "relaxed": "calm", "reassuring": "calm", "concerned": "serious",
              "worried": "serious", "gentle": "sympathetic", "caring": "sympathetic", "sorry": "sympathetic",
              "apologetic": "sympathetic", "empathetic": "sympathetic", "disappointed": "sad"}
TAG = re.compile(r"\[\s*([A-Za-z]{2,15})\s*\]\s*")


def clean(text):
    """Text without mood tags (for the screen, the panel and the log)."""
    return re.sub(r"\s{2,}", " ", TAG.sub(" ", text or "")).strip()


# Kokoro's phonemizer spells out words that have no vowels: 'Mm-hm?' came out as 'M. M. H. M.', 'Shh' as 'S. H. H.'.
SPELLED = [(re.compile(r"\b(?:m+-?h+m+|uh-?hm+)\b", re.I), "uh-huh"),
           (re.compile(r"(?<!\d)(?<!\d )\b(?:h?m{2,}|hm)\b", re.I), "hmm"),  # not '5 mm'
           (re.compile(r"\bsh{2,}\b", re.I), "shush")]


def speakable(text):
    """'Mm-hm?' -> 'Uh-huh?', 'Mmm' -> 'Hmm': words the voice says as words, not letters."""
    for pat, word in SPELLED:
        text = pat.sub(lambda m: word.capitalize() if m.group(0)[0].isupper() else word, text)
    return text


def guess_mood(text):
    """Mood for text that has no tag (fixed replies, agent messages)."""
    t = text.lower()
    if re.search(r"\b(sorry|unfortunately|afraid|couldn't|can't|cannot|failed|problem|didn't work|not able)\b", t):
        return "sympathetic"
    if "!" in t and re.search(r"\b(great|awesome|amazing|congrat\w*|wow|love|yay|nice|perfect|fantastic|well done|done)\b", t):
        return "excited"
    if "!" in t:
        return "happy"
    return "curious" if t.rstrip().endswith("?") else "warm"


def feelings(text):
    """'[happy] Great! [calm] Now rest.' -> [('happy', 'Great!'), ('calm', 'Now rest.')]."""
    parts = TAG.split(text or "")
    out = [(guess_mood(parts[0]), parts[0].strip())] if parts[0].strip() else []
    for tag, chunk in zip(parts[1::2], parts[2::2]):
        mood = MOOD_ALIAS.get(tag.lower(), tag.lower())
        if chunk.strip():
            out.append((mood if mood in EMOTIONS else guess_mood(chunk), chunk.strip()))
    return out


def sentences(text):
    """Split for speaking one sentence at a time (Pluto starts sooner). Tiny bits like 'Oh!' stay with a neighbour."""
    out = []
    for s in re.split(r"(?<=[.!?।])\s+", text.strip()):  # (। ends a Hindi sentence)
        if out and (len(out[-1]) < 12 or len(s) < 6):
            out[-1] += " " + s
        elif s:
            out.append(s)
    return out


def quick_start(parts):
    """[(mood, sentence), ...] with a long first sentence cut at an early comma, so Pluto starts speaking sooner: making
    'The moon is drifting away from us, about four centimetres a year.' takes 1.3 s, its first half 0.7 s."""
    if not parts:
        return parts
    mood, s = parts[0]
    m = re.match(r"((?:\S+\s+){2,8}?\S+[,;:])\s+(\S.{12,})$", s)
    return [(mood, m.group(1)), (mood, m.group(2))] + parts[1:] if m else parts


def _words(s):
    return re.findall(r"[a-z'ऀ-ॣఀ-౿]+", (s or "").lower())


HUSH = re.compile(r"\b(stop|wait|hold on|hang on|pause|shut up|be quiet|quiet|enough|one sec(?:ond)?|stop talking|no no)\b")
BACKCHANNEL = re.compile(r"^(?:yeah|yes|yep|yup|ok|okay|right|sure|mm ?hmm|uh ?huh|mhm|hmm|mm|i see|got it|cool|nice|alright|"
                         r"all right|oh|ah|wow|true|exactly)(?: (?:yeah|yes|okay|ok|right|sure|nice))?$")


def like_spoken(heard, spoken):
    """Hindi or Telugu: is this Pluto's own line heard back? Compared by sound, since the same line is spelled a little
    differently each time it's heard."""
    a, b = tongues.rough(heard).replace(" ", ""), tongues.rough(spoken).replace(" ", "")
    if len(a) < 4:
        return a in b
    same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size >= 3)
    return same >= 0.55 * len(a)


def barge_verdict(heard, spoken):
    """What the mic caught while Pluto talked: 'talk' (you want to say something), 'stop' ('stop', 'wait'...),
    'ignore' (a short 'mm-hm' or 'yeah') or 'echo' (Pluto's own voice from the speakers, or nothing)."""
    w = _words(heard)
    lang = tongues.script(spoken)
    if lang and w:
        if HUSH.search(" ".join(w)) or tongues.quick(heard, tongues.script(heard) or lang) in ("stop", "pause", "mute"):
            return "stop"
        if like_spoken(heard, spoken):
            return "echo"
        return "ignore" if tongues.yes_no(heard) == "yes" else "talk"
    if not w or " ".join(w) in ("you", "thank you", "the", "a", "i", "uh", "um"):
        return "echo"
    sw = _words(spoken)
    m = HUSH.search(" ".join(w))
    if m and m.group(0) not in " ".join(sw):
        return "stop"
    if BACKCHANNEL.match(" ".join(w)):
        return "ignore"
    if len(w) == 1:
        return "echo" if w[0] in sw else "talk"
    # Echo repeats runs of Pluto's words in order; your own sentence shares at most a few loose words with it.
    pairs, covered = set(zip(sw, sw[1:])), set()
    for i in range(len(w) - 1):
        if (w[i], w[i + 1]) in pairs:
            covered |= {i, i + 1}
    return "echo" if len(covered) >= 0.5 * len(w) else "talk"


def strip_echo(heard, spoken):
    """Drop Pluto's own words (a run of 2+ in the same order) that the mic caught at the start of what you said."""
    sw = _words(spoken)
    pairs, toks = set(zip(sw, sw[1:])), heard.split()
    keys = [(_words(t) or [""])[0] for t in toks]
    k = 0
    while k + 1 < len(keys) and (keys[k], keys[k + 1]) in pairs:
        k += 1
    return " ".join(toks[k + 1:]).strip() if k >= 1 else heard


def espeak_data(path, shared=None):
    """Where the voice's pronunciation data (espeak-ng) is, on a path of plain English letters. espeak can't open a path
    with any others, and then it doesn't just fail: it ends the whole program. So for a Windows user called José or राज,
    Pluto would crash at every start; for them the data (18 MB) is copied once to a folder every user has."""
    if path.isascii():
        return path
    shared = shared or os.path.join(os.environ.get("ProgramData", "C:/ProgramData"), "Pluto", "espeak-ng-data")
    if not os.path.exists(os.path.join(shared, "phontab")):
        part = f"{shared}.{os.getpid()}"
        shutil.copytree(path, part)
        os.replace(part, shared)
    return shared


class Mouth:
    """Pluto's voice (Kokoro, offline) with feelings.

    It speaks sentence by sentence (the first one starts while the rest is still being made), and it can be stopped at
    any moment or turned down while you talk over it. It keeps a note of how loud it is at the speaker every 20 ms,
    so the ears can tell its own voice (echo) from yours.
    """
    RATE = 24000

    def __init__(self, voice="af_heart", speed=1.0):
        self.voice, self.speed, self.tts, self.sd = voice, speed, None, None
        self.lock, self.stop_ev = threading.Lock(), threading.Event()
        self.styles, self.text = {}, ""
        self.made = {}  # short lines already turned into sound ('Yes?', 'One sec.'): they play at once next time
        self.ref = collections.deque(maxlen=4000)  # (time it reaches the speaker, loudness) every 20 ms
        self.gain = self.target = 1.0
        self.playing, self.started, self.heard_until = False, 0.0, 0.0
        self.on_level = None  # called with Pluto's loudness every 20 ms while it talks (the glow waves with it)
        try:
            import espeakng_loader
            from kokoro_onnx import Kokoro
            from kokoro_onnx.config import EspeakConfig
            data = espeak_data(espeakng_loader.get_data_path())
            self.tts = Kokoro(os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"), os.path.join(KOKORO_DIR, "voices-v1.0.bin"),
                              espeak_config=EspeakConfig(data_path=data))
        except Exception:
            self.tts = None  # falls back to the Windows voice
        try:
            import sounddevice
            self.sd = sounddevice
        except Exception:
            self.sd = None  # still talks, but can't be interrupted by voice
        self.can_interrupt = bool(self.tts and self.sd)

    def style(self, mood):
        if mood not in self.styles:
            try:
                mix = INDIAN if mood == "indian" else EMOTIONS[mood][0]
                self.styles[mood] = sum(w * self.tts.get_voice_style(v) for v, w in mix.items()).astype(np.float32)
            except Exception:
                self.styles[mood] = self.voice
        return self.styles[mood]

    def render(self, text, mood="warm"):
        """One sentence -> float32 audio at 24 kHz in that mood, evened out in loudness, with a short pause after.
        Short lines are kept (read-only), so 'Yes?' after 'Hey Pluto' needs no time to make."""
        key = (text, mood)
        if key in self.made:
            return self.made[key]
        out = self._render(text, mood)
        if len(text) <= 60:
            if len(self.made) > 300:
                self.made.clear()
            self.made[key] = out
        return out

    def warm_up(self, lines):
        """Make Pluto's fixed short lines ahead of time (in the background, at start-up)."""
        for text in lines:
            for mood, s in [(m, s) for m, chunk in feelings(text) for s in sentences(chunk)]:
                try:
                    self.render(s, mood)
                except Exception:
                    pass

    def _render(self, text, mood):
        _, speed, pitch = EMOTIONS.get(mood, EMOTIONS["warm"])
        # Higher or lower voice at the same pace: make it a little slower/faster, then play it back faster/slower.
        lang = tongues.script(text)
        if lang:  # Hindi or Telugu: Kokoro's Hindi voice, with that language's sounds (measured: both understood exactly)
            said = tongues.phonemes(self.tts.tokenizer, speakable(text)[:400], lang)
            x, sr = self.tts.create(said, voice=self.style("indian"), speed=speed * self.speed / pitch, lang=lang, is_phonemes=True)
        else:
            x, sr = self.tts.create(speakable(text)[:500], voice=self.style(mood), speed=speed * self.speed / pitch, lang="en-us")
        x = np.asarray(x, np.float32)
        step = pitch * sr / self.RATE
        if len(x) > 1 and abs(step - 1) > 0.003:
            x = np.interp(np.arange(0, len(x) - 1, step), np.arange(len(x)), x).astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        if rms > 1e-4:
            x *= min(0.08 / rms, 0.95 / (float(np.abs(x).max()) + 1e-6))
        return np.concatenate([x, np.zeros(int(self.RATE * 0.12), np.float32)])

    def say(self, text):
        """Speak (the text may carry [mood] tags). Returns False if it was stopped (you interrupted)."""
        parts = [(m, s) for m, chunk in feelings(text) for s in sentences(chunk)]
        if not parts:
            return True
        with self.lock:
            self.stop_ev.clear()
            self.target, self.text, self.started = 1.0, clean(text), time.time()
            try:
                if self.can_interrupt:
                    try:
                        return self._stream(quick_start(parts))
                    except Exception:
                        if self.stop_ev.is_set():
                            return False  # stopped while the sound device was failing: stay quiet
                return self._simple(clean(text), parts[0][0])
            finally:
                self.playing = False

    def _stream(self, parts):
        ready, pending = queue.Queue(), collections.deque()
        st = {"pos": 0, "done": False, "beat": time.time()}
        finished = threading.Event()

        def produce():  # makes the next sentence while the current one plays
            for mood, s in parts:
                if self.stop_ev.is_set():
                    break
                try:
                    ready.put(self.render(s, mood))
                except Exception:
                    pass
            ready.put(None)

        def play(out, frames, info, status):  # sound card thread: keep it short
            o, n = out[:, 0], 0
            while n < frames and pending:
                a = pending[0]
                k = min(len(a) - st["pos"], frames - n)
                o[n:n + k] = a[st["pos"]:st["pos"] + k]
                n += k
                st["pos"] += k
                if st["pos"] >= len(a):
                    pending.popleft()
                    st["pos"] = 0
            o[n:] = 0
            goal = 0.0 if self.stop_ev.is_set() else self.target
            g0 = self.gain
            g1 = g0 + max(-0.25, min(0.25, goal - g0))  # volume glides (no clicks): ducking and stopping take ~80 ms
            o *= np.linspace(g0, g1, frames, dtype=np.float32)
            self.gain = g1
            lag = info.outputBufferDacTime - info.currentTime
            when = time.time() + (lag if 0 < lag < 1 else 0.1)
            lvl = float(np.sqrt(np.mean(o * o)))
            self.ref.append((when, lvl))
            if lvl > 0.002:
                self.heard_until = when + frames / self.RATE
            if self.on_level:
                self.on_level(lvl)
            st["beat"] = time.time()
            if (self.stop_ev.is_set() and g1 <= 0) or (st["done"] and not pending and n == 0):
                raise self.sd.CallbackStop

        threading.Thread(target=produce, daemon=True).start()
        self.gain = 1.0
        with self.sd.OutputStream(samplerate=self.RATE, channels=1, dtype="float32", blocksize=480, latency="low",
                                  callback=play, finished_callback=finished.set):
            self.playing = True
            while not finished.wait(0.03):
                while True:
                    try:
                        a = ready.get_nowait()
                    except queue.Empty:
                        break
                    if a is None:
                        st["done"] = True
                    else:
                        pending.append(a)
                if time.time() - st["beat"] > 3:
                    break  # the sound device stopped asking for audio (unplugged?)
        return not self.stop_ev.is_set()

    def _simple(self, text, mood):
        """No live sound device: play a whole wav file (can still be stopped, not ducked)."""
        self.playing = True
        try:
            if self.tts:
                try:
                    samples = self.render(text[:600], mood)
                    path = os.path.join(tempfile.gettempdir(), "pluto_say.wav")
                    with wave.open(path, "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(self.RATE)
                        w.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
                    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                    self.stop_ev.wait(len(samples) / self.RATE)
                    winsound.PlaySound(None, 0)
                    return not self.stop_ev.is_set()
                except Exception:
                    pass
            # The words go in an environment variable, never into the command itself: PowerShell also ends a '...'
            # string at a curly quote (’), so a message read aloud could otherwise break the command or run code.
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Add-Type -AssemblyName System.Speech; "
                            "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:PLUTO_SAY)"],
                           env=dict(os.environ, PLUTO_SAY=text[:600]), creationflags=NOWIN)
            return True
        finally:
            self.heard_until = time.time()

    def stop(self):
        """Stop talking now (fades out in about 80 ms)."""
        self.stop_ev.set()
        if not self.can_interrupt:
            winsound.PlaySound(None, 0)

    def duck(self, level=1.0):
        """Turn the voice down while you talk over it (1.0 = back to normal)."""
        self.target = level

    def busy_at(self, t):
        """Could a mic chunk read at time t contain Pluto's own voice?"""
        return t >= self.started and (self.playing or t < self.heard_until + 0.4)

    def level(self, t0, t1):
        """How loud Pluto was at the speaker between t0 and t1 (0 = silent)."""
        best = 0.0
        for when, lvl in reversed(list(self.ref)):  # newest first (a copy: the sound card thread keeps adding)
            if when < t0:
                break
            if when <= t1 and lvl > best:
                best = lvl
        return best


class BargeIn:
    """While Pluto talks: is that you, or Pluto's own voice coming back from the speakers?

    1. Loudness (fast): for 0.3 s the mic is clearly louder than Pluto's echo can be -> Pluto turns itself down.
    2. Words (0.6 s later): a quick Whisper listen decides 'talk' / 'stop' (Pluto stops and listens to you) or
       'echo' / 'ignore' (Pluto carries on at full volume).
    How loud the echo is on this PC, and how late it arrives, is learned while Pluto talks and kept in
    cache/echo.json (two numbers). Once the delay is known, Pluto compares against exactly the right moment of its
    own speech, so your voice also gets through in the short gaps between its words.
    """

    def __init__(self, mouth, path):
        self.mouth, self.path, self.hold = mouth, path, 0.0
        self.ratios = collections.deque(maxlen=600)  # mic loudness / Pluto loudness while only Pluto talks
        self.trace = collections.deque(maxlen=900)   # (time, mic loudness) while Pluto talks, to find the delay
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.gain = float(data["gain"])
            self.delay = None if data.get("delay") is None else float(data["delay"])
        except (OSError, ValueError, KeyError, TypeError):
            self.gain, self.delay = 0.1, None
        self.reset()

    def echo_ref(self, t):
        """How loud Pluto was at the moment that would be echoing in the mic chunk read at time t."""
        if self.delay is None:  # not learned yet: anything from the last 0.8 s
            return self.mouth.level(t - 0.8, t)
        return self.mouth.level(t - 0.1 - self.delay - 0.08, t - self.delay + 0.08)

    def reset(self):
        self.recent, self.loud, self.onset, self.voiced = collections.deque(maxlen=60), collections.deque(maxlen=4), None, 0.0

    def feed(self, t, x, noise):
        """One 0.1 s mic chunk read at time t. Returns None, 'duck' or 'check' (time to listen to the words)."""
        self.recent.append((t, x))
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
        ref = self.echo_ref(t)
        loud = rms > max(noise * 4, 0.006) and rms > 2.5 * self.gain * ref
        self.loud.append(loud)
        if self.onset is None:
            self.trace.append((t, rms))
            if ref > 0.02 and not loud:
                self.ratios.append(rms / ref)
            if t >= self.hold and sum(self.loud) >= 3:
                self.onset, self.voiced = t - 0.4, 0.1 * sum(self.loud)
                return "duck"
            return None
        self.voiced += 0.1 * loud  # how long you have really been talking (a 'yeah' is short; a question is not)
        return "check" if t - self.onset >= 1.0 else None

    def chunks(self):
        """What the mic heard from just before you started talking until now."""
        return [x for t, x in self.recent if self.onset is not None and t >= self.onset - 0.2]

    def audio(self):
        c = self.chunks()
        return np.concatenate(c) if c else np.zeros(1600, np.float32)

    def dismiss(self, echo):
        """It was Pluto's own voice (echo=True) or just 'mm-hm': carry on, and expect echo this loud from now on."""
        if echo and self.onset is not None and self.recent:
            seen = [float(np.sqrt(np.mean(x * x))) / r for t, x in self.recent if t >= self.onset
                    for r in [self.echo_ref(t)] if r > 0.01]
            if seen:  # just loud enough that this echo would not count as you next time
                self.gain = float(min(2.0, max(self.gain * 1.2, max(seen) / 2.5 * 1.1)))
                self.save()
        self.hold = (self.recent[-1][0] if self.recent else 0) + 0.5
        self.onset = None
        self.loud.clear()

    def learn(self):
        """After Pluto finishes talking: update how late and how loud its echo is on this PC."""
        self._learn_delay()
        if len(self.ratios) >= 30:
            new = float(np.percentile(self.ratios, 90)) * 1.2
            self.gain = float(np.clip(0.6 * self.gain + 0.4 * new, 0.01, 2.0))
        self.save()

    def _learn_delay(self):
        """Match the mic's loudness to Pluto's own loudness at different delays; a clear match is the echo delay."""
        pts, ref = list(self.trace), list(self.mouth.ref)
        self.trace.clear()
        if len(pts) < 30 or len(ref) < 50:
            return
        rt, rl = np.array([w for w, _ in ref]), np.array([v for _, v in ref])
        mt, mr = np.array([t for t, _ in pts]), np.array([v for _, v in pts])
        cs = np.concatenate([[0.0], np.cumsum(rl)])
        best = (0.0, None)
        for d in np.arange(0.0, 0.72, 0.02):
            lo, hi = np.searchsorted(rt, mt - 0.1 - d), np.searchsorted(rt, mt - d)
            pred = (cs[hi] - cs[lo]) / np.maximum(hi - lo, 1)
            if pred.std() > 1e-6 and mr.std() > 1e-6:
                c = float(np.corrcoef(pred, mr)[0, 1])
                if c > best[0]:
                    best = (c, float(d))
        if best[0] < 0.6:
            return  # no clear echo (quiet speakers, headphones, or the mic cancels it): the wide window is fine
        if self.delay is None or abs(self.delay - best[1]) > 0.1:  # first time, or the sound setup changed
            self.delay = best[1]
            self.ratios.clear()  # loudness ratios measured the old way no longer apply
        else:
            self.delay = round(0.5 * self.delay + 0.5 * best[1], 3)

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"gain": round(self.gain, 4), "delay": self.delay}, f)
        except OSError:
            pass


def beep(kind):
    tones = {"listen": [(880, 70)], "done": [(660, 60)], "busy": [(330, 120)], "error": [(250, 150), (250, 150)],
             "bye": [(660, 50), (440, 70)],  # a quiet conversation ended: back to "Hey Pluto"
             "timer": [(988, 140), (784, 140), (988, 140)]}  # a timer, alarm or reminder is due
    for f, d in tones.get(kind, []):
        try:
            winsound.Beep(f, d)
        except RuntimeError:  # no beep device (Remote Desktop, some PCs): Windows' own sound once, or none
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK if kind == "timer" else winsound.MB_OK)
            except RuntimeError:
                pass
            return  # a beep is only a cue: what comes after it (a timer said, listening) must still happen


def toast(title, msg):
    """Silent Windows notification (used during calls, so nothing is heard by the other person)."""
    # Title and text travel in environment variables, not inside the command: a curly quote (’) in a message or a
    # reminder typed on a phone also ends a PowerShell '...' string, which broke the toast (or could run code).
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "$x.GetElementsByTagName('text').Item(0).InnerText = $env:PLUTO_TOAST_TITLE;"
          "$x.GetElementsByTagName('text').Item(1).InnerText = $env:PLUTO_TOAST_TEXT;"
          "$n = [Windows.UI.Notifications.ToastNotification]::new($x); $n.Tag='pluto'; "
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($n)")
    env = dict(os.environ, PLUTO_TOAST_TITLE=(title or "")[:200], PLUTO_TOAST_TEXT=(msg or "")[:200])
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps], env=env,
                     creationflags=NOWIN)
