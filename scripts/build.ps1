# Build the firmware inside the nRF Connect SDK toolchain.
#   .\scripts\build.ps1                       # incremental build, crystal clock
#   .\scripts\build.ps1 -Clock rc             # internal RC clock (RC clock runs)
#   .\scripts\build.ps1 -Pristine             # clean build
#   .\scripts\build.ps1 -Board nrf54lm20dk/nrf54lm20a/cpuapp
#   .\scripts\build.ps1 -App clocklog -Clock rc   # clock-log build
# -Clock picks firmware\clock-xtal.conf or firmware\clock-rc.conf. Each
# app and clock has its own build folder (firmware\build-xtal,
# firmware\build-rc, firmware\build-clocklog-xtal, ...).
param(
    [string]$Board = "ophelia4ev/nrf54l15/cpuapp",
    [ValidateSet("logger", "clocklog")][string]$App = "logger",
    [ValidateSet("xtal", "rc")][string]$Clock = "xtal",
    [string]$NcsVersion = "v3.4.2",
    [string]$NcsDir = "C:\ncs\$NcsVersion",
    [switch]$Pristine,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Extra
)
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
$fw = Join-Path $repo "firmware"
# (PowerShell names ignore case: $appDir, not $app, or it clashes with -App.)
if ($App -eq "logger") {
    $appDir = $fw
    $build = Join-Path $fw "build-$Clock"
} else {
    $appDir = Join-Path $fw $App
    $build = Join-Path $fw "build-$App-$Clock"
}
# Absolute, with forward slashes for CMake: the clock fragments sit in
# firmware\, beside every app.
$clockConf = (Join-Path $fw "clock-$Clock.conf") -replace '\\', '/'

$nrfutil = (Get-Command nrfutil -ErrorAction SilentlyContinue).Source
if (-not $nrfutil) { $nrfutil = Join-Path $env:USERPROFILE "bin\nrfutil.exe" }
if (-not (Test-Path $nrfutil)) { throw "nrfutil not found. See README." }
if (-not (Test-Path $NcsDir)) { throw "NCS not found at $NcsDir. Run: nrfutil sdk-manager install $NcsVersion" }

$p = if ($Pristine) { "always" } else { "auto" }
$westArgs = @("west", "build", "-p", $p, "-b", $Board, "-d", $build, $appDir, "--",
    "-DEXTRA_CONF_FILE=$clockConf") + $Extra

# --chdir into the NCS workspace so west finds its manifest.
# West logs to stderr; in Windows PowerShell 5.1 "Stop" would make that fatal.
$ErrorActionPreference = "Continue"
& $nrfutil sdk-manager toolchain launch --ncs-version $NcsVersion --chdir $NcsDir -- @westArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$merged = Join-Path $build "merged.hex"
$img = if (Test-Path $merged) { $merged } else { Join-Path $build "$(Split-Path -Leaf $appDir)\zephyr\zephyr.hex" }
Write-Host "Image: $img"
