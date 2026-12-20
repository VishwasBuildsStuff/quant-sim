# EXCHEQUER

EXCHEQUER is a Windows-first quantitative research and market simulation project. Its current focus is an inspectable NSE history workflow: validate local market data, run baseline candle strategies, compare results, and preserve reports with their assumptions.

The project helps answer a practical question: **does a strategy still look reasonable when the data, trading costs, execution assumptions, and evaluation period are visible?** A backtest is an experiment, not evidence of future profit.

## Start on Windows

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window, then run market from any directory. Use market --help for terminal controls and market research to open its local dataset workflow. The terminal reads saved research reports. It does not connect to a live exchange or send broker orders.

## Research from the command line

~~~powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
~~~

Review validation findings before running backtest or compare. Findings that require review need the matching data hash, validation hash, and a written review note. Reports and the local experiment registry are saved under research_runs/ by default.

## Documentation

- [Project overview](README_PROJECT.md)
- [Technical guide](README_TECHNICAL.md)
- [Research CLI reference](hft-strategies/RESEARCH_CLI.md)
- [Local NSE research note](docs/LOCAL_NSE_RESEARCH_PAPER.md)
- [Optional browser dashboard](hft-dashboard/README.md)

## Project areas

hft-strategies/research_cli.py and research_platform/ contain the active local research workflow. hft-dashboard/ contains the Windows text terminal and an optional, separate browser dashboard. hft-matching-engine/ contains a Rust order-book simulator and its verification suite. hft-simulation/, hft-ml/, and hft-trend-intelligence/ contain separate experiments and are not all connected to the research workflow. Design notes describe proposals, not delivered or validated features.

NSE MCP quotes are delayed and informational. Daily history is requested in windows of up to three months. Candle strategies use local historical OHLCV data. Order-book-shaped replay requires an explicit local file and can be synthetic or unverified. EXCHEQUER currently has no broker order routing or validated live strategy performance.

Repository: [VishwasBuildsStuff/quant-sim](https://github.com/VishwasBuildsStuff/quant-sim)
