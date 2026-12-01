# Flash the merged image with pyOCD (target nrf54l).
#   .\scripts\flash.ps1               # flash firmware/build/merged.hex
#   .\scripts\flash.ps1 -Unlock       # allow a mass erase if the chip is locked
#
# Auto-unlock is OFF by default. An unlock is a full erase, and a full erase
# wipes the KMU and the identity seed, so any device signing key goes with
# it. Use -Unlock only on purpose (first connect, before any key exists).
param(
    [string]$Hex = "",
    [string]$Target = "nrf54l",
    [string]$Probe = "",
    [switch]$Unlock
)
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
if (-not $Hex) { $Hex = Join-Path $repo "firmware\build\merged.hex" }
if (-not (Test-Path $Hex)) { throw "No image at $Hex. Run scripts\build.ps1 first." }

$pyocd = (Get-Command pyocd -ErrorAction SilentlyContinue).Source
if (-not $pyocd) { $pyocd = Join-Path $env:USERPROFILE ".venvs\pyocd\Scripts\pyocd.exe" }
if (-not (Test-Path $pyocd)) { throw "pyocd not found. pip install pyocd (0.37 or newer)." }

$unlockOpt = if ($Unlock) { "auto_unlock=true" } else { "auto_unlock=false" }
$pyArgs = @("flash", "-t", $Target, "-O", $unlockOpt, $Hex)
if ($Probe) { $pyArgs += @("-u", $Probe) }

& $pyocd @pyArgs
exit $LASTEXITCODE
