# ============================================================
# HFT Quant Project - Portable Setup Script
# Run once from the project root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# No hardcoded paths — works from any folder on any machine.
# ============================================================
param(
    [switch]$InstallDependencies
)

$ErrorActionPreference = "Continue"

# ── Detect project root (where THIS script lives) ─────────
$PROJECT_ROOT = $PSScriptRoot

Write-Host ""
Write-Host "  EXCHEQUER TERMINAL - SETUP" -ForegroundColor Cyan
Write-Host "  Project root : $PROJECT_ROOT" -ForegroundColor DarkGray
Write-Host ""

# ── 1. Auto-detect Python ──────────────────────────────────
$pythonPath = $null

# Try common commands first
foreach ($cmd in @("python3", "python", "py")) {
    try {
        $ver = & $cmd -c "import sys; print(sys.executable); print(sys.version)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver) {
            $lines = $ver -split "`n"
            $pythonPath = $lines[0].Trim()
            $pythonVersion = $lines[1].Trim()
            Write-Host "  [+] Python found: $pythonVersion" -ForegroundColor Green
            Write-Host "      Path: $pythonPath" -ForegroundColor DarkGray
            break
        }
    } catch {}
}

# Fall back to common install paths
if (-not $pythonPath) {
    $commonPaths = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "C:\Python313\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe",
        "C:\Program Files\Python313\python.exe"
    )
    foreach ($p in $commonPaths) {
        if (Test-Path $p) {
            $pythonPath = $p
            $pythonVersion = & $p --version 2>&1
            Write-Host "  [+] Python found: $pythonVersion (at $p)" -ForegroundColor Green
            break
        }
    }
}

if (-not $pythonPath) {
    Write-Host "  [!] Python 3.10+ not found." -ForegroundColor Red
    Write-Host "  [!] Install from https://www.python.org/downloads/" -ForegroundColor Red
    Write-Host "  [!] Make sure 'Add Python to PATH' is checked during install." -ForegroundColor Red
    exit 1
}

$pythonDir = Split-Path $pythonPath -Parent
$pythonScripts = Join-Path $pythonDir "Scripts"

# ── 2. Add project root + Python to PATH ──────────────────
$userPath = [Environment]::GetEnvironmentVariable("PATH", "User")
$pathsToAdd = @()

if ($userPath -notlike "*$PROJECT_ROOT*") {
    $pathsToAdd += $PROJECT_ROOT
}
if ($userPath -notlike "*$pythonDir*") {
    $pathsToAdd += $pythonDir
}
if ((Test-Path $pythonScripts) -and ($userPath -notlike "*$pythonScripts*")) {
    $pathsToAdd += $pythonScripts
}

if ($pathsToAdd.Count -gt 0) {
    $newPath = $userPath.TrimEnd(';') + ";" + ($pathsToAdd -join ";")
    [Environment]::SetEnvironmentVariable("PATH", $newPath, "User")
    $env:PATH = "$env:PATH;" + ($pathsToAdd -join ";")
    Write-Host "  [+] Added to PATH:" -ForegroundColor Green
    foreach ($p in $pathsToAdd) {
        Write-Host "      $p" -ForegroundColor DarkGray
    }
} else {
    Write-Host "  [i] PATH already configured" -ForegroundColor DarkGray
}

# ── 3. Update PowerShell profile with 'market' function ────
$profileDir = Split-Path $PROFILE -Parent
if (-not (Test-Path $profileDir)) {
    New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
}

$needsUpdate = $true
$profileLines = @()
if (Test-Path $PROFILE) {
    $profileLines = Get-Content $PROFILE -ErrorAction SilentlyContinue
    # Check if the profile already has the correct market command
    $correctMarker = "function market { & `"$PROJECT_ROOT\pipers.ps1`""
    foreach ($line in $profileLines) {
        if ($line -match [regex]::Escape($correctMarker)) {
            $needsUpdate = $false
            break
        }
    }
}

if ($needsUpdate) {
    Write-Host "  [*] Updating profile..." -ForegroundColor Cyan

    # Remove old HFT-related function lines and the old auto-generated block
    $cleanLines = @()
    $skipUntilEndBlock = $false
    foreach ($line in $profileLines) {
        # Skip old auto-generated comment blocks
        if ($line -match '# ── HFT Quant Terminal') { $skipUntilEndBlock = $true; continue }
        if ($line -match '# ── HFT' -or $line -match '# Auto-add Python') { $skipUntilEndBlock = $true; continue }
        if ($skipUntilEndBlock) {
            # Keep skipping until a blank line or non-HFT content
            if ($line -match '^\s*$') { $skipUntilEndBlock = $false; continue }
            continue
        }
        # Replace launcher functions so they always point at this project folder
        if ($line -match '^\s*function (market|mkt|pipers|backtest|tactics)\s*\{') { continue }
        # Also remove old PYTHONIOENCODING line
        if ($line -match '\$env:PYTHONIOENCODING\s*=') { continue }
        $cleanLines += $line
    }

    # Trim trailing blank lines
    while ($cleanLines.Count -gt 0 -and $cleanLines[-1] -match '^\s*$') {
        $cleanLines = $cleanLines[0..($cleanLines.Count - 2)]
    }

    # Append the new HFT block
    $newBlock = @(
        "",
        "# ── HFT Quant Terminal (auto-generated by setup.ps1) ──────",
        "`$env:PYTHONIOENCODING = 'utf-8'",
        "function market { & `"$PROJECT_ROOT\pipers.ps1`" @args }",
        "function pipers { market @args }",
        "function mkt { market @args }",
        "function backtest { market backtest @args }",
        "function tactics { market tactics @args }"
    )
    $cleanLines += $newBlock

    $cleanLines -join "`r`n" | Set-Content -Path $PROFILE -Encoding UTF8
    Write-Host "  [+] Updated 'market' command in PowerShell profile" -ForegroundColor Green
} else {
    Write-Host "  [i] 'market' command already up-to-date" -ForegroundColor DarkGray
}

# ── 4. Optionally install the full Python stack
Write-Host ""
if ($InstallDependencies) {
    Write-Host "  [*] Installing full Python dependencies..." -ForegroundColor Cyan
    $reqPath = Join-Path $PROJECT_ROOT "requirements.txt"
    if (Test-Path $reqPath) {
        $venvPython = Join-Path $PROJECT_ROOT ".venv\Scripts\python.exe"
        if (-not (Test-Path $venvPython)) {
            & $pythonPath -m venv (Join-Path $PROJECT_ROOT ".venv")
        }
        if (Test-Path $venvPython) {
            & $venvPython -m pip install -r $reqPath
        } else {
            Write-Host "  [!] Could not create the project virtual environment." -ForegroundColor Yellow
            Write-Host "      Create .venv manually and install requirements.txt there." -ForegroundColor Yellow
        }
        if ($LASTEXITCODE -eq 0) {
            Write-Host "  [+] Dependencies installed in .venv" -ForegroundColor Green
        } else {
            Write-Host "  [!] Some dependencies failed to install." -ForegroundColor Yellow
            Write-Host "      Prefer a virtual environment; see DOWNLOAD.md" -ForegroundColor Yellow
        }
    } else {
        Write-Host "  [!] requirements.txt not found — skipping" -ForegroundColor Yellow
    }
} else {
    Write-Host "  [i] Skipping full ML dependency install." -ForegroundColor DarkGray
    Write-Host "      Install only the component you plan to run; see DOWNLOAD.md" -ForegroundColor DarkGray
}

# ── 5. Verify the launcher ─────────────────────────────────
$launcherPath = Join-Path $PROJECT_ROOT "pipers.ps1"
if (-not (Test-Path $launcherPath)) {
    Write-Host "  [!] pipers.ps1 not found in project root" -ForegroundColor Red
    Write-Host "  [!] The launcher script is missing. Re-download the project." -ForegroundColor Red
    exit 1
}

# ── Done ───────────────────────────────────────────────────
Write-Host ""
Write-Host "  ==============================================================" -ForegroundColor Green
Write-Host "        SETUP COMPLETE!" -ForegroundColor Green
Write-Host "  ==============================================================" -ForegroundColor Green
Write-Host ""
Write-Host "  RESTART PowerShell, then type:" -ForegroundColor Yellow
Write-Host ""
Write-Host "    market" -ForegroundColor White -NoNewline
Write-Host "              Open the interactive EXCHEQUER terminal" -ForegroundColor DarkGray
Write-Host "    market --help" -ForegroundColor White -NoNewline
Write-Host "       Show the complete terminal and research CLI guide" -ForegroundColor DarkGray
Write-Host "    market backtest" -ForegroundColor White -NoNewline
Write-Host "     Run ALL backtests" -ForegroundColor DarkGray
Write-Host "    market tactics" -ForegroundColor White -NoNewline
Write-Host "      Run 7 multi-lot tactics" -ForegroundColor DarkGray
Write-Host "    market strategies" -ForegroundColor White -NoNewline
Write-Host "   List all 32 strategies" -ForegroundColor DarkGray
Write-Host "    market dashboard" -ForegroundColor White -NoNewline
Write-Host "    Show the terminal dashboard" -ForegroundColor DarkGray
Write-Host "    market register" -ForegroundColor White -NoNewline
Write-Host "     Create a local dashboard account" -ForegroundColor DarkGray
Write-Host "    market login" -ForegroundColor White -NoNewline
Write-Host "        Sign in to your local terminal account" -ForegroundColor DarkGray
Write-Host "    market about / history" -ForegroundColor White -NoNewline
Write-Host " Show project information" -ForegroundColor DarkGray
Write-Host "    market web" -ForegroundColor White -NoNewline
Write-Host "             Optional browser dashboard" -ForegroundColor DarkGray
Write-Host "    market help" -ForegroundColor White -NoNewline
Write-Host "          Show all commands" -ForegroundColor DarkGray
Write-Host ""
Write-Host "  Aliases: pipers, mkt, backtest, tactics" -ForegroundColor DarkGray
Write-Host ""
