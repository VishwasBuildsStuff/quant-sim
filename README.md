<div align="center">

# ⚡ EXCHEQUER

### A research terminal for testing trading ideas with clearer evidence.

**Inspect the data. Model the costs. Compare the results. Keep the assumptions.**

[Get started](#get-started) · [How it works](#the-research-loop) · [Project overview](README_PROJECT.md) · [Technical guide](README_TECHNICAL.md)

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Rust](https://img.shields.io/badge/Rust-matching%20engine-000000?logo=rust&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-2ea44f.svg)

</div>

---

## Why EXCHEQUER?

A backtest can look convincing while relying on incomplete data, ignoring trading costs, or being tuned to the same period used to judge it. EXCHEQUER brings data checks, historical strategy experiments, and run records into one local workflow so you can inspect what produced a result.

> **The goal is better research decisions. A backtest is an experiment, not a promise of future returns.**

## See the terminal

The Windows text interface is the main way to explore local research runs and start the guided research workflow.

![EXCHEQUER terminal dashboard](docs/images/exchequer-terminal.png)

## What you can do

| Research step | EXCHEQUER |
| --- | --- |
| Bring in history | Fetch up to three months of NSE daily history per request, or use local CSV and Parquet OHLCV files |
| Check your inputs | Review missing NSE sessions, duplicate or invalid data, and unusual price or volume observations |
| Test a baseline | Run moving-average crossover, mean-reversion, or time-series momentum on daily candles |
| Compare results | Compare against buy-and-hold and optionally split the timeline into in-sample and out-of-sample periods |
| Review assumptions | Record fees, slippage, data hashes, review notes, strategy settings, and run dates |
| Keep a record | Save JSON and HTML reports and verify the local hash-linked experiment registry |

Signals use completed candles and are filled at the next candle open. Findings that need review pause a run until you inspect them and supply the matching data and validation hashes with a note.

## 🔁 The research loop

~~~mermaid
flowchart LR
    A[Fetch or choose history] --> B[Validate sessions and values]
    B --> C{Review findings?}
    C -->|Yes| D[Inspect and record review]
    C -->|No| E[Run or compare strategies]
    D --> E
    E --> F[Save reports and experiment record]
    F --> G[Review assumptions and results]
~~~

## 🚀 Get started

On Windows, from the project folder:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window and launch the terminal from any directory:

~~~powershell
market
~~~

Use the interactive Research screen, or call the research CLI directly:

To test your own idea, open the terminal Research screen and press I to import a trusted Python strategy or N to build entry and exit rules from a supported indicator. Run strategy template --out .\my_strategy.py to generate a Python starter file. See the [custom strategy guide](hft-strategies/RESEARCH_CLI.md#add-your-own-strategy) for the signal contract.

~~~powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.csv --symbol RELIANCE --split-date 2026-10-01
~~~

Review validation findings before running a strategy. If review is required, use the exact hashes printed by validate and provide an explanation with the approval note. Reports are written under research_runs/ by default.

## Built for research, with clear boundaries

- NSE MCP quotes are delayed and informational. They are separate from historical strategy inputs.
- Daily history requests are limited to three months at a time.
- Order-book replay requires an explicit local file. Synthetic or unverified data is labeled as exploratory.
- The local terminal does not connect to an exchange or route broker orders.
- The calendar and anomaly checks are review aids and need ongoing maintenance.
- Strategy results do not establish an edge or guarantee future performance.

## Explore the project

- [What EXCHEQUER is trying to solve](README_PROJECT.md)
- [Setup, architecture, commands, and assumptions](README_TECHNICAL.md)
- [Full research CLI guide](hft-strategies/RESEARCH_CLI.md)
- [Local NSE research note](docs/LOCAL_NSE_RESEARCH_PAPER.md)
- [Development roadmap](WHATS_NEXT.md)
- [Rust matching-engine verification](hft-matching-engine/tests/verification_suite.rs)
- [Optional browser dashboard](hft-dashboard/README.md)

---

<div align="center">

**EXCHEQUER · Quantitative research and simulation**

</div>
