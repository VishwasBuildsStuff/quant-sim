# HFT Trend Intelligence Guide

This guide describes the experimental components in this directory. The prototype collects selected web, social, news, retail, and public-data signals and applies simple sentiment or trend analysis. Source coverage and access depend on external providers and may require credentials or change over time.

Treat output as exploratory. It can contain sampling bias, missing observations, stale records, provider errors, or noisy sentiment. It is not a trading recommendation and is not connected to the active EXCHEQUER historical strategy workflow.

Start by inspecting the individual scraper and analyzer implementation and its requirements. Do not put API credentials in source control. See [README.md](README.md) for the component boundary.
