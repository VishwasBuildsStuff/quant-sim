# EXCHEQUER Technical Guide

EXCHEQUER is a local-first NSE quantitative research project. Its active research workflow is a Python CLI that validates historical files, runs simple strategies, writes JSON/HTML reports, and records experiment provenance in a local SQLite ledger. The repository also contains a Rust matching engine and older simulation/dashboard components; they are separate parts of the codebase and are not all connected to the research CLI.

## Current capabilities

- **Quotes and history:** query delayed, informational NSE MCP quotes and request up to three months of daily history per request.
- **Data import:** load CSV or Parquet OHLCV files; validate required columns, timestamps, price ranges, duplicates, and basic gaps; record a SHA-256 hash and provenance.
- **Data integrity gate:** check NSE Capital Market sessions and use rolling median/MAD checks for unusual price returns and volume. Flagged data pauses before candle backtesting until reviewed against its exact source hash.
- **Corporate actions:** optionally backward-adjust a separate in-memory OHLCV copy for splits, bonus issues, and dividends. The raw file stays unchanged and adjustment details are recorded.
- **Candle research:** run `ma-crossover`, `mean-reversion`, and `tsmom` with signals formed on completed candles and fills at the next candle open. Fees, slippage, integer-share sizing, and end-of-data liquidation are recorded.
- **Comparisons and replay:** compare the three candle baselines, run a historical paper replay, or run an exploratory order-book replay on an explicitly supplied file.
- **Reports and registry:** write deterministic JSON and HTML reports. Backtests and replays include a canonical experiment manifest and append a hash-chained entry to SQLite.
- **Rust matching engine:** price/time matching, market sweeps, and fill-or-kill preflight have a focused property/golden verification suite.

## Repository map

```text
hft-strategies/
  research_cli.py                 EXCHEQUER CLI entry point
  research_platform/core.py       OHLCV loading, candle strategies, reports
  research_platform/orderbook.py  Explicit-file order-book replay
  research_platform/registry.py   Canonical manifests and SQLite hash chain
  research_platform/test_offline.py
hft-matching-engine/
  src/order_book/mod.rs           Rust order book and matching logic
  tests/verification_suite.rs      Golden and property-based checks
hft-simulation/                   Stochastic market simulation examples
hft-dashboard/                    Older FastAPI monitoring dashboard
docs/                             Research notes and strategy blueprints
```

## Setup

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install numpy pandas pyarrow
```

`pyarrow` is only needed for Parquet files. CSV workflows use the Python standard library and pandas. The repository-wide `requirements.txt` includes optional machine-learning, simulation, and dashboard dependencies; it is not required for the basic research CLI.

## CLI examples

On Windows, `market` opens the interactive text-mode EXCHEQUER terminal from any current directory after `setup.ps1` registers the PowerShell command. The live screen refreshes local research status and responds to keyboard controls for Dashboard, Register, Login, About, and History. Use `market --help` for the terminal command guide.

```powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py quote RELIANCE
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py import .\data\RELIANCE.csv --symbol RELIANCE --out .\data\RELIANCE.parquet
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.parquet --symbol RELIANCE
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.parquet --symbol RELIANCE --strategy ma-crossover --params '{"fast":10,"slow":30}'
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}' --corporate-actions .\data\RELIANCE_actions.csv
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.parquet --symbol RELIANCE
python .\hft-strategies\research_cli.py paper-replay .\data\RELIANCE.parquet --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py orderbook-replay .\data\depth.csv --symbol RELIANCE --provenance unknown
python .\hft-strategies\research_cli.py registry list
python .\hft-strategies\research_cli.py registry verify
```

Run commands accept `--out-dir` and `--registry`. By default, reports and `registry.sqlite3` are written under `research_runs/`. When using a custom output directory, point registry commands to its database:

```powershell
python .\hft-strategies\research_cli.py registry list --path .\research_runs\registry.sqlite3
python .\hft-strategies\research_cli.py registry verify --path .\research_runs\registry.sqlite3
```

The registry manifest hashes the strategy implementation, raw input bytes, parameters, date range, runtime, costs, data findings, corporate-action inputs, and assumptions. `verify` checks the hash chain and checks recorded report, data, action, and calendar files when they remain at their recorded paths. The local SQLite ledger is an integrity aid, not an externally anchored or tamper-proof audit service.

The bundled daily NSE Capital Market calendar covers 2024–2026. Other years are marked unverified; provide a reviewed JSON calendar with `--calendar PATH` to extend coverage. `validate` prints findings, the raw-file SHA-256, and a review-context SHA-256 that covers the data, calendar, corporate-action file, detector settings, and findings. To proceed with flagged data, rerun with `--approve-data-hash <DATA_SHA256> --approve-validation-hash <REVIEW_CONTEXT_SHA256> --approval-note "..."`; the approval and findings become part of the report and experiment manifest. The robust detector is a review aid, not a news-aware or multivariate intrusion detector.

Corporate-action CSV fields are `symbol,ex_date,type,value`. `split` and `bonus` values mean new shares per old share; `dividend` is cash per share. A share-ratio event divides prior OHLC by the ratio and multiplies prior volume. A dividend scales prior OHLC by `(prior close - dividend) / prior close`. Adjustments run on a copy; the raw file is untouched.

## Data and result interpretation

Daily candle input needs `timestamp`, `open`, `high`, `low`, `close`, and `volume` fields. Import normalizes common date and adjusted-close column aliases. A provenance sidecar is trusted only while its hash matches the data file.

The order-book replay requires an explicit CSV/Parquet input. Generated order-book-shaped examples are synthetic and must remain labeled as such. The replay is exploratory; it does not validate live execution or profitability.

NSE MCP quotes are delayed and informational. They are not strategy inputs for historical runs. History requests are limited to three months per request. The current research workflow does not route broker orders, provide validated live-trading performance, or establish that a strategy has an edge.

Calendar coverage and anomaly thresholds are an initial foundation and need continued review against permitted datasets and future exchange notices.

## Checks

```powershell
python -m unittest discover -s .\hft-strategies -p 'test_offline.py'
```

Rust matching-engine suite:

```powershell
cd .\hft-matching-engine
cargo test --test verification_suite
```

With the repository's PyO3 0.21 dependency and Python 3.14, Cargo may require this compatibility setting for the local test build:

```powershell
$env:PYO3_USE_ABI3_FORWARD_COMPATIBILITY = "1"
cargo test --test verification_suite
```

The Rust suite checks matching and book invariants. It is not a published latency or throughput benchmark.
