<#
.SYNOPSIS
  Removes Pluto from this PC: stops it, deletes its shortcuts and its folder (settings, voice and speech models).
  Python, ffmpeg and Ollama are left installed because other apps may use them.
#>
param([switch]$Yes)

$ErrorActionPreference = "Stop"
$App = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Split-Path -Parent $App
Set-Location $env:TEMP

if (-not (Test-Path (Join-Path $App "assistant.py"))) { Write-Host "This does not look like a Pluto install folder: $App" -ForegroundColor Red; exit 1 }
Write-Host ""
Write-Host "This removes Pluto and everything in $InstallDir" -ForegroundColor Yellow
Write-Host "(your Pluto settings, Gemini key file, voice and speech models). It cannot be undone."
if (-not $Yes) {
    $a = Read-Host "Remove Pluto? (y/N)"
    if (-not ($a -and $a.Trim().ToLower().StartsWith("y"))) { Write-Host "Nothing was removed."; exit 0 }
}

# 1. Stop Pluto
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($InstallDir.ToLower()) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1

# 2. Shortcuts that point into this install (Desktop, Start menu, Startup)
$shell = New-Object -ComObject WScript.Shell
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "Pluto"
foreach ($dir in [Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Startup"), $menu) {
    Get-ChildItem $dir -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
        $l = $shell.CreateShortcut($_.FullName)
        if (("$($l.TargetPath) $($l.Arguments)").ToLower().Contains($InstallDir.ToLower())) { Remove-Item $_.FullName -Force }
    }
}
if ((Test-Path $menu) -and -not (Get-ChildItem $menu)) { Remove-Item $menu -Force }

# 3. The offline brain (optional: it lives in Ollama, which other apps may share)
$infoFile = Join-Path $InstallDir "install.json"
$model = $null
if (Test-Path $infoFile) { try { $model = (Get-Content $infoFile -Raw | ConvertFrom-Json).model } catch {} }
$ollama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if ($model -and (Test-Path $ollama)) {
    $b = if ($Yes) { "n" } else { Read-Host "Also delete Pluto's offline brain ($model) from Ollama? (y/N)" }
    if ($b -and $b.Trim().ToLower().StartsWith("y")) {
        $ErrorActionPreference = "Continue"
        & $ollama rm $model
        $ErrorActionPreference = "Stop"
    }
}

# 4. The folder
Remove-Item $InstallDir -Recurse -Force
Write-Host ""
Write-Host "Pluto was removed." -ForegroundColor Green
Write-Host "Python, ffmpeg and Ollama were left installed. Remove them in Settings > Apps if nothing else needs them."
Write-Host "If you added the Pluto Bridge extension, remove it in chrome://extensions."
if (-not $Yes) { Read-Host "Press Enter to close" | Out-Null }
