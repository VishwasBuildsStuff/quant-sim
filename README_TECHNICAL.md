# EXCHEQUER Technical Guide

This guide covers the active local NSE research workflow and the Windows text terminal. The repository also contains independent simulation, ML, trend-analysis, matching-engine, and browser-dashboard code. They are not a single integrated live-trading system.

## Windows terminal

From the repository root:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window and run market. market --help lists terminal controls. market research opens the interactive research screen. It discovers local CSV and Parquet files under data/, invokes the research CLI for validation and runs, and displays saved reports. Register and login are local terminal account features. This terminal does not connect to a live market feed or route broker orders.

## Python requirements

The research CLI needs Python 3.10 or later, pandas, and numpy. Install pyarrow to read Parquet. A fresh environment can be prepared with:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install pandas numpy pyarrow rich
~~~

The repository-wide requirements.txt contains dependencies for optional components and can install a much larger stack.

## Research commands

~~~powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py quote RELIANCE
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.csv --symbol RELIANCE --split-date 2026-10-01
python .\hft-strategies\research_cli.py strategy list
python .\hft-strategies\research_cli.py strategy template --out .\my_momentum.py
python .\hft-strategies\research_cli.py strategy import .\my_momentum.py
python .\hft-strategies\research_cli.py registry list
python .\hft-strategies\research_cli.py registry verify
~~~

Available candle strategies are ma-crossover, mean-reversion, and tsmom. Daily candle input needs timestamp, open, high, low, close, and volume columns. history supports at most three months per request.

Validation prints a dataset SHA-256 and a review-context SHA-256. If findings require review, inspect them first and pass those exact hashes plus a non-empty note to a run command. Validation checks the data against the bundled NSE calendar and rolling median/MAD anomaly rules. The bundled calendar covers 2024 through 2026.

Signals use completed candles and execute at the next candle open. Reported costs include configured fees and slippage. A comparison with --split-date evaluates observations on or before the date as in-sample and later observations as out-of-sample, with each period starting from fresh capital. This basic chronological check does not prevent all research bias.

Reports are written as JSON and HTML under research_runs/. The same directory stores registry.sqlite3 unless a custom output or registry path is supplied. Registry verification checks the local hash chain and available referenced files. It is a local integrity aid, not an externally anchored audit service.

## Custom strategies

In the terminal Research screen, select a dataset and press B at the validation screen. Press I to import a trusted Python file or N to create a rule strategy from a built-in indicator and entry/exit comparisons. Python strategies must define generate_positions(candles, params) and return one integer signal (-1, 0, or 1) per input candle. They execute locally as Python code. Imported files and rule definitions are kept under hft-strategies/custom_strategies/.

The command line supports strategy list, strategy template --out PATH, strategy import PATH, and strategy validate ID. A run records the strategy kind, identifier, and source or rule-definition SHA-256 in its report and experiment manifest. Custom strategies use the same data review gate, next-candle-open execution, fees, and slippage as built-ins.

The rule builder supports SMA, EMA, RSI, momentum percent change, and Bollinger percent position. It creates long/flat rules by comparing the chosen indicator with a numeric entry threshold and a numeric exit threshold. Bollinger percent position is 0 at the lower band and 1 at the upper band. The rule builder does not evaluate free-form Python expressions.

## Matching engine checks

The Rust matching engine has a focused verification suite. From hft-matching-engine/, run cargo test --test verification_suite. These tests check specified matching behavior and invariants. They do not establish production readiness or a latency benchmark.

## Optional browser dashboard

hft-dashboard/dashboard_server.py is a separate optional browser dashboard. Install hft-dashboard/requirements.txt, run the server from that directory, and open http://localhost:8000. It is separate from the market text terminal and should be treated as a local simulation or monitoring view. See [its README](hft-dashboard/README.md).

NSE MCP quote data is delayed and informational. Order-book replay requires explicit local data, which can be synthetic or unverified. None of these workflows demonstrates a profitable live strategy or sends real orders.
