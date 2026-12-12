<#
.SYNOPSIS
  Builds dist\Pluto-Setup.zip, the installer you can share.

.DESCRIPTION
  Only a fixed list of files goes in (code, icon, extension, installer). Then every file is scanned for private
  data (API keys, email addresses, phone numbers, personal names) and the build fails if anything is found.
  Never shipped: me.md, gemini_key.txt, cache\, logs\, chrome-profile\, tests\, pluto-bridge-extension\config.js.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\build_package.ps1
#>
param([string]$Version = "")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Version) {  # the release number lives in VERSION (also the GitHub release tag: v<VERSION>)
    $vf = Join-Path $Root "VERSION"
    $Version = if (Test-Path $vf) { (Get-Content $vf -Raw).Trim() } else { Get-Date -Format "yyyy.MM.dd" }
}
$Inst = Join-Path $Root "installer"
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $Dist "Pluto-Setup"
$Zip = Join-Path $Dist "Pluto-Setup.zip"

$AppFiles = "assistant.py", "voice.py", "micguard.py", "apps.py", "overlay.py", "agent.py", "desktop.py",
            "bridge.py", "cdp.py", "control.py", "control.html", "sessions.py", "builder.py", "uia.py", "quick.py",
            "local_agent.py", "fastjobs.py", "chatsend.py", "ocr.py", "report.py", "timers.py", "routines.py", "tongues.py", "phone.py", "addons.py", "docs.py", "otherai.py",
            "research.py", "resume.py", "connectors.py",
            "pluto.ico"
$ExtFiles = "manifest.json", "bg.js"
$InstAppFiles = "requirements.txt", "uninstall.ps1", "me.template.md"
$TopFiles = "setup.ps1", "Setup Pluto.cmd", "README.txt"

# 1. Fresh staging folder (build output only)
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
if (Test-Path $Zip) { Remove-Item $Zip -Force }
New-Item -ItemType Directory -Force (Join-Path $Stage "app\pluto-bridge-extension") | Out-Null
foreach ($f in $AppFiles) { Copy-Item (Join-Path $Root $f) (Join-Path $Stage "app") }
foreach ($f in $ExtFiles) { Copy-Item (Join-Path $Root "pluto-bridge-extension\$f") (Join-Path $Stage "app\pluto-bridge-extension") }
foreach ($f in $InstAppFiles) { Copy-Item (Join-Path $Inst $f) (Join-Path $Stage "app") }
foreach ($f in $TopFiles) { Copy-Item (Join-Path $Inst $f) $Stage }
foreach ($to in $Stage, (Join-Path $Stage "app")) { Copy-Item (Join-Path $Root "LICENSE") (Join-Path $to "LICENSE.txt") }
[IO.File]::WriteAllText((Join-Path $Stage "app\VERSION"), $Version, (New-Object Text.UTF8Encoding $false))

# 2. Privacy check: private files must not be there, and no file may contain secrets or personal data
$problems = @()
$privateNames = "me.md", "gemini_key.txt", "config.js", "control_token.txt", "pluto_settings.json", "apps.json", "phone.json", "addons.json", "other_ai.json", "connectors.json"
$files = Get-ChildItem $Stage -Recurse -File
foreach ($f in $files) {
    if ($privateNames -contains $f.Name) { $problems += "private file: $($f.FullName)" }
    if ($f.FullName -match '\\(logs|cache|chrome-profile|__pycache__|tests|history)\\') { $problems += "private folder: $($f.FullName)" }
}
$personal = 'C:\\Users\\[A-Za-z]'
$wordsFile = Join-Path $Root "private_words.txt"  # optional and git-ignored: your own names and words (one regex per line)
if (Test-Path $wordsFile) {
    $extra = @(Get-Content $wordsFile | Where-Object { $_.Trim() -and -not $_.StartsWith("#") } | ForEach-Object { $_.Trim() })
    if ($extra.Count) { $personal += "|" + ($extra -join "|") }
}
$patterns = [ordered]@{
    "API key"        = 'AQ\.[A-Za-z0-9_\-]{20,}|AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9]{20,}'
    "email address"  = '[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+\.[A-Za-z0-9.\-]*[A-Za-z]{2,}'
    "phone number"   = '\+91[\s\-]?\d{5}|\b[6-9]\d{9}\b'
    "personal data"  = $personal
}
foreach ($f in $files | Where-Object { $_.Extension -ne ".ico" }) {
    $text = [IO.File]::ReadAllText($f.FullName)
    foreach ($kind in $patterns.Keys) {
        foreach ($m in [regex]::Matches($text, $patterns[$kind])) {
            $problems += "$kind in $($f.Name): '$($m.Value)'"
        }
    }
}
foreach ($f in $files | Where-Object { $_.Extension -eq ".py" }) {
    $raw = [IO.File]::ReadAllBytes($f.FullName)
    if ($raw -contains 8) { $problems += "hidden backspace character in $($f.Name) (a broken \b)" }
    # every module of ours that a shipped file imports must be shipped too (else Pluto crashes on start)
    foreach ($m in [regex]::Matches([IO.File]::ReadAllText($f.FullName), '(?m)^\s*(?:import|from)\s+(\w+)')) {
        $mod = $m.Groups[1].Value + ".py"
        if ((Test-Path (Join-Path $Root $mod)) -and -not (Test-Path (Join-Path $Stage "app\$mod"))) {
            $problems += "$($f.Name) imports $mod, which isn't in the package (add it to `$AppFiles)"
        }
    }
}
if ($problems) {
    Write-Host "Build stopped: the package would contain private data." -ForegroundColor Red
    $problems | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
    exit 1
}

# 3. Zip it (by hand: Compress-Archive in Windows PowerShell 5.1 writes "\" in entry names, which breaks some unzip tools)
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$stream = [IO.File]::Open($Zip, [IO.FileMode]::Create)
$archive = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($f in $files) {
        $entry = "Pluto-Setup/" + $f.FullName.Substring($Stage.Length + 1).Replace("\", "/")
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $f.FullName, $entry, [IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
} finally { $archive.Dispose(); $stream.Dispose() }
$kb = [math]::Round((Get-Item $Zip).Length / 1KB)
Write-Host "Built $Zip ($kb KB, version $Version). Privacy check passed: $($files.Count) files, no private data." -ForegroundColor Green
$files | ForEach-Object { "  " + $_.FullName.Substring($Stage.Length + 1) }
