# A Local-First NSE Research and Replay Platform

**Project research note · Version 2 · 19 December 2026**

## Abstract

EXCHEQUER is a personal Windows-first environment for testing Indian equity strategies with inspectable data and execution assumptions. Its active workflow imports local OHLCV data or requests NSE daily history, validates the input, runs baseline candle simulations, and records reports and experiment provenance. NSE MCP provides delayed quote display and daily history, not tick-by-tick or order-book history. Order-book replay is separate and remains exploratory unless genuine depth data with documented provenance is supplied. The software is a research tool. It does not route broker orders or establish that a strategy is profitable.

**Keywords:** quantitative research, backtesting, NSE, data provenance, market replay, synthetic data

## 1. Project objective

The repository has a broader HFT simulation ambition with a Rust matching engine, Python market and agent simulation, analytics, and dashboard code. Those components have different levels of integration and verification. The active research workflow favors transparent assumptions and repeatability over claims of institutional execution performance.

## 2. Data and system design

The command-line application supports delayed quote lookup, history retrieval, local CSV/Parquet import, candle backtests, strategy comparison, historical paper replay, and a distinct order-book replay path. Daily NSE history requests are limited to three months each. Quote display is separate from historical strategy inputs.

Candle inputs are checked for required fields, invalid prices, duplicate timestamps, expected exchange sessions, and unusual price or volume behavior. A candle signal is formed after its close and can fill at the next candle open. Fees and slippage are configurable. Runs save JSON and HTML reports with provenance, assumptions, fills, equity, and drawdown. A local SQLite registry records experiment manifests and a hash chain.

Corporate actions can be provided explicitly. Adjustments are applied to a copy of the input and recorded. They do not alter the original file.

## 3. Strategy families

The daily-bar baselines are a moving-average crossover, a long-only mean-reversion rule, and a simple lookback time-series momentum rule. These are reference implementations for checking the research pipeline, not optimized trading recommendations. The TSMOM implementation is not a replication of the published diversified-futures methodology. Research about that methodology does not establish an edge for these rules on individual NSE equities. [Moskowitz, Ooi and Pedersen (2012)](https://www.sciencedirect.com/science/article/pii/S0304405X11002613)

LES, VTDL, and RCP are separate order-book replay strategies. The repository's download_real_data.py expands Yahoo candles into an invented intra-candle price path and generates spreads and depth sizes. Those generated fields are synthetic, not observed order-book data. Replay results are exploratory.

## 4. Research protocol and evidence

The offline research tests cover data handling, mocked NSE MCP responses, next-bar fills, fees, end-of-data behavior, repeatability, and synthetic-depth labeling. Passing software checks establishes behavior for tested cases only. It does not establish an empirical return edge or live execution capability.

A credible future study should use longer corporate-action-aware history, record tested parameter sets, preserve untouched evaluation periods, report cost sensitivity, and test across symbols and market regimes. Repeatedly searching strategies on the same sample can produce false discoveries. [Bailey et al. (2014)](https://doi.org/10.1090/noti1105)

Order-book claims require genuine timestamped market-depth observations with documented collection and survivorship. Until then, replay results are useful for software experiments, not evidence of executable profitability.

## 5. Conclusion

The next research priority is a trustworthy experiment record: improve historical coverage, corporate-action review, out-of-sample evaluation, and validation of execution assumptions. Keep observed candles, delayed quotes, and synthetic order-book experiments clearly distinct.

## References

1. National Stock Exchange of India. [NSE Market Data MCP: tools, delays, and usage notes](https://www.nseindia.com/nse-mcp).
2. Moskowitz, T. J., Ooi, Y. H., and Pedersen, L. H. (2012). [Time series momentum](https://www.sciencedirect.com/science/article/pii/S0304405X11002613). Journal of Financial Economics, 104(2), 228–250.
3. Bailey, D. H., Borwein, J. M., López de Prado, M., and Zhu, Q. J. (2014). [Pseudo-mathematics and financial charlatanism: The effects of backtest overfitting on out-of-sample performance](https://doi.org/10.1090/noti1105). Notices of the American Mathematical Society, 61(5), 458–471.
