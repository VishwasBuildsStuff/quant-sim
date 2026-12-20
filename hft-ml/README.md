# HFT ML Experiments

This directory contains a separate machine-learning and trading prototype. It is not the active EXCHEQUER research CLI, and its models or execution wrappers should not be treated as verified live trading features.

## Contents

The code includes data loading and feature preparation, model training, ensemble experiments, backtests, portfolio helpers, and older terminal interfaces. Availability and compatibility vary by script. Review the code and its data requirements before running a component.

## Relationship to EXCHEQUER

The current supported local research path is hft-strategies/research_cli.py, with the Windows text interface provided by hft-dashboard/terminal_app.py. The hft-ml scripts are independent experiments.

## Safety and interpretation

Model predictions and historical results do not establish future returns. Do not use a script to submit real orders. Keep credentials out of the repository and verify every data source and execution setting. See [the main project overview](../README_PROJECT.md).
