<#
.SYNOPSIS
  Installs Pluto, the always-on voice assistant for Windows.

.DESCRIPTION
  1. Checks this PC (RAM, graphics memory, free disk) and picks the best offline brain for it.
  2. Installs what is missing with winget: Python 3.12, ffmpeg, Ollama.
  3. Copies Pluto into its own folder (default %LOCALAPPDATA%\Pluto) with its own Python environment.
  4. Downloads the speech models (Whisper), the voice (Kokoro) and the offline brain (Qwen 3.5 via Ollama).
  5. Adds Desktop and Start menu shortcuts (Pluto, Pluto Control) and, if you want, starts Pluto with Windows.

  Run it again at any time to repair or update; your settings are kept.

.EXAMPLE
  .\setup.ps1 -DryRun            # only show what would happen on this PC
  .\setup.ps1 -Model qwen3.5:2b  # choose the offline brain yourself
#>
param(
    [switch]$DryRun,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Pluto"),
    [ValidateSet("", "qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b")][string]$Model = "",
    [string]$Name = "",
    [switch]$Yes,          # no questions: accept the defaults
    [switch]$NoShortcuts,
    [switch]$NoStartup,
    [switch]$NoLaunch,
    [switch]$SkipModel     # do not download the offline brain now
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppSrc = Join-Path $Here "app"
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
$App = Join-Path $InstallDir "app"
$Venv = Join-Path $InstallDir "venv"
$Kokoro = Join-Path $InstallDir "models\kokoro"
$KokoroUrl = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
$Sizes = [ordered]@{ "qwen3.5:0.8b" = 1.4; "qwen3.5:2b" = 2.7; "qwen3.5:4b" = 3.4; "qwen3.5:9b" = 6.6 }  # download, GB
$BaseNeedGB = 2.5  # Python packages + speech models + voice
$LogFile = Join-Path $env:TEMP "pluto-setup.log"
# Pluto's speech packages exist for ordinary 64-bit (x64) Python only: not for 32-bit, nor for ARM (there x64 runs too)
$IsX64 = "import sys, sysconfig; print(sys.executable if sysconfig.get_platform() == 'win-amd64' else '')"
$VcName = "the Microsoft Visual C++ runtime"
$VcLink = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

# ---------------------------------------------------------------- helpers
function Write-Info([string]$Text, [string]$Color = "Gray") { Write-Host $Text -ForegroundColor $Color }
function Write-Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }

function Read-YesNo([string]$Question, [string]$Default = "Y") {
    if ($Yes -or $DryRun) { return ($Default -eq "Y") }
    $hint = if ($Default -eq "Y") { "Y/n" } else { "y/N" }
    $a = Read-Host "$Question ($hint)"
    if ([string]::IsNullOrWhiteSpace($a)) { $a = $Default }
    return $a.Trim().ToLower().StartsWith("y")
}

function Write-Utf8File([string]$Path, [string]$Text) {
    # UTF-8 without BOM: Python's json reader rejects the BOM that Windows PowerShell adds.
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding $false))
}

function Update-SessionPath {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Invoke-Tool([string]$Exe, [string[]]$ArgList, [string]$What) {
    # Native tools print progress on stderr; that must not count as a failure. The exit code decides.
    $ErrorActionPreference = "Continue"
    & $Exe @ArgList
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE). Details: $LogFile" }
}

function Get-PcSpec {
    $cs = Get-CimInstance Win32_ComputerSystem
    $ram = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    $vram = 0.0
    $gpu = "no dedicated graphics card found"
    try {  # nvidia-smi gives the real size (Win32_VideoController stops counting at 4 GB)
        $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
        if ($smi) {
            $ErrorActionPreference = "Continue"
            $line = & $smi.Source --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1
            $ErrorActionPreference = "Stop"
            if ($line -and $line.Contains(",")) {
                $parts = $line.Split(",")
                $gpu = $parts[0].Trim()
                $vram = [math]::Round([double]$parts[1].Trim() / 1024, 1)
            }
        }
    } catch { $ErrorActionPreference = "Stop" }
    if ($vram -eq 0) {  # other cards: the display driver records its memory size in the registry
        $class = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        foreach ($k in (Get-ChildItem $class -ErrorAction SilentlyContinue)) {
            try {
                $p = Get-ItemProperty $k.PSPath -ErrorAction Stop
                $bytes = $p."HardwareInformation.qwMemorySize"
                if ($bytes -is [long] -or $bytes -is [int] -or $bytes -is [uint64]) {
                    $gb = [math]::Round([double]$bytes / 1GB, 1)
                    if ($gb -gt $vram) { $vram = $gb; $gpu = $p.DriverDesc }
                }
            } catch {}
        }
    }
    $root = [IO.Path]::GetPathRoot($InstallDir)
    $free = [math]::Round((New-Object IO.DriveInfo $root).AvailableFreeSpace / 1GB, 1)
    [pscustomobject]@{ RamGB = $ram; VramGB = $vram; Gpu = $gpu; FreeGB = $free; Drive = $root }
}

function Test-HaveModel([string]$Model) {
    # Is this offline brain on the PC already? (Ollama's own list of what it has downloaded)
    $dirs = @($env:OLLAMA_MODELS, (Join-Path $env:USERPROFILE ".ollama\models")) | Where-Object { $_ }
    if ($old -and $old.ollama_models) { $dirs += [string]$old.ollama_models }
    $name, $tag = $Model.Split(":")
    foreach ($d in $dirs) { if (Test-Path (Join-Path $d "manifests\registry.ollama.ai\library\$name\$tag")) { return $true } }
    return $false
}

function Get-BaseNeed([bool]$GpuEars) {
    # The disk space everything but the offline brain still needs: what an earlier setup already downloaded isn't counted
    # again (an update is only a few MB)
    $need = 0.5
    if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\faster_whisper")) -or -not (Test-Path (Join-Path $Kokoro "kokoro-v1.0.onnx"))) { $need = $BaseNeedGB }
    $turbo = Get-ChildItem (Join-Path $env:USERPROFILE ".cache\huggingface\hub") -Filter "models--*faster-whisper-large-v3-turbo" -Directory -ErrorAction SilentlyContinue
    if ($GpuEars -and -not $turbo) { $need += 1.7 }  # the accurate speech model for the graphics card
    return $need
}

function Select-BestModel($Spec) {
    # Speed matters for a voice assistant: pick the biggest brain this PC runs at a comfortable speed.
    if ($Spec.VramGB -ge 7.5 -and $Spec.RamGB -ge 15) {
        $pick = "qwen3.5:9b"; $why = "graphics card with $($Spec.VramGB) GB"
    } elseif (($Spec.VramGB -ge 3.5 -and $Spec.RamGB -ge 7.5) -or $Spec.RamGB -ge 11.5) {
        $pick = "qwen3.5:4b"; $why = "$($Spec.RamGB) GB RAM" + $(if ($Spec.VramGB -ge 3.5) { " and a $($Spec.VramGB) GB graphics card" } else { "" })
    } elseif ($Spec.RamGB -ge 7.5) {
        $pick = "qwen3.5:2b"; $why = "$($Spec.RamGB) GB RAM"
    } else {
        $pick = "qwen3.5:0.8b"; $why = "$($Spec.RamGB) GB RAM (small and fast)"
    }
    $names = @($Sizes.Keys)
    $i = [array]::IndexOf($names, $pick)
    while ($i -gt 0 -and -not (Test-HaveModel $names[$i]) -and $Spec.FreeGB -lt ($Sizes[$names[$i]] + $BaseNeedGB + 1)) { $i-- }
    if ($names[$i] -ne $pick) { $why += ", made smaller to fit the $($Spec.FreeGB) GB free disk" }
    [pscustomobject]@{ Model = $names[$i]; Why = $why; SizeGB = $Sizes[$names[$i]] }
}

function Find-Python {
    # Python's answer is read as UTF-8, so a Windows user name with other letters (an accent, Hindi...) comes back whole
    $enc = [Console]::OutputEncoding
    try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}
    try { return Get-PythonPath } finally { try { [Console]::OutputEncoding = $enc } catch {} }
}

function Get-PythonPath {
    foreach ($v in "3.12", "3.13", "3.11") {
        try {
            $ErrorActionPreference = "Continue"
            $exe = & py "-$v" -X utf8 -c $IsX64 2>$null
            $ok = ($LASTEXITCODE -eq 0)
            $ErrorActionPreference = "Stop"
            if ($ok -and $exe) { return ([string]$exe).Trim() }
        } catch { $ErrorActionPreference = "Stop" }
    }
    foreach ($d in (Join-Path $env:LOCALAPPDATA "Programs\Python"), $env:ProgramFiles) {
        foreach ($v in "Python312", "Python313", "Python311") {
            $exe = Join-Path $d "$v\python.exe"
            if (Test-Path $exe) {
                try {
                    $ErrorActionPreference = "Continue"
                    $real = & $exe -X utf8 -c $IsX64 2>$null
                    $ErrorActionPreference = "Stop"
                    if ($real) { return $exe }
                } catch { $ErrorActionPreference = "Stop" }
            }
        }
    }
    return $null
}

function Test-VcRuntime {
    # Whisper (Pluto's ears) and the voice are built with Microsoft's Visual C++, and neither they nor Python bring its
    # runtime along. Most PCs have it from another program, a fresh one may not; versions before 14.40 are too old.
    foreach ($k in "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64", "HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64") {
        $r = Get-ItemProperty $k -ErrorAction SilentlyContinue
        if ($r -and $r.Installed -eq 1 -and ($r.Major -gt 14 -or ($r.Major -eq 14 -and $r.Minor -ge 40))) { return $true }
    }
    return $false
}

function Test-Speech {
    # Do the speech libraries load on this PC?
    $ErrorActionPreference = "Continue"
    & $vpy -c "import ctranslate2, onnxruntime" 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Find-Ffmpeg {
    $c = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $links = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\ffmpeg.exe"
    if (Test-Path $links) { return $links }
    $pkg = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Filter "Gyan.FFmpeg*" -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ChildItem $_.FullName -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue } | Select-Object -First 1
    if ($pkg) { return $pkg.FullName }
    return $null
}

function Find-Ollama {
    $exe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $exe) { return $exe }
    $c = Get-Command ollama -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    return $null
}

function Test-OllamaUp {
    try { Invoke-WebRequest "http://127.0.0.1:11434/api/version" -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

function Install-WithWinget([string]$Id, [string]$Label, [string[]]$Extra = @()) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget (App Installer) is missing, so $Label can't be installed automatically. Install App Installer from the Microsoft Store (or $Label yourself), then run setup again."
    }
    Write-Info "Installing $Label (winget)..."
    $ErrorActionPreference = "Continue"
    & winget install --id $Id -e --silent --accept-package-agreements --accept-source-agreements @Extra
    $ErrorActionPreference = "Stop"
    Update-SessionPath
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Icon, [string]$Description) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($Path)
    $s.TargetPath = $Target
    $s.Arguments = $Arguments
    $s.WorkingDirectory = $App
    $s.IconLocation = "$Icon,0"
    $s.Description = $Description
    $s.Save()
}

# ---------------------------------------------------------------- main
try { Start-Transcript -Path $LogFile -Force | Out-Null } catch {}
try {
    Write-Host ""
    Write-Host "  PLUTO  -  your voice assistant for Windows" -ForegroundColor Magenta
    if ($DryRun) { Write-Host "  (dry run: nothing will be installed or changed)" -ForegroundColor Yellow }

    if (-not [Environment]::Is64BitOperatingSystem) { throw "Pluto needs 64-bit Windows 10 or 11." }
    if (-not (Test-Path (Join-Path $AppSrc "assistant.py"))) {
        throw "Can't find Pluto's files next to this script. Extract the whole Pluto-Setup.zip first, then run 'Setup Pluto.cmd' from that folder."
    }

    # 1. This PC
    Write-Step "Checking this PC"
    $spec = Get-PcSpec
    $gpuEars = ($spec.Gpu -match "NVIDIA" -and $spec.VramGB -ge 3.5)
    $BaseNeedGB = Get-BaseNeed $gpuEars
    Write-Info ("RAM {0} GB | graphics: {1} ({2} GB) | free on {3} {4} GB" -f $spec.RamGB, $spec.Gpu, $spec.VramGB, $spec.Drive, $spec.FreeGB)
    $best = Select-BestModel $spec
    # An update: keep what you chose before (your name, and the offline brain you picked in Pluto Control)
    $old = $null
    $oldSettings = Join-Path $App "cache\pluto_settings.json"
    if (Test-Path $oldSettings) { try { $old = Get-Content $oldSettings -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $old = $null } }
    if ($old) {
        Write-Info "Updating your Pluto: your name, key, settings and history stay." "Green"
        if (-not $Name -and $old.user_name) { $Name = [string]$old.user_name }
        if (-not $Model -and $old.offline_model -and $Sizes.Contains([string]$old.offline_model)) {
            $best = [pscustomobject]@{ Model = [string]$old.offline_model; Why = "the one you use now"; SizeGB = $Sizes[[string]$old.offline_model] }
        }
    }
    if ($Model) { $best = [pscustomobject]@{ Model = $Model; Why = "chosen by you"; SizeGB = $Sizes[$Model] } }
    Write-Info ("Offline brain: {0} ({1} GB download) - {2}" -f $best.Model, $best.SizeGB, $best.Why) "Green"
    $need = $BaseNeedGB + $(if ($SkipModel -or (Test-HaveModel $best.Model)) { 0 } else { $best.SizeGB })
    if ($spec.FreeGB -lt $need) { throw "Not enough free disk: about $need GB is needed on $($spec.Drive), $($spec.FreeGB) GB is free." }

    $python = Find-Python
    $ffmpeg = Find-Ffmpeg
    $ollama = Find-Ollama
    $missing = @()
    if (-not $python) { $missing += "Python 3.12" }
    if (-not $ffmpeg) { $missing += "ffmpeg" }
    if (-not $ollama) { $missing += "Ollama" }
    $vcOk = Test-VcRuntime
    if (-not $vcOk) { $missing += $VcName }
    Write-Info ("Python: {0}" -f $(if ($python) { $python } else { "missing" }))
    Write-Info ("ffmpeg: {0}" -f $(if ($ffmpeg) { $ffmpeg } else { "missing" }))
    Write-Info ("Ollama: {0}" -f $(if ($ollama) { $ollama } else { "missing" }))
    Write-Info ("Visual C++ runtime: {0}" -f $(if ($vcOk) { "installed" } else { "missing or too old" }))
    Write-Info "Install folder: $InstallDir"

    if ($DryRun) {
        Write-Step "Setup would now"
        if ($missing) { Write-Info ("- install with winget: " + ($missing -join ", ")) }
        Write-Info "- copy Pluto to $App and create its Python environment in $Venv"
        Write-Info "- download the speech models (about 0.6 GB) and the Kokoro voice (about 0.35 GB) into $Kokoro"
        if ($gpuEars) { Write-Info "- download the accurate speech model for your NVIDIA card (large-v3-turbo, about 1.6 GB)" }
        if (-not $SkipModel) { Write-Info "- download the offline brain: ollama pull $($best.Model)" }
        if ($old) { Write-Info "- keep your name, key, settings and history, and ask whether Pluto starts with Windows" }
        else { Write-Info "- ask your name, an optional free Gemini key, and whether Pluto starts with Windows" }
        if (-not $NoShortcuts) { Write-Info "- add 'Pluto' and 'Pluto Control' to the Desktop and Start menu, plus 'Uninstall Pluto'" }
        if (-not $NoLaunch) { Write-Info "- start Pluto and open Pluto Control" }
        Write-Host ""
        Write-Info "Dry run finished. Nothing was changed." "Yellow"
        return
    }

    # Questions first, so the long downloads can run unattended.
    Write-Step "A few questions"
    Write-Info "Pluto is free for personal, school and other noncommercial use. By continuing you agree to its license"
    Write-Info "(LICENSE.txt, next to this setup): please don't copy it on, change it or sell it."
    if (-not $Name) {
        $Name = if ($Yes) { $env:USERNAME } else { Read-Host "What should Pluto call you? (Enter = $env:USERNAME)" }
        if ([string]::IsNullOrWhiteSpace($Name)) { $Name = $env:USERNAME }
    }
    $Name = $Name.Trim()
    if ($Name.Length -gt 40) { $Name = $Name.Substring(0, 40) }
    $geminiKey = ""
    $keyFile = Join-Path $App "gemini_key.txt"
    if (-not $Yes -and -not (Test-Path $keyFile)) {
        Write-Info "Optional: a free Google AI Studio key makes Pluto faster and smarter when online, and lets it do"
        Write-Info "tasks in websites and on your screen. Get one at https://aistudio.google.com/apikey"
        $sec = Read-Host "Paste your Gemini key (or just press Enter to skip)" -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try { $geminiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    }
    $startup = (-not $NoStartup) -and (Read-YesNo "Start Pluto automatically when Windows starts?" "Y")
    if ($missing) {
        Write-Info ("Setup will install: " + ($missing -join ", ") + " (free, from winget). Their licence terms are accepted for you.")
        if (-not (Read-YesNo "Continue?" "Y")) { throw "Stopped. Nothing was installed." }
    }

    # Pluto must not be running while its files are replaced.
    $running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($InstallDir.ToLower()) }
    if ($running) {
        if (Read-YesNo "Pluto is running. Close it so it can be updated?" "Y") {
            $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
            Start-Sleep -Seconds 1
        } else { throw "Close Pluto first (Pluto Control > Settings > Turn Pluto off), then run setup again." }
    }

    # 2. Tools
    $installed = @()
    if ($missing) { Write-Step "Installing tools" }
    if (-not $python) {
        Install-WithWinget "Python.Python.3.12" "Python 3.12" @("--scope", "user", "--architecture", "x64")
        $python = Find-Python
        if (-not $python) { throw "Python 3.12 did not install. Install it from python.org (tick 'Add to PATH'), then run setup again." }
        $installed += "Python 3.12"
    }
    if (-not $ffmpeg) {
        Install-WithWinget "Gyan.FFmpeg" "ffmpeg"
        $ffmpeg = Find-Ffmpeg
        if (-not $ffmpeg) { throw "ffmpeg did not install. Run 'winget install Gyan.FFmpeg' yourself, then run setup again." }
        $installed += "ffmpeg"
    }
    if (-not $ollama) {
        Install-WithWinget "Ollama.Ollama" "Ollama"
        $ollama = Find-Ollama
        if (-not $ollama) { throw "Ollama did not install. Get it from https://ollama.com/download, then run setup again." }
        $installed += "Ollama"
    }
    if (-not $vcOk) {  # (not listed for the uninstaller: other programs use it too)
        Write-Info "Windows may ask for permission to install $VcName." "Yellow"
        Install-WithWinget "Microsoft.VCRedist.2015+.x64" $VcName
    }

    # 3. Pluto's files and Python environment
    Write-Step "Installing Pluto into $InstallDir"
    New-Item -ItemType Directory -Force $App | Out-Null
    $ErrorActionPreference = "Continue"
    & robocopy $AppSrc $App /E /NFL /NDL /NJH /NJS /NP | Out-Null
    $rc = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($rc -ge 8) { throw "Copying Pluto's files failed (robocopy code $rc)." }
    Get-ChildItem $App -Recurse -File | Unblock-File
    $me = Join-Path $App "me.md"
    if (-not (Test-Path $me)) { Copy-Item (Join-Path $App "me.template.md") $me }
    $vpy = Join-Path $Venv "Scripts\python.exe"
    $vpyw = Join-Path $Venv "Scripts\pythonw.exe"
    $venvOk = $false
    if (Test-Path $vpy) {  # (one left half made, or made with a Python that's gone, is made again)
        try { $ErrorActionPreference = "Continue"; & $vpy -m pip --version 2>$null | Out-Null; $venvOk = ($LASTEXITCODE -eq 0) } catch { $venvOk = $false }
        $ErrorActionPreference = "Stop"
    }
    if (-not $venvOk) {
        Write-Info "Creating Pluto's Python environment..."
        Invoke-Tool $python @("-m", "venv", "--clear", $Venv) "Creating the Python environment"
    }
    Write-Info "Installing Python packages (a few minutes)..."
    Invoke-Tool $vpy @("-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip") "Updating pip"
    Invoke-Tool $vpy @("-m", "pip", "install", "--disable-pip-version-check", "-r", (Join-Path $App "requirements.txt")) "Installing Python packages"
    if (-not (Test-Speech)) {
        Write-Info "Pluto's speech libraries don't load yet: installing the newest $VcName." "Yellow"
        Install-WithWinget "Microsoft.VCRedist.2015+.x64" $VcName
        if (-not (Test-Speech)) {
            throw "Pluto's speech libraries don't load on this PC. Install $VcName from $VcLink, restart the PC, then run setup again."
        }
    }

    # 4. Voice, ears and brain
    Write-Step "Downloading Pluto's voice and speech models"
    New-Item -ItemType Directory -Force $Kokoro | Out-Null
    foreach ($f in "kokoro-v1.0.onnx", "voices-v1.0.bin") {
        $dest = Join-Path $Kokoro $f
        if ((Test-Path $dest) -and (Get-Item $dest).Length -gt 1MB) { Write-Info "$f already here"; continue }
        Invoke-Tool "curl.exe" @("-L", "--fail", "--retry", "3", "-o", "$dest.part", "$KokoroUrl/$f") "Downloading $f"
        Move-Item "$dest.part" $dest -Force
    }
    Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
    Invoke-Tool $vpy @("-c", "from faster_whisper import WhisperModel as W; [W(m, device='cpu', compute_type='int8') for m in ('base.en', 'small.en')]; print('speech models ready')") "Downloading the speech models"
    if ($gpuEars) {
        # An NVIDIA card: the big, accurate speech model runs on it in about half a second (about 1.6 GB download)
        Invoke-Tool $vpy @("-c", "from faster_whisper.utils import download_model as d; d('large-v3-turbo'); print('accurate speech model ready')") "Downloading the accurate speech model for your graphics card"
    }

    $pulledModel = $null  # only a model Pluto itself downloaded is offered for removal by the uninstaller
    if (-not $SkipModel) {
        Write-Step "Downloading the offline brain: $($best.Model)"
        if (-not (Test-OllamaUp)) {
            Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden
            for ($i = 0; $i -lt 30 -and -not (Test-OllamaUp); $i++) { Start-Sleep -Seconds 1 }
        }
        $had = $false
        $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        try { $had = ((& $ollama list 2>$null) | Out-String) -match [regex]::Escape($best.Model) } catch { $had = $false }
        $ErrorActionPreference = $eap
        Invoke-Tool $ollama @("pull", $best.Model) "Downloading $($best.Model)"
        if (-not $had) { $pulledModel = $best.Model }
    }

    # 5. Settings
    Write-Step "Saving your settings"
    $cache = Join-Path $App "cache"
    New-Item -ItemType Directory -Force $cache | Out-Null
    $settingsFile = Join-Path $cache "pluto_settings.json"
    $settings = [ordered]@{ mode = "auto" }
    if (Test-Path $settingsFile) {
        try { (Get-Content $settingsFile -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $settings[$_.Name] = $_.Value } } catch {}
    }
    $settings["user_name"] = $Name
    $settings["offline_model"] = $best.Model
    Write-Utf8File $settingsFile ($settings | ConvertTo-Json -Compress)
    if ($geminiKey) { Write-Utf8File $keyFile $geminiKey; Write-Info "Gemini key saved (only on this PC)." }
    Push-Location $App
    try { Invoke-Tool $vpy @("-c", "import bridge; bridge.token()") "Preparing the Chrome extension" } finally { Pop-Location }

    # 6. Shortcuts
    $shortcuts = @()
    $icon = Join-Path $App "pluto.ico"
    if (-not $NoShortcuts) {
        Write-Step "Adding shortcuts"
        $desk = [Environment]::GetFolderPath("Desktop")
        $menu = Join-Path ([Environment]::GetFolderPath("Programs")) "Pluto"
        New-Item -ItemType Directory -Force $menu | Out-Null
        $run = "`"$App\assistant.py`" --supervise"
        $panel = "`"$App\control.py`" --open"
        foreach ($dir in $desk, $menu) {
            New-Shortcut (Join-Path $dir "Pluto.lnk") $vpyw $run $icon "Start Pluto (say 'Hey Pluto')"
            New-Shortcut (Join-Path $dir "Pluto Control.lnk") $vpyw $panel $icon "Chat with Pluto and control it"
            $shortcuts += (Join-Path $dir "Pluto.lnk"), (Join-Path $dir "Pluto Control.lnk")
        }
        $un = Join-Path $menu "Uninstall Pluto.lnk"
        New-Shortcut $un "powershell.exe" "-NoProfile -ExecutionPolicy Bypass -File `"$App\uninstall.ps1`"" $icon "Remove Pluto from this PC"
        $shortcuts += $un
        Write-Info "Desktop: Pluto, Pluto Control.  Start menu: Pluto folder."
    }
    $startLink = Join-Path ([Environment]::GetFolderPath("Startup")) "Pluto.lnk"
    if ($startup) {
        New-Shortcut $startLink $vpyw "`"$App\assistant.py`" --supervise --delay 20" $icon "Start Pluto with Windows"
        $shortcuts += $startLink
        Write-Info "Pluto will start with Windows."
    } elseif (Test-Path $startLink) {
        # Only this install's own link: another Pluto folder on this PC keeps starting with Windows
        $l = (New-Object -ComObject WScript.Shell).CreateShortcut($startLink)
        if (("$($l.TargetPath) $($l.Arguments)").ToLower().Contains($InstallDir.ToLower())) { Remove-Item $startLink -Force }
    }

    $version = if (Test-Path (Join-Path $App "VERSION")) { (Get-Content (Join-Path $App "VERSION") -Raw).Trim() } else { "dev" }
    $info = [ordered]@{ version = $version; installed = (Get-Date -Format s); model = $pulledModel; installed_tools = $installed; shortcuts = $shortcuts }
    Write-Utf8File (Join-Path $InstallDir "install.json") ($info | ConvertTo-Json -Compress)

    # 7. Done
    Write-Step "Pluto is installed"
    Write-Info "Say 'Hey Pluto', or press Ctrl+Alt+R, then talk. Say 'bye' to dismiss it." "Green"
    Write-Info "Pluto Control (Desktop) is the chat panel: type tasks, switch online/offline, settings."
    Write-Host ""
    Write-Info "Optional - let Pluto use your own Chrome (your logins) for web tasks:"
    Write-Info "  1. Open chrome://extensions and switch on 'Developer mode' (top right)."
    Write-Info "  2. Click 'Load unpacked' and choose: $App\pluto-bridge-extension"
    if (-not $NoLaunch) {
        Start-Process $vpyw -ArgumentList "`"$App\control.py`" --open" -WorkingDirectory $App
        Write-Info "Starting Pluto now (the first start takes up to a minute)..."
    }
} catch {
    Write-Host ""
    Write-Host "Setup stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Log: $LogFile" -ForegroundColor DarkGray
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}
try { Stop-Transcript | Out-Null } catch {}
