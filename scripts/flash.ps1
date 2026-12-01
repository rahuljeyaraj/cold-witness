# Flash the merged image with pyOCD (target nrf54l).
#   .\scripts\flash.ps1               # flash the crystal build
#   .\scripts\flash.ps1 -Clock rc     # flash the RC build
#   .\scripts\flash.ps1 -App clocklog -Clock rc   # the clock-log build
#   .\scripts\flash.ps1 -Unlock       # allow a mass erase if the chip is locked
#
# Auto-unlock is OFF by default. An unlock is a full erase, and a full erase
# wipes the KMU and the identity seed, so any device signing key goes with
# it. Use -Unlock only on purpose (first connect, before any key exists).
param(
    [string]$Hex = "",
    [ValidateSet("logger", "clocklog")][string]$App = "logger",
    [ValidateSet("xtal", "rc")][string]$Clock = "xtal",
    [string]$Target = "nrf54l",
    [string]$Probe = "",
    [switch]$Unlock
)
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
# Sysbuild writes merged.hex only when there is more than one image
# (bootloader, second core). With one image, flash the app's zephyr.hex.
if (-not $Hex) {
    $dir, $img = if ($App -eq "logger") { "build-$Clock", "firmware" } else { "build-$App-$Clock", $App }
    $build = Join-Path $repo "firmware\$dir"
    $Hex = Join-Path $build "merged.hex"
    if (-not (Test-Path $Hex)) { $Hex = Join-Path $build "$img\zephyr\zephyr.hex" }
}
if (-not (Test-Path $Hex)) { throw "No image at $Hex. Run scripts\build.ps1 first." }

$pyocd = (Get-Command pyocd -ErrorAction SilentlyContinue).Source
if (-not $pyocd) { $pyocd = Join-Path $env:USERPROFILE ".venvs\pyocd\Scripts\pyocd.exe" }
if (-not (Test-Path $pyocd)) { throw "pyocd not found. pip install pyocd (0.37 or newer)." }

$unlockOpt = if ($Unlock) { "auto_unlock=true" } else { "auto_unlock=false" }
$pyArgs = @("flash", "-t", $Target, "-O", $unlockOpt, $Hex)
if ($Probe) { $pyArgs += @("-u", $Probe) }

# pyOCD logs to stderr; in Windows PowerShell 5.1 "Stop" would make that fatal.
$ErrorActionPreference = "Continue"
& $pyocd @pyArgs
exit $LASTEXITCODE
