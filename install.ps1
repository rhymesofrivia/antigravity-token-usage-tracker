[CmdletBinding()]
param(
    [string]$RepoSlug = $(if ($env:AGY_TOKENS_REPO) { $env:AGY_TOKENS_REPO } else { "rhymesofrivia/antigravity-token-usage-tracker" }),
    [string]$Branch = $(if ($env:AGY_TOKENS_BRANCH) { $env:AGY_TOKENS_BRANCH } else { "main" })
)

$ErrorActionPreference = "Stop"

function Write-Info([string]$Message) {
    Write-Host "[token-usage-tracker] $Message"
}

function Find-Python {
    foreach ($candidate in @(
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "py"; Args = @("-3") }
    )) {
        if (Get-Command $candidate.Cmd -ErrorAction SilentlyContinue) {
            try {
                & $candidate.Cmd @($candidate.Args + @("-c", "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)")) 2>$null
                if ($LASTEXITCODE -eq 0) {
                    return $candidate
                }
            } catch {
                continue
            }
        }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    throw "Python 3.8+ is required. Install Python 3 from https://www.python.org/downloads/ and re-run."
}
$pyVer = (& $py.Cmd @($py.Args + @("--version")) 2>&1) -join " "
Write-Info "Using Python: $pyVer"

$PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\token-usage-tracker"
$TempDir = $null

try {
    $LocalRoot = $PSScriptRoot
    if ($LocalRoot -and (Test-Path (Join-Path $LocalRoot "plugin.json")) -and (Test-Path (Join-Path $LocalRoot "scripts\usage_report.py"))) {
        $SrcDir = $LocalRoot
        Write-Info "Installing from local directory: $SrcDir"
    } else {
        $TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("agy-tokens-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
        $ZipPath = Join-Path $TempDir "repo.zip"
        $ArchiveUrl = "https://github.com/$RepoSlug/archive/refs/heads/$Branch.zip"
        Write-Info "Downloading $ArchiveUrl..."
        Invoke-WebRequest -Uri $ArchiveUrl -OutFile $ZipPath -UseBasicParsing
        Expand-Archive -Path $ZipPath -DestinationPath $TempDir -Force
        $Extracted = Get-ChildItem -Path $TempDir -Directory | Select-Object -First 1
        if (-not $Extracted -or -not (Test-Path (Join-Path $Extracted.FullName "plugin.json"))) {
            throw "Downloaded archive did not contain plugin.json."
        }
        $SrcDir = $Extracted.FullName
    }

    foreach ($sub in @("", "assets", "skills\token-usage", "scripts")) {
        $target = if ($sub) { Join-Path $PluginDir $sub } else { $PluginDir }
        New-Item -ItemType Directory -Path $target -Force | Out-Null
    }

    Copy-Item (Join-Path $SrcDir "plugin.json") (Join-Path $PluginDir "plugin.json") -Force
    Copy-Item (Join-Path $SrcDir "README.md") (Join-Path $PluginDir "README.md") -Force
    $LicensePath = Join-Path $SrcDir "LICENSE"
    if (Test-Path $LicensePath) {
        Copy-Item $LicensePath (Join-Path $PluginDir "LICENSE") -Force
    }
    Copy-Item (Join-Path $SrcDir "assets\logo.svg") (Join-Path $PluginDir "assets\logo.svg") -Force
    $PreviewPath = Join-Path $SrcDir "assets\preview.svg"
    if (Test-Path $PreviewPath) {
        Copy-Item $PreviewPath (Join-Path $PluginDir "assets\preview.svg") -Force
    }
    Copy-Item (Join-Path $SrcDir "skills\token-usage\SKILL.md") (Join-Path $PluginDir "skills\token-usage\SKILL.md") -Force
    Copy-Item (Join-Path $SrcDir "scripts\usage_report.py") (Join-Path $PluginDir "scripts\usage_report.py") -Force

    $AgyBinDir = Join-Path $env:LOCALAPPDATA "agy\bin"
    $BinDir = if (Test-Path $AgyBinDir) { $AgyBinDir } else { Join-Path $env:USERPROFILE ".local\bin" }
    New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
    Copy-Item (Join-Path $SrcDir "bin\agy-tokens.cmd") (Join-Path $BinDir "agy-tokens.cmd") -Force

    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $PathParts = if ($UserPath) { $UserPath -split ";" | Where-Object { $_ } } else { @() }
    if ($PathParts -notcontains $BinDir) {
        $NewPath = (@($PathParts) + @($BinDir)) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        $env:Path = "$env:Path;$BinDir"
        Write-Info "Added $BinDir to your User PATH (restart your terminal if needed)."
    }

    Write-Info "Plugin installed to: $PluginDir"
    Write-Info "CLI wrapper installed to: $(Join-Path $BinDir 'agy-tokens.cmd')"
    Write-Info "Ready! Run: agy-tokens"
}
finally {
    if ($TempDir -and (Test-Path $TempDir)) {
        Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
