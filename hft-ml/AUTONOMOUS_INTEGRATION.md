# HFT ML Integration Notes

This document records an intended connection between older ML components and terminal code. It should not be read as proof that a complete autonomous system is integrated.

The active EXCHEQUER terminal is in hft-dashboard and its research workflow invokes hft-strategies/research_cli.py. The hft-ml models and older terminals remain separate experiments with their own dependencies and data assumptions.

Any future integration should specify data provenance, model versioning, paper-only behavior, risk limits, failure handling, and verification before it is described as operational.
