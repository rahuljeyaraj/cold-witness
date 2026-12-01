# Build the firmware inside the nRF Connect SDK toolchain.
#   .\scripts\build.ps1                       # incremental build
#   .\scripts\build.ps1 -Pristine             # clean build
#   .\scripts\build.ps1 -Board nrf54lm20dk/nrf54lm20a/cpuapp
param(
    [string]$Board = "ophelia4ev/nrf54l15/cpuapp",
    [string]$NcsVersion = "v3.4.2",
    [string]$NcsDir = "C:\ncs\$NcsVersion",
    [switch]$Pristine,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Extra
)
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
$app = Join-Path $repo "firmware"
$build = Join-Path $app "build"

$nrfutil = (Get-Command nrfutil -ErrorAction SilentlyContinue).Source
if (-not $nrfutil) { $nrfutil = Join-Path $env:USERPROFILE "bin\nrfutil.exe" }
if (-not (Test-Path $nrfutil)) { throw "nrfutil not found. See README." }
if (-not (Test-Path $NcsDir)) { throw "NCS not found at $NcsDir. Run: nrfutil sdk-manager install $NcsVersion" }

$p = if ($Pristine) { "always" } else { "auto" }
$westArgs = @("west", "build", "-p", $p, "-b", $Board, "-d", $build, $app) + $Extra

# --chdir into the NCS workspace so west finds its manifest.
# West logs to stderr; in Windows PowerShell 5.1 "Stop" would make that fatal.
$ErrorActionPreference = "Continue"
& $nrfutil sdk-manager toolchain launch --ncs-version $NcsVersion --chdir $NcsDir -- @westArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$merged = Join-Path $build "merged.hex"
$img = if (Test-Path $merged) { $merged } else { Join-Path $build "firmware\zephyr\zephyr.hex" }
Write-Host "Image: $img"
