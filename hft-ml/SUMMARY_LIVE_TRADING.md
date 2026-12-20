# Notes on Live Data and Trading Experiments

This document describes earlier hft-ml work involving market-data adapters and execution stubs. It is a record of prototype direction, not confirmation of a supported live-trading service.

Inspect each adapter for its current provider, authentication, delay, rate limits, and failure behavior before use. Never assume a module named live or execution is connected to an exchange or broker. The repository's primary EXCHEQUER workflow uses local historical data for strategy runs and does not route broker orders.

For reliable current scope, see [README_PROJECT.md](../README_PROJECT.md) and [README_TECHNICAL.md](../README_TECHNICAL.md).
