# ============================================================
# HFT Quant Project - Global Launcher
# Type 'market' in PowerShell to launch the EXCHEQUER text terminal from any folder.
# Auto-detects project root — no hardcoded paths.
# ============================================================
param(
    [string]$Command = "",
    [string]$Arg1 = ""
)

$ErrorActionPreference = "Continue"

# ── Auto-detect project root (where THIS script lives) ─────
$PROJECT_ROOT = Split-Path -Parent $PSCommandPath

# ── Auto-detect Python ─────────────────────────────────────
function Get-PythonPath {
    $venvPython = Join-Path $PROJECT_ROOT ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) { return $venvPython }

    foreach ($cmd in @("python3", "python", "py")) {
        try {
            $exe = & $cmd -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe.Trim())) {
                return $exe.Trim()
            }
        } catch {}
    }
    # Fallback: common install paths
    $fallbacks = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "C:\Python313\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe",
        "C:\Program Files\Python313\python.exe"
    )
    foreach ($p in $fallbacks) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

$PYTHON = Get-PythonPath
if (-not $PYTHON) {
    Write-Host "  [!] Python not found. Install Python 3.10+ from https://python.org" -ForegroundColor Red
    Write-Host "  [!] Then re-run: setup.ps1" -ForegroundColor Red
    exit 1
}

$env:PYTHONIOENCODING = "utf-8"

function Invoke-PythonScript {
    param($ScriptPath, $ArgsList = @())
    $fullPath = Join-Path $PROJECT_ROOT $ScriptPath
    if (Test-Path $fullPath) {
        & $PYTHON $fullPath @ArgsList
        return $LASTEXITCODE
    } else {
        Write-Host "  [!] Script not found: $fullPath" -ForegroundColor Red
        return 1
    }
}

function Show-Banner {
    Clear-Host
    Write-Host ""
    Write-Host "  ==============================================================" -ForegroundColor Cyan
    Write-Host "        HFT QUANT TERMINAL  v3.0" -ForegroundColor Yellow
    Write-Host "        US Equities | NSE India | L3 Tick Data" -ForegroundColor DarkGray
    Write-Host "  ==============================================================" -ForegroundColor Cyan
    Write-Host ""
}

function Show-Landing {
    Show-Banner
    Write-Host "  PROJECT STATUS" -ForegroundColor Green
    Write-Host "  --------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "  Root       : $PROJECT_ROOT" -ForegroundColor White
    Write-Host "  Python     : $PYTHON" -ForegroundColor White
    Write-Host "  Historical strategy runs are exploratory; results are not independently reproduced." -ForegroundColor Yellow
    Write-Host "  14 code-ready | 2 blueprints" -ForegroundColor White
    Write-Host ""

    Write-Host "  REPORTED STRATEGY RESULTS (unverified; see report caveats)" -ForegroundColor Green
    Write-Host "  --------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "  RCP  Range Capture Parallel     Local rerun: Rs -6.09M, 3.1% WR [EXPLORATORY]" -ForegroundColor Yellow
    Write-Host "  MP   Momentum Pyramiding        Rs   +422,289  49.4% WR [EXPLORATORY]" -ForegroundColor Yellow
    Write-Host "  LES  Ladder Entry Scalp         Rs   +209,022  44.4% WR [EXPLORATORY]" -ForegroundColor Green
    Write-Host "  VTDL VWAP Divergence Ladder     Rs   +140,886  91.6% WR [EXPLORATORY]" -ForegroundColor Green
    Write-Host "  MR   Mean Reversion (50,1.5s)   +16.17%       Sharpe 5.08 [EXPLORATORY]" -ForegroundColor Green
    Write-Host "  ENS  Ensemble (4 strategies)    +7.01%        Sharpe 2.87 [EXPLORATORY]" -ForegroundColor Green
    Write-Host ""

    Write-Host "  Blueprint Strategies (new, need tick/real-pair data):" -ForegroundColor Cyan
    Write-Host "  OBI  Order Book Imbalance       Pipeline functional [needs tick data]" -ForegroundColor Yellow
    Write-Host "  STAT Kalman Pairs Stat Arb      Pipeline functional [needs real pairs]" -ForegroundColor Yellow
    Write-Host ""

    Write-Host "  COMMANDS" -ForegroundColor Green
    Write-Host "  --------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "  market               Open EXCHEQUER dashboard" -ForegroundColor White
    Write-Host "  pipers backtest      Run ALL backtests (tactics + events + ML)" -ForegroundColor White
    Write-Host "  pipers tactics       Run 7 multi-lot tactic backtests" -ForegroundColor White
    Write-Host "  pipers events        Run event-driven strategy backtests" -ForegroundColor White
    Write-Host "  pipers ml            Run ML ensemble backtest" -ForegroundColor White
    Write-Host "  pipers obi           Run Order Book Imbalance backtest" -ForegroundColor White
    Write-Host "  pipers statarb       Run Stat Arb Kalman backtest" -ForegroundColor White
    Write-Host "  pipers compare       Run strategy comparison" -ForegroundColor White
    Write-Host "  pipers strategies    List all 32 strategies" -ForegroundColor White
    Write-Host "  pipers dashboard     Launch trading dashboard" -ForegroundColor White
    Write-Host "  pipers help          Show detailed help" -ForegroundColor White
    Write-Host ""
    Write-Host "  Report: BACKTEST_REPORT_2026-05-27.md" -ForegroundColor DarkGray
    Write-Host "  Blueprints: docs/ORDER_BOOK_IMBALANCE_BLUEPRINT.md" -ForegroundColor DarkGray
    Write-Host "              docs/STAT_ARB_BLUEPRINT.md" -ForegroundColor DarkGray
    Write-Host ""
}

function Show-Strategies {
    Show-Banner
    Write-Host "  COMPLETE STRATEGY INVENTORY (32 total)" -ForegroundColor Green
    Write-Host "  --------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host ""
    Write-Host "  REPORTED RUNS (not independently reproduced)" -ForegroundColor Cyan
    $tested = @(
        @{N=1; Name="LES Ladder Entry Scalp"; Result="Rs +209K, 44.4% WR"},
        @{N=2; Name="MP Momentum Pyramiding"; Result="Rs +422K, 49.4% WR"},
        @{N=3; Name="DPFL Dark Pool Footprint"; Result="Rs -18K, 44.1% WR"},
        @{N=4; Name="RCP Range Capture Parallel"; Result="Rs -6.09M, 3.1% WR (local data; exploratory)"},
        @{N=5; Name="SESO Sweep Exhaustion"; Result="Rs +4K, 57.1% WR"},
        @{N=6; Name="VTDL VWAP Divergence"; Result="Rs +141K, 91.6% WR"},
        @{N=7; Name="EODPL End-of-Day Pin"; Result="Rs +58K, 47.3% WR"},
        @{N=8; Name="MA Crossover (10/30)"; Result="+0.52%, Sharpe 0.56"},
        @{N=9; Name="MA Crossover (20/50)"; Result="-0.08%, Sharpe -0.08"},
        @{N=10; Name="MA Crossover (50/200)"; Result="+2.89%, Sharpe 2.40"},
        @{N=11; Name="Mean Reversion (20, 2sig)"; Result="+10.18%, Sharpe 4.90"},
        @{N=12; Name="Mean Reversion (50, 1.5sig)"; Result="+16.17%, Sharpe 5.08"},
        @{N=13; Name="Mean Reversion (100, 2.5sig)"; Result="0 trades"},
        @{N=14; Name="Ensemble (4 strategies)"; Result="+7.01%, Sharpe 2.87"},
        @{N=15; Name="Stress Tests (5 regimes)"; Result="MR dominates all"},
        @{N=16; Name="RELIANCE ML Ensemble v2"; Result="+0.43%, Sharpe 4.48"},
        @{N=17; Name="Parameter Sweep (MA)"; Result="Best: MA(10,20) Sharpe 2.85"},
        @{N=18; Name="OBI Imbalance (blueprint)"; Result="3 trades, needs tick data"},
        @{N=19; Name="Stat Arb Kalman (blueprint)"; Result="1.2K trades, needs real pairs"}
    )
    foreach ($s in $tested) {
        $col = if ($s.Result -match "\+|trades, need") { "Green" } elseif ($s.Result -match "0 trades|needs") { "Yellow" } else { "Red" }
        Write-Host ("  {0,2}. {1,-28} " -f $s.N, $s.Name) -NoNewline
        Write-Host $s.Result -ForegroundColor $col
    }
    Write-Host ""
    Write-Host "  CODE-READY (not yet tested - 13 strategies)" -ForegroundColor DarkGray
    $untested = @(
        "Pairs Trading", "Momentum Breakout", "VWAP Reversion",
        "TSMOM Time-Series Momentum", "HFT Market Maker Agent",
        "HFT Latency Arb Agent", "HFT Stat Arb Agent",
        "Retail/Semi-Pro/Institutional Agents",
        "Pro Strategy Detector (x12 signals)",
        "GRU-CNN / Siamese LSTM / Regime Adaptive DL"
    )
    foreach ($s in $untested) {
        Write-Host "       $s" -ForegroundColor DarkGray
    }
    Write-Host ""
}

function Invoke-Backtest {
    param($Name, $Path)
    Write-Host ""
    Write-Host "  ==============================================================" -ForegroundColor Cyan
    Write-Host "  Running: $Name" -ForegroundColor Yellow
    Write-Host "  ==============================================================" -ForegroundColor Cyan
    Push-Location (Join-Path $PROJECT_ROOT "hft-strategies")
    & $PYTHON $Path
    Pop-Location
}

function Run-Tactics {
    Show-Banner
    Write-Host "  RUNNING: All 7 Multi-Lot Tactics" -ForegroundColor Yellow
    Write-Host "  Data: SBIN_real.parquet (31,500 ticks)" -ForegroundColor DarkGray
    $tactics = @(
        @{N="LES"; F="test_les_backtest.py"},
        @{N="MP"; F="test_mp_backtest.py"},
        @{N="DPFL"; F="test_dpfl_backtest.py"},
        @{N="RCP"; F="test_rcp_backtest.py"},
        @{N="SESO"; F="test_seso_backtest.py"},
        @{N="VTDL"; F="test_vtdl_backtest.py"},
        @{N="EODPL"; F="test_eodpl_backtest.py"}
    )
    foreach ($t in $tactics) {
        Invoke-Backtest -Name $t.N -Path $t.F
    }
    Write-Host ""
    Write-Host "  All 7 tactics completed." -ForegroundColor Green
    Write-Host ""
}

function Run-Events {
    Push-Location (Join-Path $PROJECT_ROOT "hft-strategies")
    & $PYTHON "examples/multi_backtest.py"
    Pop-Location
}

function Run-ML {
    Push-Location (Join-Path $PROJECT_ROOT "hft-ml")
    & $PYTHON "backtest_fast.py" --model "output/RELIANCE_ensemble.joblib" --data "data/RELIANCE_live.parquet" --symbol "RELIANCE" --confidence 0 --inverse --stop-loss 50 --take-profit 100 --signal-strength 0.10
    Pop-Location
}

function Run-AllBacktests {
    Show-Banner
    Write-Host "  RUNNING: Complete Backtest Suite" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  [1/3] Multi-Lot Tactics (7 strategies)..." -ForegroundColor Cyan
    Run-Tactics
    Write-Host "  [2/3] Event-Driven Strategies..." -ForegroundColor Cyan
    Run-Events
    Write-Host "  [3/3] ML Model Backtest..." -ForegroundColor Cyan
    Run-ML
    Write-Host "  All backtests complete!" -ForegroundColor Green
}

function Show-Help {
    Show-Banner
    Write-Host "  COMMANDS" -ForegroundColor Green
    Write-Host "  --------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "  market              Open text terminal (works from any folder)" -ForegroundColor White
    Write-Host "  market --help       Show the complete usage guide" -ForegroundColor White
    Write-Host "  pipers backtest     Run ALL backtests" -ForegroundColor White
    Write-Host "  pipers tactics      Run multi-lot tactics" -ForegroundColor White
    Write-Host "  pipers events       Run event-driven strategies" -ForegroundColor White
    Write-Host "  pipers ml           Run ML ensemble backtest" -ForegroundColor White
    Write-Host "  pipers obi          Run OBI blueprint backtest" -ForegroundColor White
    Write-Host "  pipers statarb      Run Stat Arb backtest" -ForegroundColor White
    Write-Host "  pipers compare      Run strategy comparison" -ForegroundColor White
    Write-Host "  pipers strategies   List all 32 strategies" -ForegroundColor White
    Write-Host "  market register     Create a local dashboard account" -ForegroundColor White
    Write-Host "  market login        Open dashboard login" -ForegroundColor White
    Write-Host "  market dashboard    Show the terminal dashboard" -ForegroundColor White
    Write-Host "  market about        Show the project overview" -ForegroundColor White
    Write-Host "  market history      Show project development history" -ForegroundColor White
    Write-Host "  market web          Open the separate browser dashboard" -ForegroundColor White
    Write-Host "  pipers help         Show this help" -ForegroundColor White
    Write-Host ""
    Write-Host "  QUICK ALIASES" -ForegroundColor Green
    Write-Host "  mkt       = pipers" -ForegroundColor DarkGray
    Write-Host "  backtest  = pipers backtest" -ForegroundColor DarkGray
    Write-Host "  tactics   = pipers tactics" -ForegroundColor DarkGray
    Write-Host ""
    Write-Host "  PROJECT STRUCTURE" -ForegroundColor Green
    Write-Host "  hft-strategies/     Backtesting engine + tactics" -ForegroundColor DarkGray
    Write-Host "  hft-ml/             ML models, training, live trading" -ForegroundColor DarkGray
    Write-Host "  hft-matching-engine/ Rust matching engine" -ForegroundColor DarkGray
    Write-Host "  hft-dashboard/      Web dashboard" -ForegroundColor DarkGray
    Write-Host "  hft-simulation/     Market simulation" -ForegroundColor DarkGray
    Write-Host "  docs/               Blueprints & documentation" -ForegroundColor DarkGray
    Write-Host ""
}

function Start-ExchequerDashboard {
    $dashboardDir = Join-Path $PROJECT_ROOT "hft-dashboard"
    $serverScript = Join-Path $dashboardDir "dashboard_server.py"
    if (-not (Test-Path $serverScript)) {
        Write-Host "  [!] Dashboard files are missing: $serverScript" -ForegroundColor Red
        return
    }
    $portOpen = $false
    $client = [System.Net.Sockets.TcpClient]::new()
    try { $client.Connect('127.0.0.1', 8000); $portOpen = $true } catch {} finally { $client.Dispose() }
    if (-not $portOpen) {
        $dependencyCheck = & $PYTHON -c "import fastapi, uvicorn, numpy, pandas" 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  Dashboard dependencies are missing. Install them once with:" -ForegroundColor Yellow
            Write-Host "  & `"$PYTHON`" -m pip install -r `"$dashboardDir\requirements.txt`"" -ForegroundColor White
            return
        }
        $logPath = Join-Path $PROJECT_ROOT "tmp\dashboard-server.log"
        $logDir = Split-Path $logPath -Parent
        if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
        Start-Process -FilePath $PYTHON -ArgumentList @($serverScript) -WorkingDirectory $dashboardDir -WindowStyle Hidden -RedirectStandardOutput $logPath -RedirectStandardError (Join-Path $PROJECT_ROOT "tmp\dashboard-server-error.log") | Out-Null
        Start-Sleep -Seconds 5
        $client = [System.Net.Sockets.TcpClient]::new()
        try { $client.Connect('127.0.0.1', 8000); $portOpen = $true } catch {} finally { $client.Dispose() }
        if (-not $portOpen) {
            Write-Host "  [!] Dashboard failed to start. Check tmp\dashboard-server-error.log" -ForegroundColor Red
            return
        }
    }
    $launchUrl = switch ($Command.ToLower()) {
        "about" { "http://127.0.0.1:8000/?section=about"; break }
        "history" { "http://127.0.0.1:8000/?section=history"; break }
        "register" { "http://127.0.0.1:8000/?auth=register"; break }
        default { "http://127.0.0.1:8000/" }
    }
    Start-Process $launchUrl
    Write-Host "  EXCHEQUER dashboard opened at http://127.0.0.1:8000" -ForegroundColor Green
}

function Start-ExchequerTerminal {
    $richCheck = & $PYTHON -c "import rich" 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  EXCHEQUER terminal UI needs the Rich package." -ForegroundColor Yellow
        Write-Host "  Install once with: `"$PYTHON`" -m pip install rich" -ForegroundColor White
        return
    }
    Invoke-PythonScript "hft-dashboard\terminal_app.py" @($Command.ToLower())
}

# ── Dispatch ───────────────────────────────────────────────
switch ($Command.ToLower()) {
    ""          { Invoke-PythonScript "hft-dashboard\terminal_app.py" @() }
    "help"      { Invoke-PythonScript "hft-dashboard\terminal_app.py" @("--help") }
    "--help"    { Invoke-PythonScript "hft-dashboard\terminal_app.py" @("--help") }
    "-h"        { Invoke-PythonScript "hft-dashboard\terminal_app.py" @("--help") }
    "strategies" { Show-Strategies }
    "backtest"  { Run-AllBacktests }
    "tactics"   { Run-Tactics }
    "events"    { Run-Events }
    "ml"        { Run-ML }
    "obi"       { Invoke-Backtest -Name "Order Book Imbalance" -Path "backtest_obi_strategy.py" }
    "statarb"   { Invoke-Backtest -Name "Stat Arb Kalman" -Path "backtest_stat_arb.py" }
    "compare"   { Invoke-Backtest -Name "Strategy Comparison" -Path "examples/multi_backtest.py" }
    "dashboard" { Start-ExchequerTerminal }
    "register" { Start-ExchequerTerminal }
    "login" { Start-ExchequerTerminal }
    "about" { Start-ExchequerTerminal }
    "history" { Start-ExchequerTerminal }
    "research" { Start-ExchequerTerminal }
    "web" { Start-ExchequerDashboard }
    "run" {
        Invoke-Backtest -Name $Arg1 -Path $Arg1
    }
    default {
        Write-Host "  Unknown command: $Command" -ForegroundColor Red
        Write-Host "  Type 'market help' for available commands" -ForegroundColor Yellow
    }
}

