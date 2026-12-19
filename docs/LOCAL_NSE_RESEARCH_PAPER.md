# A Local-First NSE Research and Replay Platform

**Project research note · Version 1 · 15 December 2026**

## Abstract

This project is a personal, Windows-first environment for testing Indian equity strategies with inspectable data and execution assumptions. Its first release narrows the repository’s broader high-frequency trading simulation ambition to a practical research loop: import or fetch daily OHLCV data, run reproducible historical simulations, inspect costs and drawdowns, and separately replay order-book-shaped files. NSE’s public MCP service can provide daily history and delayed quote display, but it has no tick-by-tick or order-book history. Therefore, candle strategies use historical bars, while order-book strategy results remain exploratory unless genuine depth data is supplied. The software is a research tool; it does not route orders or establish that any strategy is profitable.

**Keywords:** quantitative research, backtesting, NSE, data provenance, market replay, synthetic data

## 1. Project objective

The repository describes a wider HFT simulation platform with a Rust matching engine, Python market and agent simulation, risk and compliance modules, analytics, and a dashboard. Those components express the project’s longer-term direction; the README itself marks performance targets as unbenchmarked and components as not independently validated. The current V1 creates a narrower, testable research workflow for one user on a Windows machine. It favors transparent assumptions and repeatability over claims of institutional execution performance.

## 2. Data and system design

The command-line application provides quote lookup, history retrieval, local CSV/Parquet import, candle backtests, strategy comparison, historical paper replay, and a distinct order-book replay path. NSE’s `get_stock_history` returns daily OHLCV for up to three months per request. The NSE MCP page describes intraday data as delayed by one to three minutes, says it has no tick-by-tick or order-book data, and limits the service to informational and learning purposes. Accordingly, quote display is separate from the inputs used by a strategy run. [NSE MCP data and usage notes](https://www.nseindia.com/nse-mcp)

Every candle input is checked for required fields, invalid prices, duplicate timestamps, and large timestamp gaps. A candle signal is formed after its close and can fill only at the next candle’s open; fees and slippage are configurable. Open positions are liquidated at the last close with adverse slippage and recorded as end-of-data exits. Run outputs contain a JSON record and readable HTML report with provenance, assumptions, fills, equity, and drawdown. Hash-linked provenance sidecars distinguish imported files from fetched NSE history and are downgraded if the input file changes.

## 3. Strategy families

The daily-bar baselines are a moving-average crossover, a long-only Bollinger-style mean-reversion rule, and a simple lookback time-series momentum rule. These are reference implementations for checking the research pipeline, not optimized trading recommendations. The V1 TSMOM code is a simple lookback-return rule, not a replication of the published TSMOM portfolio methodology. The academic study documents time-series momentum across 58 liquid futures markets; that finding does not establish an edge for these rules on individual NSE equities. [Moskowitz, Ooi & Pedersen (2012)](https://www.sciencedirect.com/science/article/pii/S0304405X11002613)

LES, VTDL, and RCP run only on an explicitly supplied local order-book-shaped file. The repository’s `download_real_data.py` expands Yahoo candles into an invented intra-candle price path and generates spreads and depth sizes. Its legacy `real_data` label does not make those fields observed order-book data. The V1 reports classify this path as synthetic and exploratory; prior RCP results are not validated performance. No synthetic input is silently substituted when a file is absent.

## 4. Research protocol and evidence

The implementation was checked locally with CSV/Parquet fixtures, mocked NSE MCP responses, next-bar fill assertions, fee and end-of-data checks, repeatability checks, and synthetic-depth labeling. A smoke run processed the repository’s 31,500-row SBIN order-book-shaped file and generated an RCP replay report. That confirms software execution and provenance labeling only; it is not an empirical finding about returns. The offline suite contains 12 checks. Separately, a user-run market-hours quote check showed NSE market timestamps advancing from 09:20 to 10:08 IST, with reported data ages under two minutes. This confirms delayed quote display for that session, not a trading edge or execution capability. History uses NSE’s separate `nse-bhavcopy` endpoint and still needs a live smoke check.

Any strategy result should be treated as a hypothesis. A credible next study should use a longer, corporate-action-aware history; record the tested parameter sets; separate development and untouched evaluation periods; report cost sensitivity; and test across symbols and market regimes. NSE notes that its historical prices are not adjusted for splits or bonus issues, so those events must be handled before interpreting long-period returns. Repeatedly searching strategies on the same sample can produce false discoveries, a known backtest-overfitting problem. [Bailey et al. (2014)](https://doi.org/10.1090/noti1105)

Order-book claims require genuine timestamped market-depth observations with documented collection and survivorship. Until then, replay results are useful for software experiments, not evidence of executable profitability. V1 uses no broker credentials, paid feed, remote authentication service, or live order routing.

## 5. Conclusion

The project’s next step is to build a trustworthy research record before expanding toward live execution: better historical coverage, corporate-action handling, out-of-sample evaluation, and genuine depth data. Its strongest V1 contribution is the boundary it enforces between observed candles, delayed quotes, and synthetic order-book-shaped experiments. That boundary makes results easier to reproduce and harder to overstate.

## References

1. National Stock Exchange of India. [NSE Market Data MCP: tools, delays, and usage notes](https://www.nseindia.com/nse-mcp).
2. Moskowitz, T. J., Ooi, Y. H., & Pedersen, L. H. (2012). [Time series momentum](https://www.sciencedirect.com/science/article/pii/S0304405X11002613). *Journal of Financial Economics*, 104(2), 228–250.
3. Bailey, D. H., Borwein, J. M., López de Prado, M., & Zhu, Q. J. (2014). [Pseudo-mathematics and financial charlatanism: The effects of backtest overfitting on out-of-sample performance](https://doi.org/10.1090/noti1105). *Notices of the American Mathematical Society*, 61(5), 458–471.
