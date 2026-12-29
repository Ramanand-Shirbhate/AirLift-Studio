# Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
# SPDX-License-Identifier: AGPL-3.0-or-later
[CmdletBinding()]
param(
    [switch]$FromSource,
    [switch]$Uninstall,
    [switch]$PurgeData,
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"

# --- Repository & Path Configuration ---
$RepoOwner  = "Ramanand-Shirbhate"
$RepoName   = "AirLift-Studio"
$RepoBranch = "main"
$RepoSlug   = "$RepoOwner/$RepoName"

$DataDir      = Join-Path $env:LOCALAPPDATA "AirLiftStudio"
$AppDir       = Join-Path $DataDir "app"
$SrcDir       = Join-Path $DataDir "src"
$ExePath      = Join-Path $AppDir "AirLift_Studio.exe"
$DesktopDir   = [Environment]::GetFolderPath("Desktop")
$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$DesktopLnk   = Join-Path $DesktopDir "AirLift Studio.lnk"
$StartMenuLnk = Join-Path $StartMenuDir "AirLift Studio.lnk"

$LegacyLnks = @(
    (Join-Path $DesktopDir "WiFeY Studio.lnk"),
    (Join-Path $StartMenuDir "WiFeY Studio.lnk")
)

function Write-Step($Num, $Total, $Msg) {
    Write-Host ""
    Write-Host "[$Num/$Total] " -ForegroundColor Cyan -NoNewline
    Write-Host $Msg -ForegroundColor White
}

function Write-Ok($Msg) {
    Write-Host "  [OK] $Msg" -ForegroundColor Green
}

function Write-Info($Msg) {
    Write-Host "  [i]  $Msg" -ForegroundColor DarkCyan
}

function Write-Warn($Msg) {
    Write-Host "  [!]  $Msg" -ForegroundColor Yellow
}

function Write-Fail($Msg) {
    Write-Host "  [X]  $Msg" -ForegroundColor Red
}

function Stop-AirLiftProcesses {
    $names = @("AirLift_Studio", "WiFeY_Studio")
    foreach ($n in $names) {
        $procs = Get-Process -Name $n -ErrorAction SilentlyContinue
        if ($procs) {
            Write-Info "Closing running $n.exe process(es)..."
            $procs | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 900
        }
    }
}

function Remove-Shortcuts {
    foreach ($lnk in @($DesktopLnk, $StartMenuLnk) + $LegacyLnks) {
        if ($lnk -and (Test-Path -LiteralPath $lnk)) {
            Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue
            Write-Info "Removed shortcut: $lnk"
        }
    }
}

function New-AppShortcut($LnkPath, $TargetExe, $Description) {
    $parent = Split-Path -Parent $LnkPath
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $shell = New-Object -ComObject WScript.Shell
    $sc = $shell.CreateShortcut($LnkPath)
    $sc.TargetPath = $TargetExe
    $sc.WorkingDirectory = Split-Path -Parent $TargetExe
    $sc.IconLocation = "$TargetExe,0"
    $sc.Description = $Description
    $sc.Save()
}

function Test-PeExecutable($FilePath) {
    if (-not (Test-Path -LiteralPath $FilePath)) {
        return $false
    }
    $item = Get-Item -LiteralPath $FilePath
    if ($item.Length -lt 1048576) {
        return $false
    }
    $fs = [System.IO.File]::OpenRead($FilePath)
    try {
        $b0 = $fs.ReadByte()
        $b1 = $fs.ReadByte()
        return ($b0 -eq 0x4D -and $b1 -eq 0x5A)
    } finally {
        $fs.Close()
    }
}

function Get-ExpectedSha256($SumsText, $AssetName) {
    $targetLow = $AssetName.ToLowerInvariant()
    foreach ($rawLine in ($SumsText -split "`r?`n")) {
        $line = $rawLine.Trim()
        if (-not $line) { continue }
        $parts = $line -split "\s+", 2
        if ($parts.Count -lt 2) { continue }
        $hash = $parts[0].Trim().ToLowerInvariant()
        $fname = $parts[1].Trim().TrimStart("*").Trim()
        $base = [System.IO.Path]::GetFileName($fname).ToLowerInvariant()
        if ($hash -match "^[0-9a-f]{64}$" -and $base -eq $targetLow) {
            return $hash
        }
    }
    return ""
}

function Find-Python310Plus {
    $candidates = @(
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "python3"; Args = @() }
    )
    foreach ($c in $candidates) {
        $cmdInfo = Get-Command $c.Cmd -ErrorAction SilentlyContinue
        if (-not $cmdInfo) { continue }
        try {
            $verArgs = @($c.Args) + @("-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
            $verOut = & $cmdInfo.Source @verArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $verOut) {
                $v = [version]($verOut.Trim())
                if ($v -ge [version]"3.10") {
                    return @{ Exe = $cmdInfo.Source; Prefix = $c.Args; Version = $verOut.Trim() }
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

function Ensure-PythonAvailable {
    $py = Find-Python310Plus
    if ($py) {
        return $py
    }
    Write-Warn "Python 3.10+ was not found on this PC."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "Installing Python 3.12 automatically via winget..."
        & $winget.Source install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
        # Refresh PATH for current session
        $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        $env:Path = "$userPath;$machinePath"
        $py = Find-Python310Plus
        if ($py) {
            Write-Ok "Python $($py.Version) installed."
            return $py
        }
    }
    Write-Fail "Please install Python 3.10+ from https://www.python.org/downloads/windows/ (check 'Add python.exe to PATH') and re-run this installer."
    throw "Python 3.10+ is required to build AirLift Studio from source."
}

function Install-FromPrebuiltRelease {
    $apiUrl = "https://api.github.com/repos/$RepoSlug/releases/latest"
    Write-Info "Checking latest release at $RepoSlug..."
    try {
        $rel = Invoke-RestMethod -Uri $apiUrl -Headers @{ "User-Agent" = "AirLift-Installer"; "Accept" = "application/vnd.github+json" } -TimeoutSec 10
    } catch {
        $statusCode = 0
        try {
            if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
                $statusCode = [int]$_.Exception.Response.StatusCode
            }
        } catch {}
        if ($statusCode -eq 404) {
            Write-Warn "No prebuilt release found yet — building automatically from source..."
            return $false
        }
        Write-Warn "Could not fetch release metadata ($($_.Exception.Message)) — falling back to source build..."
        return $false
    }

    if (-not $rel -or -not $rel.assets) {
        Write-Warn "Latest release has no downloadable assets — building automatically from source..."
        return $false
    }

    $asset = $rel.assets | Where-Object { $_.name -ieq "AirLift_Studio-windows-x64.exe" } | Select-Object -First 1
    if (-not $asset) {
        $asset = $rel.assets | Where-Object { $_.name -imatch "\.exe$" } | Select-Object -First 1
    }
    if (-not $asset) {
        Write-Warn "No Windows .exe asset found in latest release — building automatically from source..."
        return $false
    }

    $sumsAsset = $rel.assets | Where-Object { $_.name -ieq "SHA256SUMS.txt" } | Select-Object -First 1
    New-Item -ItemType Directory -Path $AppDir -Force | Out-Null
    $tmpExe = "$ExePath.new"
    if (Test-Path -LiteralPath $tmpExe) {
        Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue
    }

    Write-Info "Downloading $($asset.name) ($($rel.tag_name))..."
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $tmpExe -Headers @{ "User-Agent" = "AirLift-Installer" } -UseBasicParsing

    if (-not (Test-PeExecutable $tmpExe)) {
        Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue
        throw "Downloaded executable failed integrity check (invalid PE header or size < 1 MB)."
    }

    if ($sumsAsset) {
        Write-Info "Verifying SHA-256 checksum against SHA256SUMS.txt..."
        $sumsResp = Invoke-WebRequest -Uri $sumsAsset.browser_download_url -Headers @{ "User-Agent" = "AirLift-Installer" } -UseBasicParsing
        $expected = Get-ExpectedSha256 -SumsText $sumsResp.Content -AssetName $asset.name
        if ($expected) {
            $actual = (Get-FileHash -LiteralPath $tmpExe -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actual -ne $expected) {
                Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue
                throw "SHA-256 checksum mismatch! Expected $expected, got $actual."
            }
            Write-Ok "SHA-256 checksum verified."
        } else {
            Write-Warn "No matching entry for $($asset.name) in SHA256SUMS.txt — continuing after PE header check."
        }
    }

    if (Test-Path -LiteralPath $ExePath) {
        Remove-Item -LiteralPath $ExePath -Force -ErrorAction SilentlyContinue
    }
    Move-Item -LiteralPath $tmpExe -Destination $ExePath -Force
    Write-Ok "Installed prebuilt $($asset.name) ($($rel.tag_name))."
    return $true
}

function Install-FromSource {
    $py = Ensure-PythonAvailable
    Write-Info "Using Python $($py.Version) ($($py.Exe))"

    $zipUrl = "https://github.com/$RepoSlug/archive/refs/heads/$RepoBranch.zip"
    $tmpZip = Join-Path $env:TEMP ("airlift_src_" + [Guid]::NewGuid().ToString("N") + ".zip")
    $extractRoot = Join-Path $env:TEMP ("airlift_ext_" + [Guid]::NewGuid().ToString("N"))

    try {
        Write-Info "Downloading source archive from GitHub ($RepoBranch)..."
        Invoke-WebRequest -Uri $zipUrl -OutFile $tmpZip -Headers @{ "User-Agent" = "AirLift-Installer" } -UseBasicParsing

        Write-Info "Extracting source files..."
        New-Item -ItemType Directory -Path $extractRoot -Force | Out-Null
        Expand-Archive -LiteralPath $tmpZip -DestinationPath $extractRoot -Force

        $innerDir = Get-ChildItem -LiteralPath $extractRoot -Directory | Select-Object -First 1
        if (-not $innerDir) {
            throw "Extracted source archive did not contain a project folder."
        }

        if (Test-Path -LiteralPath $SrcDir) {
            # Preserve venv across source rebuilds when possible
            $keepVenv = Join-Path $SrcDir "venv"
            $tempVenv = Join-Path $DataDir "_venv_keep"
            if (Test-Path -LiteralPath $keepVenv) {
                if (Test-Path -LiteralPath $tempVenv) { Remove-Item -LiteralPath $tempVenv -Recurse -Force -ErrorAction SilentlyContinue }
                Move-Item -LiteralPath $keepVenv -Destination $tempVenv -Force
            }
            Remove-Item -LiteralPath $SrcDir -Recurse -Force
            New-Item -ItemType Directory -Path $SrcDir -Force | Out-Null
            Copy-Item -Path (Join-Path $innerDir.FullName "*") -Destination $SrcDir -Recurse -Force
            if (Test-Path -LiteralPath $tempVenv) {
                Move-Item -LiteralPath $tempVenv -Destination (Join-Path $SrcDir "venv") -Force
            }
        } else {
            New-Item -ItemType Directory -Path $SrcDir -Force | Out-Null
            Copy-Item -Path (Join-Path $innerDir.FullName "*") -Destination $SrcDir -Recurse -Force
        }
    } finally {
        if (Test-Path -LiteralPath $tmpZip) { Remove-Item -LiteralPath $tmpZip -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $extractRoot) { Remove-Item -LiteralPath $extractRoot -Recurse -Force -ErrorAction SilentlyContinue }
    }

    $venvDir = Join-Path $SrcDir "venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPy)) {
        Write-Info "Creating isolated Python virtual environment..."
        $mkVenvArgs = @($py.Prefix) + @("-m", "venv", $venvDir)
        & $py.Exe @mkVenvArgs
        if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtual environment." }
    }

    Write-Info "Installing required packages (this may take 1-2 minutes)..."
    & $venvPy -m pip install --upgrade pip --quiet
    & $venvPy -m pip install -r (Join-Path $SrcDir "requirements.txt") --quiet
    if ($LASTEXITCODE -ne 0) { throw "Failed to install Python dependencies from requirements.txt." }

    Write-Info "Building AirLift_Studio.exe with PyInstaller..."
    Push-Location $SrcDir
    try {
        & $venvPy -m PyInstaller --clean --noconfirm "AirLift_Studio.spec"
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    } finally {
        Pop-Location
    }

    $builtExe = Join-Path $SrcDir "dist\AirLift_Studio.exe"
    if (-not (Test-Path -LiteralPath $builtExe)) {
        throw "Built executable not found at $builtExe"
    }

    New-Item -ItemType Directory -Path $AppDir -Force | Out-Null
    Copy-Item -LiteralPath $builtExe -Destination $ExePath -Force
    Write-Ok "Built and installed AirLift_Studio.exe from source."
}

# =====================================================================
# Banner
# =====================================================================
Write-Host ""
Write-Host "=====================================================" -ForegroundColor DarkCyan
Write-Host "              AirLift Studio Installer               " -ForegroundColor Cyan
Write-Host "=====================================================" -ForegroundColor DarkCyan

# Ensure TLS 1.2+ on Windows PowerShell 5.1
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {}

# =====================================================================
# Uninstall Mode
# =====================================================================
if ($Uninstall) {
    Write-Step 1 3 "Stopping running AirLift Studio processes..."
    Stop-AirLiftProcesses
    Write-Ok "Processes stopped."

    Write-Step 2 3 "Removing application files and shortcuts..."
    Remove-Shortcuts
    foreach ($d in @($AppDir, $SrcDir)) {
        if (Test-Path -LiteralPath $d) {
            Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
            Write-Info "Deleted $d"
        }
    }
    Write-Ok "Application files removed."

    Write-Step 3 3 "User data cleanup..."
    if ($PurgeData) {
        if (Test-Path -LiteralPath $DataDir) {
            Remove-Item -LiteralPath $DataDir -Recurse -Force -ErrorAction SilentlyContinue
            Write-Ok "Deleted all user data at $DataDir"
        }
    } else {
        Write-Ok "Preserved user data (airlift_db.json, airlift_prefs.json, secrets.bin) in $DataDir"
        Write-Info "Tip: Re-run with -PurgeData to also remove all saved devices and preferences."
    }

    Write-Host ""
    Write-Host "AirLift Studio has been uninstalled." -ForegroundColor Green
    return
}

# =====================================================================
# Install / Update Mode
# =====================================================================
Write-Step 1 4 "Preparing environment & stopping running instances..."
Stop-AirLiftProcesses
New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
Write-Ok "Install folder ready: $AppDir"

Write-Step 2 4 "Fetching AirLift Studio..."
$installed = $false
if (-not $FromSource) {
    $installed = Install-FromPrebuiltRelease
}
if (-not $installed) {
    Install-FromSource
}

Write-Step 3 4 "Creating Desktop & Start Menu shortcuts..."
Remove-Shortcuts
New-AppShortcut -LnkPath $DesktopLnk -TargetExe $ExePath -Description "AirLift Studio — ESP32 & ESP8266 OTA IDE"
New-AppShortcut -LnkPath $StartMenuLnk -TargetExe $ExePath -Description "AirLift Studio — ESP32 & ESP8266 OTA IDE"
Write-Ok "Desktop shortcut: $DesktopLnk"
Write-Ok "Start Menu shortcut: $StartMenuLnk"

Write-Step 4 4 "Finishing installation..."
Write-Host ""
Write-Host "=====================================================" -ForegroundColor Green
Write-Host "   AirLift Studio installed successfully!            " -ForegroundColor Green
Write-Host "=====================================================" -ForegroundColor Green
Write-Host "  Executable : $ExePath" -ForegroundColor Gray
Write-Host "  User Data  : $DataDir" -ForegroundColor Gray
Write-Host "  Desktop    : $DesktopLnk" -ForegroundColor Gray
Write-Host "  Start Menu : $StartMenuLnk" -ForegroundColor Gray
Write-Host ""

if (-not $NoLaunch) {
    Write-Info "Launching AirLift Studio..."
    Start-Process -FilePath $ExePath -WorkingDirectory $AppDir
}
