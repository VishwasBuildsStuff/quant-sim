# EXCHEQUER Project Documentation

## Purpose

EXCHEQUER provides a local workflow for evaluating quantitative trading ideas using historical market data and explicit assumptions. The project is Windows-first and currently centers on an interactive terminal and a Python research CLI.

## Current workflow

1. Fetch daily NSE history, up to three months per request, or provide a local CSV/Parquet OHLCV file.
2. Validate source shape, timestamps, dates, expected NSE sessions, price returns, and volume.
3. Inspect findings that require review and approve only with the matching dataset hash, review-context hash, and note.
4. Run a baseline candle strategy or compare strategies with buy-and-hold. Signals use closed candles and next-candle-open fills with fees and slippage recorded.
5. Review JSON/HTML reports and the local SQLite experiment registry.

The available candle baselines are moving-average crossover, mean reversion, and time-series momentum. Order-book replay is a separate exploratory command requiring an explicit data file.

## Applications and packages

- hft-strategies/research_cli.py is the active command-line research interface.
- hft-dashboard/terminal_app.py and terminal_ui.py provide the market text terminal.
- hft-matching-engine/ contains Rust matching logic and correctness tests.
- hft-simulation/, hft-ml/, hft-trend-intelligence/, and the optional browser dashboard are separate code areas.

## Data and results

Raw files are kept as input. Corporate-action adjustments operate on an in-memory copy when explicitly requested. Reports and registry entries record source hashes and run assumptions. The registry is a local integrity aid and is not externally anchored.

## Limitations

Quote data is delayed and informational. NSE history requests have a three-month maximum. The bundled session calendar covers 2024–2026 and requires maintenance. Review findings and calendar coverage need human judgment. Synthetic or unverified order-book data cannot support claims about real executable performance. EXCHEQUER does not currently route broker orders or establish future profitability.

For operating instructions, see [HOW_TO_RUN.md](../HOW_TO_RUN.md). For exact CLI commands, see [RESEARCH_CLI.md](../hft-strategies/RESEARCH_CLI.md).
