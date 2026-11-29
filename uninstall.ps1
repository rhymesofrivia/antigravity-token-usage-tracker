[CmdletBinding()]
param(
    [switch]$PurgeCache
)

$ErrorActionPreference = "Stop"

$PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\token-usage-tracker"
$CacheDir = Join-Path $env:USERPROFILE ".gemini\config\plugin_data\token-usage-tracker"
$CandidateBins = @(
    (Join-Path $env:LOCALAPPDATA "agy\bin\agy-tokens.cmd"),
    (Join-Path $env:USERPROFILE ".local\bin\agy-tokens.cmd")
)

if (Test-Path $PluginDir) {
    Remove-Item -Path $PluginDir -Recurse -Force
    Write-Host "[token-usage-tracker] Removed plugin: $PluginDir"
}

foreach ($bin in $CandidateBins) {
    if (Test-Path $bin) {
        Remove-Item -Path $bin -Force
        Write-Host "[token-usage-tracker] Removed CLI wrapper: $bin"
    }
}

if ($PurgeCache -and (Test-Path $CacheDir)) {
    Remove-Item -Path $CacheDir -Recurse -Force
    Write-Host "[token-usage-tracker] Removed cache: $CacheDir"
}

Write-Host "[token-usage-tracker] Uninstall complete."
