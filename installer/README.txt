PLUTO - your always-on voice assistant for Windows
===================================================

Say "Hey Pluto", then talk to it like a person:
  - it answers with feelings in its voice, and you can talk over it any time to interrupt
  - open apps and sites on screen, like a person: "open Instagram" uses Windows search, or Chrome and Google
    if the app isn't installed; "close Notepad" closes it
  - answer questions, with memory of the conversation
  - "what's on my screen?", "look at this", "what do you think of this video?"
  - do tasks for you in websites and on the desktop: it clicks, types and runs commands by itself,
    and tries another way when the first one fails
    (for example "check my latest emails", "find my resume and open it", "turn on Bluetooth")
  - ask "what are you doing?" any time; change a running task ("don't close Claude"); new jobs wait their turn
  - build your ideas: "build me a website that tracks my water intake" - it designs it, writes the code
    in Documents\Pluto Projects, tests it, opens it, and publishes it only if you ask and say yes
  - remembers what you ask it to ("remember that my sister's name is Anu"), never passwords or numbers
  - timers, alarms and reminders: "set a timer for 10 minutes", "remind me at 6 to call Mom",
    "wake me up at 7", "how much time is left?", "cancel the timer", "snooze". They ring with a chime,
    a voice and a Windows notification, and still ring after a restart (keep the laptop awake for them)
  - quick built-in jobs, done in seconds:
      Gmail: "read my latest mails", "any new emails?", "delete all the Zomato mails", "archive the Swiggy mails"
      WhatsApp (the Windows app): "send hi to Mom on WhatsApp", "open the STME group in WhatsApp"
      Chrome: "close all tabs", "switch to the YouTube tab"; volume, brightness, Wi-Fi, windows
  - not sure what to say? Ask "what can you do?"
  - a conversation ends by itself after 30 s of quiet, and talk nearby (a film, the TV, other people) is ignored

It works offline with an AI model picked for your PC. With a free Google AI Studio key it is faster
and smarter whenever you are online, and it can do tasks on websites and on your screen.

Safety built in:
  - it never uses the microphone while another app (a call or a meeting) is using it
  - it never types passwords, one-time codes, card numbers or ID numbers
  - it always asks you first before paying or buying anything
  - it deletes, unsubscribes or sends a message only when you asked for that; anything you didn't ask for
    needs your clear "yes" first (a WhatsApp message is checked: the right chat, the words typed, then sent)
  - posting anything publicly always needs your "yes"
  - opening, copying, moving or renaming what you asked for happens at once; any other command that changes
    your PC is shown to you and needs your "yes"; it never touches security settings, passwords, browser
    logins or downloads code


INSTALL  (10-30 minutes, mostly downloads)
-------
1. Right-click Pluto-Setup.zip > Properties > tick "Unblock" > OK.  Then right-click > Extract All.
2. Open the extracted Pluto-Setup folder and double-click "Setup Pluto.cmd".
   If Windows shows "Windows protected your PC", click "More info" > "Run anyway".
3. Answer three questions: your name, an optional Gemini key, and whether Pluto starts with Windows.

Setup checks your RAM, graphics card and free disk space, then downloads the best offline brain:
   graphics card with 8 GB or more (and 16 GB RAM) .... qwen3.5:9b    6.6 GB
   12 GB RAM, or 8 GB RAM with a 4 GB graphics card .... qwen3.5:4b    3.4 GB
   8 GB RAM ............................................ qwen3.5:2b    2.7 GB
   less ................................................ qwen3.5:0.8b  1.4 GB
If the disk is too full it picks a smaller one. You can change it later in Pluto Control > Settings: the new
one downloads in the background, and Pluto switches to it when it's ready.

It installs what is missing with winget (all free): Python 3.12, ffmpeg, Ollama and the Microsoft Visual C++ runtime
(for that last one, Windows may ask for your permission).
Pluto itself goes into %LOCALAPPDATA%\Pluto. It adds "Pluto" and "Pluto Control" to your Desktop.

You need: Windows 10 or 11 (64-bit), a microphone, internet during setup, and about 5-10 GB free.
To only see what setup would do on a PC, open PowerShell in the folder and run:
   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -DryRun


USE
---
  Pluto (Desktop) .......... starts Pluto. It waits quietly for "Hey Pluto".
  Pluto Control (Desktop) .. chat panel: type tasks, see what Pluto heard and said,
                             Talk / Stop task / Dismiss buttons, online-offline switch, settings,
                             and History (past chats: search, read, continue, delete).
  Talk over Pluto .......... it turns down, checks it's you, stops and listens. "stop" just makes it quiet.
  Ctrl+Alt+R ............... talk without the wake word (Ctrl+Alt+J if R is taken on your PC).
  "bye" .................... Pluto leaves the screen but keeps listening for "Hey Pluto".
  "go offline" / "go online" switch brains.  "stop the task" cancels a job.
  "terminate assistant" .... turns Pluto off.

Free Gemini key (recommended): https://aistudio.google.com/apikey
  Paste it during setup, or later in Pluto Control > Settings.

Optional - let Pluto use YOUR Chrome (with your logins) for web tasks:
  1. Open chrome://extensions and switch on "Developer mode" (top right).
  2. Click "Load unpacked" and choose  %LOCALAPPDATA%\Pluto\app\pluto-bridge-extension
  Pluto then opens its own tabs in your Chrome and never touches your other tabs.
  Without it, Pluto uses a separate Chrome window where you sign in once (Microsoft Edge if Chrome isn't installed).

Optional - tell Pluto about yourself: edit %LOCALAPPDATA%\Pluto\app\me.md


PRIVACY
-------
  - Speech recognition, the voice and the offline brain run on your PC.
  - Online mode sends your question (and for screen tasks a screenshot) to Google Gemini with YOUR key.
  - Say "go offline" to keep everything on your PC.
  - Pluto Control only works on this PC (127.0.0.1) and needs a secret token, so websites can't use it.
  - Chat history stays on your PC (%LOCALAPPDATA%\Pluto\app\history). Turn it off or clear it in
    Pluto Control > Settings / History.
  - Pluto's log (what it heard and did, for fixing problems) is kept 7 days; change it in Settings.


HELP
----
  Not hearing you? Pluto Control > Settings > Mic check shows the mic level and what Pluto heard,
  and lets you pick which microphone to use (Pluto picks the best one by itself unless you do).
  No microphone, or it's off? Pluto tells you, and you can still type to it in Pluto Control. Check
  Windows Settings > Privacy & security > Microphone > "Let desktop apps access your microphone".
  Answers say "Google refused your Gemini key"? Make a new key at https://aistudio.google.com/apikey
  and paste it in Pluto Control > Settings.
  Something not working? Pluto Control > Settings > Report a problem saves a report on your PC with
  private details taken out (nothing is sent). Read it, then attach it to a new issue at
  https://github.com/vedanth-raj/Pluto/issues if you want help.


UNINSTALL
---------
  Start menu > Pluto > Uninstall Pluto.


LICENSE
-------
  Pluto is free for personal, school and other noncommercial use. You may not copy it on to others, change it or
  sell it. The full terms are in LICENSE.txt. To share Pluto, share its website or GitHub page.
