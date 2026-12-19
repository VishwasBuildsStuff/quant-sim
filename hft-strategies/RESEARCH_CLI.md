# Local NSE research CLI

V1 runs on your Windows machine and does not need Kite, paid feeds, a hosted auth service, or order routing. It uses NSE MCP only for informational delayed quote display and daily history fetches. Strategy runs use local historical OHLCV files. Order-book-shaped replays require a local CSV/Parquet file and are kept separate.

NSE quote lookup uses the `cm-market` service; daily history uses NSE's separate `nse-bhavcopy` service.

## Commands

Run from the repository root:

```powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py quote RELIANCE
python .\hft-strategies\research_cli.py quote RELIANCE --poll 60
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py import .\data\RELIANCE.csv --symbol RELIANCE --out .\data\RELIANCE.parquet
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.parquet --symbol RELIANCE
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.parquet --symbol RELIANCE --strategy ma-crossover --params '{"fast":10,"slow":30}'
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.parquet --symbol RELIANCE
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.parquet --symbol RELIANCE --split-date 2026-10-01
python .\hft-strategies\research_cli.py paper-replay .\data\RELIANCE.parquet --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py orderbook-replay .\hft-strategies\data\SBIN_real.parquet --symbol SBIN --provenance synthetic
python .\hft-strategies\research_cli.py registry list
python .\hft-strategies\research_cli.py registry verify
```

Daily candle files require timestamp, open, high, low, close, and volume columns. Candle signals are computed after a candle closes and fill at the next candle open. Costs, integer-share sizing, gaps, duplicates, and end-of-data liquidation are recorded. Strategy names are `ma-crossover`, `mean-reversion`, and `tsmom`; defaults are intentionally simple baselines, not investment advice or evidence of an edge.

Before candle backtests, EXCHEQUER checks session dates against the bundled NSE Capital Market calendar and checks rolling price returns and volume with a median/MAD detector. A dataset with missing expected sessions, rows on closed dates, unverified calendar years, duplicate timestamps, suspicious price/volume values, or a mismatched provenance sidecar is marked for review. `validate` prints findings, the source data hash, and a review-context hash. A flagged run is blocked unless those exact hashes and a review note are supplied:

```powershell
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}' --approve-data-hash <DATA_SHA256> --approve-validation-hash <REVIEW_CONTEXT_SHA256> --approval-note "Reviewed findings against source records"
```

The bundled daily calendar covers 2024–2026 and records its own hash in each validation result. For another year or a corrected exchange notice, provide `--calendar PATH` with a JSON calendar containing `calendar_id`, `coverage_years`, `closed_dates`, `special_sessions`, and `half_days`. A custom calendar extends the bundled years; use `replace_years` to replace a bundled year. Keep the calendar source and review history with the research data.

Corporate actions are optional and supplied as CSV with columns `symbol,ex_date,type,value`. Supported types are `split`, `bonus`, and `dividend`; split/bonus `value` is new shares per old share, while dividend `value` is cash per share. EXCHEQUER backward-adjusts a separate in-memory OHLCV frame, scales prior volume for share-ratio events, and leaves the raw input unchanged. The action file hash, factors, method, and source hash are recorded with the run:

```powershell
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}' --corporate-actions .\data\RELIANCE_actions.csv
```

The public stock history tool accepts up to three months per request. For longer studies, import additional dated CSV/Parquet history from a source you are permitted to use; each run records its actual provenance.

`compare --split-date YYYY-MM-DD` writes separate in-sample (on or before the date) and out-of-sample (after the date) reports for buy-and-hold and each baseline strategy. Each period starts with fresh capital and positions. Indicators are calculated only from that period's rows, so strategy lookback windows warm up again at the start of the out-of-sample period. The validation review covers the full input dataset; report provenance records each evaluated period and its row count.

Order-book replay supports LES, VTDL, and RCP. The repository's `download_real_data.py` constructs an invented intra-candle path, spread, and depth from Yahoo candles. Its output is synthetic order-book-shaped data even though older rows say `real_data`; reports classify it as synthetic and label results exploratory. The CLI never generates substitute data when a file is missing. Unknown user files remain labeled unverified unless explicitly declared recorded.

Reports are deterministic JSON and HTML files under `research_runs/` by default. Each backtest or replay run also appends a canonical experiment manifest to `research_runs/registry.sqlite3`. The manifest identifies the strategy code, parameters, raw input hash, date range, costs, runtime, and assumptions; the SQLite ledger chains entries with SHA-256 hashes and blocks updates and deletes. Use `registry verify` to check the chain and the recorded report and source files. Set `--registry PATH` on a run command to use another ledger.

Quote polling has a 60-second minimum. The NSE public MCP feed is delayed and informational; its quotes are not inputs to historical strategy runs. Install the repository's existing dependencies (`pandas`, `numpy`, `pyarrow`) before using Parquet or running validation.

## Offline validation

```powershell
python -m unittest discover -s .\hft-strategies -p 'test_offline.py'
```
