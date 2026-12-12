<div align="center">

<img src="website/favicon.svg" width="72" alt="Pluto">

# Pluto

**Talk to your laptop. It actually does things.**

A free, private voice assistant for Windows that listens, understands what you mean and gets work done.

[**Download PlutoSetup.exe**](https://github.com/vedanth-raj/Pluto/releases/latest/download/PlutoSetup.exe) · [Website](https://main.dawsg4yjdurrr.amplifyapp.com) · [How it works](#how-it-works) · [Privacy](#privacy-and-safety)

<img src="docs/screenshots/website-hero.png" alt="The Pluto website: Talk to your laptop. It actually does things." width="900">

</div>

---

## What Pluto does

| | |
|---|---|
| **Talk the way you talk** | Say "Hey Pluto" and speak. Interrupt it any time: it lowers its voice, checks it's really you, and listens. Pause mid-sentence and it waits for the rest. |
| **Feelings in its voice** | Warm, natural answers. Happy for good news, gentle when things are hard. |
| **It does the work** | Opens apps the way a person would (Windows search, then the app comes to the front), works in your own signed-in Chrome, and tries another way when the first one fails. |
| **Your apps first** | "Send a message on WhatsApp" uses the WhatsApp app if it's installed, and the website in Chrome if it isn't. Say "in the browser" to choose the website. |
| **Understands context** | Right after "open WhatsApp", "open the Design team group" means the group inside WhatsApp. |
| **Builds your ideas** | "Build me a habit tracker website": Pluto designs it, writes the code, runs and tests it, and opens it for you. Publishing only after your yes. |
| **Sees your screen** | "What do you think of this?" Pluto looks and answers. |
| **Remembers** | "Remember that I like dark mode." Passwords and numbers are never kept. |
| **Works offline** | No internet? Pluto still does things on your screen (opens apps and chats, ticks boxes, types, changes settings) with an AI model on your laptop. Setup picks the best one for your PC. |
| **Your phone too** | Message Pluto from anywhere on Telegram (free): "read me my new mails", "send me my resume", "send me a screenshot". Off until you connect it. |
| **Hindi and Telugu** | Speak or type either one, and Pluto answers in it. |
| **Your documents** | "Summarise my project report", "what does my resume say about Python?", "quiz me on my physics notes". Word, PowerPoint, Excel and text files work offline too. |
| **Several jobs at once** | Up to three at the same time, and jobs on a schedule: "every morning at 8, read me my new mails". |
| **Gmail in seconds** | "Delete every newsletter" (every page of them, checked at the end), "which mails need a reply?", "open the mail from Raja". |
| **Your choice of AI** | Free Google Gemini by default, the AI on your laptop offline, and a backup of your choice (OpenRouter, Groq, OpenAI, LM Studio...) when Google is busy. |
| **Ask first, or don't** | Pluto checks with you before changes; switch on "Don't ask" and it just does what you ask. Paying and buying always ask. |
| **Job hunting** | "Find 5 AI startups in Hyderabad that take interns and cold mail them my resume": Pluto searches, reads each company's own site for the careers address it publishes (never a guessed one), makes a one-page resume for each from your own resume's words, writes each mail, and sends it from your Gmail. It follows the job-search wishes you write in your notes. |
| **Add-ons and connectors** | Connect Canva, Notion or Linear with one click (you sign in and allow Pluto in your own browser), or add any MCP add-on. All optional. |
| **Instant commands** | Volume, brightness, media, windows, tabs, Wi-Fi, Bluetooth, night light, dark mode, battery: done in under a second, with no AI and no internet. |
| **Hears you clearly** | On NVIDIA graphics, a large speech model runs on the GPU in about half a second. |

## Pluto Control

A calm place to type or talk, watch tasks happen in plain words, stop anything with one click, and pick up past conversations. Light and dark themes (Settings > Look: System, Light or Dark) also change the "Ask Pluto" bar.

<p align="center">
<img src="docs/screenshots/panel-light.png" width="260" alt="Pluto Control: chat with a task in progress">
<img src="docs/screenshots/history-light.png" width="260" alt="Pluto Control: history">
<img src="docs/screenshots/panel-dark.png" width="260" alt="Pluto Control: dark mode">
</p>
<p align="center">
<img src="docs/screenshots/connect-light.png" width="260" alt="Pluto Control: connect a free Gemini key after install">
<img src="docs/screenshots/welcome-light.png" width="260" alt="Pluto Control: welcome and suggestions">
<img src="docs/screenshots/settings-light.png" width="260" alt="Pluto Control: settings">
</p>

<sub>Screenshots use demo data only.</sub>

## How it works

1. **Download** [`PlutoSetup.exe`](https://github.com/vedanth-raj/Pluto/releases/latest/download/PlutoSetup.exe). One small file, no account.
2. **Double-click it.** Setup checks your RAM, graphics card and disk, installs what's missing (Python 3.12, ffmpeg, Ollama and the Microsoft Visual C++ runtime, through winget), downloads the voice and speech models, picks the best offline AI model for your hardware, and adds **Pluto** and **Pluto Control** to your desktop.
3. **Say "Hey Pluto".** Or open Pluto Control and type. For online answers and tasks, paste a free [Gemini key](https://aistudio.google.com/apikey) into the **Connect** card that Pluto Control shows after install (or Settings > Brain any time). Pluto checks the key with Google before saving it, and it stays on your PC.
4. **Updates.** Pluto Control shows when a new version is out (Settings > About > Check for updates). From 1.2.4 on, **Update now** downloads it, checks that it's exactly the file published here, and opens the installer. Your name, key, settings and history stay.

> Windows may say *"Windows protected your PC"* because Pluto isn't code-signed yet. Click **More info**, then **Run anyway**. Pluto itself goes into your own user folder (`%LOCALAPPDATA%\Pluto`). Windows may ask for permission if a part Pluto needs, such as the Microsoft Visual C++ runtime, isn't on your PC yet.

| Your PC | Offline model |
|---|---|
| Graphics card with 8 GB or more, and 16 GB RAM | `qwen3.5:9b` |
| 12 GB RAM, or 8 GB RAM with a 4 GB graphics card | `qwen3.5:4b` |
| 8 GB RAM | `qwen3.5:2b` |
| Less | `qwen3.5:0.8b` |

## Privacy and safety

- **Speech stays on your PC.** Speech recognition (faster-whisper) and Pluto's voice (Kokoro) run locally. Audio is never saved or uploaded.
- **Quiet during calls.** When another app uses the microphone, Pluto closes it completely.
- **Never your passwords.** It won't type passwords, codes, card or ID numbers.
- **Asks first.** Paying, buying and posting publicly always need your yes. Sending, deleting or unsubscribing asks first unless that's exactly what you asked for. Opening, copying, moving or renaming what you asked for happens at once; other commands that change your PC are shown to you first, and risky ones are refused.
- **History on your PC.** Turn saving off or clear it any time in Pluto Control (clearing it also clears Pluto's log).
- **Clear about what goes online.** When online, Pluto sends Google Gemini, with your own key: the words of your question and the last few lines of the conversation, the names of the apps you have open, what you asked it to remember, and your recent requests. For a task, or when you ask about your screen or one of your documents, a picture of the screen or the page, or that document, goes too. On a free key, [Google says](https://ai.google.dev/gemini-api/terms#data-use-unpaid) it may use them to improve its products and people may review them.
- **Only if you turn them on.** Your phone: your messages to Pluto and its answers pass through Telegram. A backup AI: your questions also go to the service you picked. Add-ons: they run on your PC and get what Pluto asks them. Connectors (Canva, Notion...): what Pluto asks them goes to that service, with the key you gave it, which stays on your PC.
- **Job hunting.** Company websites are read straight from your laptop. To make a resume for a job, your resume file goes to Gemini once to be copied out, and only its own words are used. Mails go only to addresses a company publishes or that you give, and only when you asked for them to be sent.
- **Offline when you want.** For anything private, say "go offline": your questions and your screen stay on your laptop, and a job already running stops using the internet too.

## Requirements

Windows 10 or 11 (64-bit) · 8 GB RAM (16 GB recommended) · 5 to 10 GB free disk · a microphone.
Optional: an NVIDIA graphics card (faster, more accurate listening) and a free Gemini key (online answers and tasks).

## Things to try

"Open WhatsApp" · "Close everything except Claude" · "Play lofi music on YouTube" · "Summarise my project report" · "Which mails need a reply?" · "Delete every newsletter in my Gmail" · "Remind me tomorrow afternoon to pay rent" · "Open the Design team group" · "Set a timer for 10 minutes" · "Remind me at 6 to call Mom" · "Send hi to Mom on WhatsApp" · "Set the volume to 40" · "Minimise this window" · "Turn on night light" · "What's on my screen?" · "Check my latest emails" · "Find my resume and open it" · "Turn on Bluetooth" · "Build me a habit tracker" · "What are you doing?" · "Don't close Claude" (while a task runs) · "Stop the task" · "Go offline" · "Bye"

## Website

Live at **https://main.dawsg4yjdurrr.amplifyapp.com** (AWS Amplify Hosting). The source is in [`website/`](website): plain HTML, CSS and JavaScript, no build step.

## Building from source

```powershell
# the setup package (privacy-checked zip)
powershell -ExecutionPolicy Bypass -File .\build_package.ps1
# the one-click installer: dist\PlutoSetup.exe
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

Run from source with Python 3.12 and the packages in `installer/requirements.txt`: `pythonw assistant.py --supervise`, then `pythonw control.py --open` for the panel.

| File | What it is |
|---|---|
| `assistant.py` | Pluto: wake word, conversation, the brain (Gemini online, local Qwen offline), routing |
| `voice.py` | Ears (faster-whisper, GPU when available), voice with moods (Kokoro), talking over Pluto |
| `agent.py`, `desktop.py` | Hands: the browser agent (your Chrome) and the desktop agent (mouse, keyboard, PowerShell) |
| `local_agent.py`, `uia.py` | The offline helper: does screen tasks with the local model, reading windows through Windows UI Automation |
| `quick.py` | Instant commands (volume, windows, tabs, media, brightness, switches), no AI needed |
| `builder.py` | Turns ideas into working projects |
| `control.py`, `control.html` | Pluto Control, served only on `127.0.0.1` with a secret token |
| `overlay.py` | The glowing screen edge and the "Ask Pluto" bar |
| `sessions.py` | Conversation history (local files) |
| `micguard.py` | Closes the mic while another app uses it, and while the screen is off if you like |
| `timers.py` | Timers, alarms and reminders (kept on your PC, so they ring after a restart) |
| `fastjobs.py`, `chatsend.py`, `ocr.py` | Fast built-in jobs: Gmail clean-ups and reads, WhatsApp sends checked on screen (Windows OCR) |
| `report.py` | Report a problem: a short log summary with names, emails and numbers removed; nothing is sent |
| `pluto-bridge-extension/` | Optional Chrome extension so tasks run in your own Chrome |
| `installer/` | Setup, uninstall, requirements |

## What's new in 1.2.5

- **Job hunting:** search, find the careers address each company publishes, a one-page resume made for each job from your own resume, and a tailored cold mail sent from your Gmail. All of it follows the job-search wishes in your notes.
- **Connectors:** connect Canva, Notion or Linear in Pluto Control, by signing in to them in your browser. Optional.

- **Your phone:** message Pluto on Telegram from anywhere, and it works on your laptop (off until you connect it in Settings).
- **Hindi and Telugu:** speak or type either one; Pluto answers in it.
- **Your documents:** ask about a PDF, Word, PowerPoint, Excel or text file on your laptop.
- **Several jobs at once,** jobs on a schedule, and MCP add-ons.
- **Gmail done properly:** "delete every newsletter" now goes through every page and checks before it says it's done, one Gmail tab is reused instead of a new one each time, and "which mails need a reply?" and "open the mail from X" take seconds.
- **Quicker:** "close everything except Claude", and "play lofi music on YouTube" now plays it; most everyday requests are done in about a second.
- **A backup AI of your choice** for when Google's free AI is busy or at its limit.
- **"Don't ask" mode,** like a bypass mode: no yes-or-no about what you asked for. Paying, buying, and sending, deleting or posting you didn't ask for still ask.
- **Safer and more private:** about 100 problems found by careful reviews were fixed (going offline now really is offline, money and codes are checked everywhere, it never types into a window you switched to), two Windows users on one PC each get their own Pluto, and the privacy notes say exactly what goes online.
- **New licence:** from 1.2.5 Pluto is free for personal, school and other noncommercial use (PolyForm Strict 1.0.0).

## What's new in 1.2.4

- **Works on more PCs:** Windows user names with letters like é or राज, PCs without the Microsoft Visual C++ runtime (setup installs it), PCs whose Python is 32-bit or ARM, and PCs where Hyper-V, WSL or Docker keeps Pluto's port for itself.
- **Update now** in Pluto Control: from this version on, it downloads the next version, checks that it's exactly the file published here, and opens its installer.
- **Muted microphone?** Pluto tells you instead of staying silent.
- **More private:** talk that Pluto recognises as not meant for it isn't written to its log or kept in your History.
- **Lighter:** about 1 GB less memory reserved, and the mic closes when the lid is shut, or on battery with the screen off, so a laptop can go to sleep.

## What's new in 1.2.3

- **Timers, alarms and reminders.** "Set a timer for 10 minutes", "remind me at 6 to call Mom", "wake me up at 7", "how much time is left?", "snooze". Pluto chimes, says it and shows a notification; they still ring after a restart.
- **Fast built-in jobs, in seconds:** Gmail ("delete all the Zomato mails", "read my latest mails"), WhatsApp ("send hi to Mom on WhatsApp", checked on screen before Enter), Chrome tabs, zoom and page keys.
- **No second "are you sure?"** for a delete, unsubscribe or send you asked for. Anything you didn't ask for still asks, and payments always ask.
- **Pick your microphone** in Pluto Control (Mic check), and **Report a problem** in Settings (names, emails and numbers removed; nothing is sent).
- **Steadier:** conversations end after 30 s of quiet, talk from a film nearby is ignored, no-mic and refused-key cases are handled, settings saves survive a power cut, Edge is used when there's no Chrome, a second monitor gets the right clicks, a failing graphics card doesn't make Pluto deaf, opening an app never types into your chat, and uninstall removes only Pluto's own files.

## What's new in 1.2.2

- "Type hello team in the message box" (offline) is done in about a second, without the AI model: Pluto finds the box you named, types, and tells you it hasn't sent anything. Sending, pressing Enter, password-like boxes and anything more complex still go step by step as before.

## What's new in 1.2.1

- Pluto ignores its own voice, and stops listening after an answer while a video or music is playing.
- "Stop and close Chrome" stops the task and does the rest; stop also works while the offline model is deciding.
- More commands are understood as instant ones ("to turn off the Wi-Fi", "close it on my screen", "okay, just close it"), and a named window or "right now" works even during a task.
- Offline typing goes in the box you named and never clicks another chat first; an offline task ends by saying what was done.
- The offline brain starts with Pluto, so the first offline task doesn't wait about 10 seconds.
- Updating keeps your name, key, offline model, settings and history.

## What's new in 1.2

- **Tasks work offline.** With no internet (or no Gemini key), Pluto does screen tasks with the AI model on your laptop instead of asking for a connection: open a WhatsApp chat, tick a box, type a message, change a setting. If the internet drops mid-task, it carries on offline.
- **Instant commands.** Volume, brightness, media keys, minimise/close/switch windows, tabs, Wi-Fi, Bluetooth, airplane mode, night light, dark mode and battery: under a second, no AI.
- **No more repeats.** Asking for the same thing twice doesn't run it twice, "stop" also clears anything waiting in line, and a task that's stuck stops instead of looping.
- **Faster offline answers.** A shorter offline prompt (about twice as fast), the model is kept warm, and a lost connection is noticed at once instead of after a long wait.
- Pluto Control says which offline model suits which PC.

## What's new in 1.1

- Light mode for Pluto Control and the "Ask Pluto" bar, following Windows or your choice.
- Connect your free Gemini key right in Pluto Control after install; a wrong key is caught before it's saved.
- Tasks for apps like WhatsApp, Spotify or Instagram use the installed app first, then the website.
- A new app icon, update check, and copy buttons on Pluto's answers.

## License

Pluto is free for personal, school and other noncommercial use. You may not redistribute it, change it or sell it. See [LICENSE](LICENSE) (PolyForm Strict 1.0.0).

This covers Pluto 1.2.5 and later. Versions up to 1.2.4 came out under the MIT License and keep it.
