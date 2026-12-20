# EXCHEQUER Local NSE Research CLI

The research CLI validates local OHLCV data, runs baseline candle simulations, compares results, and records reports. It does not route orders. NSE MCP is used for delayed informational quotes and daily history retrieval. History requests are limited to three months each.

## Commands

Run from the repository root:

~~~powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py quote RELIANCE
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py import .\data\RELIANCE.csv --symbol RELIANCE --out .\data\RELIANCE.parquet
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.csv --symbol RELIANCE --split-date 2026-10-01
python .\hft-strategies\research_cli.py paper-replay .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py orderbook-replay .\data\depth.csv --symbol RELIANCE --provenance unknown
python .\hft-strategies\research_cli.py registry list
python .\hft-strategies\research_cli.py registry verify
~~~

The market research terminal screen provides a guided route through local dataset selection and validation.

## Validation and review

Daily candles require timestamp, open, high, low, close, and volume. Validation checks source structure, dates, duplicates, expected NSE sessions, and rolling price/volume anomalies. It prints a source data hash and a review-context hash. If review is required, inspect the findings and supply both current hashes and a non-empty note:

~~~powershell
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}' --approve-data-hash DATA_SHA256 --approve-validation-hash REVIEW_CONTEXT_SHA256 --approval-note "Describe the review"
~~~

Do not include angle brackets around placeholder values in PowerShell. The bundled NSE calendar covers 2024–2026. Validation is a review aid, not proof that data is complete or correct.

## Strategy and execution assumptions

Candle strategies are ma-crossover, mean-reversion, and tsmom. Signals use completed bars and fill at the following bar open. Fees, slippage, position sizing, and end-of-data liquidation are included in the run record. compare --split-date uses observations through the date as in-sample and later observations as out-of-sample. Each period starts with fresh capital and the strategy warm-up restarts.

Corporate actions can be provided as CSV fields symbol,ex_date,type,value. Supported event types are split, bonus, and dividend. Adjustments are applied to a separate in-memory copy, and raw input is preserved.

Order-book replay requires explicit CSV/Parquet input. Synthetic or unknown provenance must be labeled accordingly. It is exploratory and does not establish real executable returns.

## Reports and registry

JSON and HTML reports are saved under research_runs/ by default. Backtest and replay runs append manifests to research_runs/registry.sqlite3. registry verify checks the local hash chain and referenced files when available. This ledger is not externally anchored.

NSE quote data is delayed and informational. None of the commands demonstrates live profitability or sends real broker orders.

## Offline checks

~~~powershell
python -m unittest discover -s .\hft-strategies -p 'test_offline.py'
~~~
