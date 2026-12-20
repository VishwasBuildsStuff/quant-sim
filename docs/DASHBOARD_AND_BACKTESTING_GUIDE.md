# EXCHEQUER Terminal and Research Guide

## Start the Windows terminal

Run powershell -ExecutionPolicy Bypass -File .\setup.ps1 from the project root. Open a new PowerShell session, then run market. The text interface supports Dashboard, History, About, Register, Login, and Research. Use market --help for keyboard and command details.

The dashboard reads local research reports. It does not imply a live exchange connection. The optional browser application is separate and is documented in [hft-dashboard/README.md](../hft-dashboard/README.md).

## Validate historical data

~~~powershell
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
~~~

Review missing sessions, outliers, and source information. A run requiring review must receive the exact source and review-context hashes returned by validation, along with a note explaining the review.

## Run and compare

~~~powershell
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.csv --symbol RELIANCE --split-date 2026-10-01
~~~

Candle strategies form signals after a candle completes and execute at the next candle open. Fees and slippage are configurable. Reports are written under research_runs/ by default.

A short or incomplete dataset can misrepresent longer-term behavior. Compare with a benchmark, preserve a separate evaluation period, and test cost sensitivity. NSE quote data is delayed and informational. Synthetic order-book data is not live market depth. Historical simulation does not guarantee future returns.

See [the CLI reference](../hft-strategies/RESEARCH_CLI.md) for commands and review behavior.
