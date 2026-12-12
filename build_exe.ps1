<#
.SYNOPSIS
  Builds dist\PlutoSetup.exe: one file people download and double-click. It unpacks Pluto and starts setup by itself.

.DESCRIPTION
  1. build_package.ps1 makes dist\Pluto-Setup.zip (privacy-checked).
  2. Windows' own IExpress wraps that zip and a tiny starter (install.cmd) into a single .exe.
  3. Double-clicking the .exe unpacks to a temp folder, extracts the zip and runs "Setup Pluto.cmd".
  The .exe is not code-signed, so Windows SmartScreen may say "Windows protected your PC": More info > Run anyway.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $env:TEMP "pluto-iexpress"   # IExpress breaks on paths with spaces: build in a short temp path
$Built = Join-Path $Stage "PlutoSetup.exe"
$Exe = Join-Path $Dist "PlutoSetup.exe"

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "build_package.ps1")
if ($LASTEXITCODE -ne 0) { throw "build_package.ps1 failed" }

if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory $Stage | Out-Null
Copy-Item (Join-Path $Dist "Pluto-Setup.zip") $Stage

# The starter that IExpress runs after unpacking (ASCII, CRLF: cmd.exe needs both)
$cmd = @(
    "@echo off",
    "title Pluto Setup",
    "echo.",
    "echo   Unpacking Pluto...",
    "set ""DEST=%TEMP%\Pluto-Setup-%RANDOM%%RANDOM%""",
    "set ""ZIP=%~dp0Pluto-Setup.zip""",  # (in variables, not in quotes: a user name can have an apostrophe in it)
    "powershell -NoProfile -ExecutionPolicy Bypass -Command ""Expand-Archive -LiteralPath `$env:ZIP -DestinationPath `$env:DEST -Force""",
    "if errorlevel 1 (",
    "  echo   Pluto could not be unpacked. Please download it again.",
    "  pause",
    "  exit /b 1",
    ")",
    "call ""%DEST%\Pluto-Setup\Setup Pluto.cmd""",
    "rmdir /s /q ""%DEST%"" 2>nul"
) -join "`r`n"
[IO.File]::WriteAllText((Join-Path $Stage "install.cmd"), $cmd + "`r`n", [Text.Encoding]::ASCII)

$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$Built
FriendlyName=Pluto Setup
AppLaunched=cmd /c install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="install.cmd"
FILE1="Pluto-Setup.zip"
[SourceFiles]
SourceFiles0=$Stage\
[SourceFiles0]
%FILE0%=
%FILE1%=
"@
$sedPath = Join-Path $Stage "pluto.sed"
[IO.File]::WriteAllText($sedPath, $sed, [Text.Encoding]::ASCII)
if (Test-Path $Exe) { Remove-Item $Exe -Force }
$p = Start-Process -FilePath "$env:SystemRoot\System32\iexpress.exe" -ArgumentList "/N", "/Q", $sedPath -Wait -PassThru -WindowStyle Hidden
if (-not (Test-Path $Built)) { throw "IExpress did not make PlutoSetup.exe (exit $($p.ExitCode))" }
Copy-Item $Built $Exe -Force
Remove-Item $Stage -Recurse -Force
$kb = [math]::Round((Get-Item $Exe).Length / 1KB)
Write-Host "Built $Exe ($kb KB). Double-click it to install Pluto." -ForegroundColor Green
