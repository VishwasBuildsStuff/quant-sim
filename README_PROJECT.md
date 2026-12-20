# EXCHEQUER: Project Overview

EXCHEQUER is a personal quantitative research workspace for testing trading ideas with visible data and assumptions. It is being developed on Windows, with an interactive PowerShell terminal as the main entry point.

## The problem

A strategy result can be misleading when input data has missing sessions or unusual values, trading costs are ignored, or the evaluation period is chosen after looking at results. If an experiment does not record its inputs and settings, it is hard to repeat or review.

EXCHEQUER brings data checks, historical strategy simulations, comparisons, and saved experiment records into one local workflow. The purpose is to make research easier to inspect, not to recommend trades.

## What works in the current research workflow

1. Fetch up to three months of NSE daily history per request or use a local CSV or Parquet OHLCV file.
2. Validate columns, dates, duplicate rows, expected NSE sessions, price behavior, and volume. Findings can require a deliberate review before a run.
3. Run built-in candle baselines, import a trusted local Python strategy, or build long/flat rules with supported indicators. Signals use completed candles and are filled at the next candle open. Fees and slippage are recorded.
4. Compare strategies with buy-and-hold. A chronological split can produce separate in-sample and out-of-sample reports.
5. Save JSON and HTML reports and append experiment manifests to a local hash-linked SQLite registry.
6. Open the local text terminal with market, then use its Research screen to choose a dataset and strategy. The dashboard shows local reports and status.

Corporate-action adjustment is available through an explicit CSV file for split, bonus, and dividend events. It adjusts a copy of the input in memory and records the inputs used.

## What the wider repository contains

The Rust matching engine, stochastic market simulations, legacy ML tooling, trend-intelligence prototype, and optional browser dashboard are separate code areas. Some documents in those folders describe earlier experiments or proposed designs. Their presence does not mean they are integrated, production-ready, or independently validated.

## Boundaries

EXCHEQUER does not currently route orders to a broker or establish live profitability. NSE quotes are delayed and informational, not historical strategy inputs. Synthetic order-book data cannot demonstrate executable returns. Calendar coverage and anomaly checks have limits and require ongoing review.

## Direction

The project is prioritizing trustworthy, repeatable research: strengthen data and execution verification, improve chronological and cost-sensitivity evaluation, and make experiment records easier to review. Broader live data and broker integrations would require separate design, testing, and operational controls.

## Start

Run powershell -ExecutionPolicy Bypass -File .\setup.ps1, open a new PowerShell window, and type market. See [README_TECHNICAL.md](README_TECHNICAL.md) for commands and dependencies.
