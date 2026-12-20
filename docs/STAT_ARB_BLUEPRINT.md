> **Status and scope:** This is a strategy design proposal, not a feature claim or validated result. Its US-equity, order-book, and latency assumptions do not describe the current EXCHEQUER NSE daily-candle workflow. The repository has an exploratory order-book replay path, but it requires explicit local input and does not establish live execution or profitability.
# Statistical Arbitrage (Pairs/Basket Mean Reversion) — Production Blueprint
**Author:** Senior Quant Developer, HFT Statistical Arbitrage  
**Target:** US Equities, L3 tick-by-tick, ~150ms RTT, event-driven  
**Date:** 2026-05-27

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Spread Modeling: Kalman Filter](#2-spread-modeling-kalman-filter)
3. [Regime Detection & Signal Generation](#3-regime-detection--signal-generation)
4. [Cross-Leg Execution Scheduler](#4-cross-leg-execution-scheduler)
5. [Risk: Correlation Breakdown, Margin, Borrow Costs](#5-risk-correlation-breakdown-margin-borrow-costs)
6. [Event-Driven Multi-Asset Integration](#6-event-driven-multi-asset-integration)
7. [Backtest Configuration](#7-backtest-configuration)
8. [Walk-Forward & Regime Detection Pipeline](#8-walk-forward--regime-detection-pipeline)
9. [Deployment Roadmap](#9-deployment-roadmap)
10. [Live Expectations & Correlation Decay Prevention](#10-live-expectations--correlation-decay-prevention)

---

## 1. Architecture Overview

### 1.1 Why Kalman Filter Over OLS

Static OLS cointegration (Engle-Granger, Johansen) assumes a **constant hedge ratio** over the estimation window. In real markets:

- Hedge ratios drift intraday as institutional flow shifts
- Sector rotation changes pair relationships within hours
- Earnings/events cause structural breaks

A **Kalman filter** estimates a time-varying hedge ratio β_t that adapts to new observations without refitting the entire window. This gives:

- Faster adaptation to regime changes
- Uncertainty estimates (state covariance) that feed directly into position sizing
- Recursive O(1) update per tick — no matrix inversion on each event

### 1.2 System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     MULTI-ASSET EVENT BUS                       │
│  AAPL ticks ──┐                                                 │
│  MSFT ticks ──┼──► EventQueue ──► BookRouter ──► per-symbol     │
│  NVDA ticks ──┘                        L3OrderBook[]            │
│                                                                 │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────────────┐    ┌──────────────────┐                  │
│  │  Pair Registry    │    │  Kalman Filter    │                  │
│  │  (correlation     │◄───│  (per-pair)       │                  │
│  │   matrix)         │    │  state: β_t, P_t  │                  │
│  └────────┬─────────┘    └────────┬─────────┘                  │
│           │                       │                             │
│           ▼                       ▼                             │
│  ┌─────────────────────────────────────────┐                    │
│  │         Signal Generator                 │                    │
│  │  Z_t = S_t / σ_t    (spread z-score)    │                    │
│  │  Regime filters: vol, liq, earnings     │                    │
│  │  Correlation integrity check            │                    │
│  └──────────────────┬──────────────────────┘                    │
│                     │                                           │
│                     ▼                                           │
│  ┌─────────────────────────────────────────┐                    │
│  │       Cross-Leg Execution Scheduler      │                    │
│  │  Leg A order  │  Leg B order             │                    │
│  │  SLICE / TWAP │  SLICE / TWAP            │                    │
│  │  ┌─────────┐  │  ┌─────────┐             │                    │
│  │  │Fill wait│──┼──│Timeout  │             │                    │
│  │  │  10ms   │  │  │cancel B │             │                    │
│  │  └─────────┘  │  └─────────┘             │                    │
│  └──────────────────┬──────────────────────┘                    │
│                     │                                           │
├─────────────────────┼───────────────────────────────────────────┤
│                     ▼                                           │
│  ┌─────────────────────────────────────────┐                    │
│  │          Risk Controller                 │                    │
│  │  - Correlation breakdown monitor         │                    │
│  │  - Margin (Reg T / Portfolio Margin)     │                    │
│  │  - Borrow cost accrual (hard-to-borrow)  │                    │
│  │  - Max pair exposure / sector limits     │                    │
│  │  - Kill switch on correlation decay      │                    │
│  └──────────────────┬──────────────────────┘                    │
│                     │                                           │
│                     ▼                                           │
│  ┌─────────────────────────────────────────┐                    │
│  │        P&L / Position Tracker            │                    │
│  │  - Real-time leg-level P&L               │                    │
│  │  - Pair spread P&L (combined)            │                    │
│  │  - Borrow cost accrual timer             │                    │
│  │  - Unrealized vs realized breakdown      │                    │
│  └─────────────────────────────────────────┘                    │
└─────────────────────────────────────────────────────────────────┘
```

### 1.3 Multi-Asset Event Routing

The core challenge: two symbols produce independent tick streams. The spread S_t = P_A,t - β_t * P_B,t can only be evaluated when BOTH books have been updated.

**Solution:** A synchronization barrier using a sequence-numbered event bus.

```
        ┌──────────┐          ┌──────────┐
        │ AAPL Ticks│          │ MSFT Ticks│
        └─────┬─────┘          └─────┬─────┘
              │                      │
              ▼                      ▼
        ┌──────────────────────────────────┐
        │     Global Event Sequencer       │
        │  (monotonic seq_num per tick)    │
        └──────────────┬───────────────────┘
                       │
                       ▼
        ┌──────────────────────────────────┐
        │     PairSyncGate                 │
        │                                  │
        │  For pair (AAPL, MSFT):          │
        │    last_seq[AAPL] = 1042         │
        │    last_seq[MSFT] = 871          │
        │    → AAPL is ahead, buffer it    │
        │    → MSFT tick arrives (872)     │
        │    → Release: evaluate spread    │
        └──────────────────────────────────┘
```

The **PairSyncGate** ensures the spread is computed on the most recent price for BOTH legs, using the minimum of the two latest sequence numbers as the evaluation point. This prevents look-ahead bias (computing S_t using a future price of one leg).

---

## 2. Spread Modeling: Kalman Filter

### 2.1 State-Space Model

**State equation** (hedge ratio evolves as random walk):
```
β_t = β_{t-1} + η_t,    η_t ~ N(0, Q)
```

**Observation equation** (spread = price difference at hedge ratio):
```
P_A,t = β_t * P_B,t + ε_t,    ε_t ~ N(0, R)
```

Where:
- `β_t` = hedge ratio (how many shares of B per share of A)
- `Q` = process noise covariance (how fast hedge ratio can change)
- `R` = observation noise variance (idiosyncratic noise)
- `ε_t` = spread at time t

### 2.2 Kalman Filter Implementation (Rust — production path)

```rust
use ndarray::{Array1, Array2};
use ndarray_linalg::Inverse;

/// Kalman Filter for time-varying hedge ratio estimation.
///
/// State: [β]  — single-element state (hedge ratio)
/// Observation: P_A = β * P_B + ε
///
/// The spread is the innovation: spread_t = P_A,t - β_{t|t-1} * P_B,t
#[derive(Debug, Clone)]
pub struct KalmanHedgeRatio {
    // State estimate β_{t|t}
    pub beta: f64,
    // State covariance P_{t|t}
    pub covariance: f64,
    // Process noise Q
    pub q: f64,
    // Observation noise R
    pub r: f64,
    // Spread history for z-score computation
    pub spread_mean: f64,
    pub spread_var: f64,
    pub spread_count: u64,
    // Decay factor for rolling spread statistics (EWMA)
    pub spread_decay: f64,  // e.g. 0.995
    // Warm-up flag
    pub warmed_up: bool,
    pub warmup_observations: usize,
    pub observation_count: usize,
}

impl KalmanHedgeRatio {
    /// Initialize with prior uncertainty.
    ///
    /// `init_beta`: initial hedge ratio guess (e.g. 1.0 or from OLS)
    /// `init_cov`: initial uncertainty (large = "I don't trust my prior")
    /// `q`: process noise (higher = hedge ratio can change faster)
    /// `r`: observation noise (higher = prices are noisier / spread is wider)
    pub fn new(
        init_beta: f64,
        init_cov: f64,
        q: f64,
        r: f64,
        warmup_observations: usize,
    ) -> Self {
        Self {
            beta: init_beta,
            covariance: init_cov,
            q,
            r,
            spread_mean: 0.0,
            spread_var: 1.0, // avoid division by zero
            spread_count: 0,
            spread_decay: 0.995,
            warmed_up: false,
            warmup_observations,
            observation_count: 0,
        }
    }

    /// Process a new pair observation.
    ///
    /// Args:
    ///   price_a: latest mid-price of asset A
    ///   price_b: latest mid-price of asset B
    ///
    /// Returns:
    ///   (spread, z_score) — spread normalized by its rolling std dev
    pub fn update(&mut self, price_a: f64, price_b: f64) -> (f64, f64) {
        self.observation_count += 1;

        // ── Predict step ─────────────────────────────────
        // β_{t|t-1} = β_{t-1|t-1}
        let beta_pred = self.beta;
        // P_{t|t-1} = P_{t-1|t-1} + Q
        let cov_pred = self.covariance + self.q;

        // ── Innovation (spread) ──────────────────────────
        // y_tilde = P_A,t - β_{t|t-1} * P_B,t
        let spread = price_a - beta_pred * price_b;

        // ── Innovation covariance ────────────────────────
        // S = H * P_pred * H^T + R = P_B^2 * cov_pred + R
        let s = price_b * price_b * cov_pred + self.r;

        // ── Kalman gain ──────────────────────────────────
        // K = P_pred * H^T / S = cov_pred * P_B / S
        let kg = if s > 1e-12 {
            cov_pred * price_b / s
        } else {
            0.0
        };

        // ── Update step ──────────────────────────────────
        // β_{t|t} = β_{t|t-1} + K * y_tilde
        self.beta = beta_pred + kg * spread;
        // P_{t|t} = (1 - K * H) * P_{t|t-1}
        self.covariance = (1.0 - kg * price_b) * cov_pred;

        // ── Update rolling spread statistics (EWMA) ──────
        let alpha = 1.0 - self.spread_decay;
        if self.spread_count == 0 {
            self.spread_mean = spread;
            self.spread_var = 1.0; // initialize with unit variance
        } else {
            let delta = spread - self.spread_mean;
            self.spread_mean += alpha * delta;
            self.spread_var = (1.0 - alpha) * self.spread_var
                            + alpha * delta * delta;
        }
        self.spread_count += 1;

        // ── Warm-up check ────────────────────────────────
        if !self.warmed_up && self.observation_count >= self.warmup_observations {
            self.warmed_up = true;
        }

        // ── Z-score ──────────────────────────────────────
        let spread_std = self.spread_var.sqrt().max(1e-8);
        let z_score = if self.warmed_up {
            (spread - self.spread_mean) / spread_std
        } else {
            0.0
        };

        (spread, z_score)
    }

    /// Kalman-smoothing-based half-life estimate of the spread.
    ///
    /// Estimates mean-reversion speed by regressing ΔS_t on S_{t-1}.
    /// Half-life = -ln(2) / θ where θ is the mean-reversion coefficient.
    pub fn estimate_half_life(&self, spread_history: &[f64]) -> f64 {
        if spread_history.len() < 30 {
            return f64::INFINITY;
        }
        let n = spread_history.len() - 1;
        let mut sum_xy = 0.0;
        let mut sum_xx = 0.0;

        for i in 0..n {
            let delta_s = spread_history[i + 1] - spread_history[i];
            sum_xy += delta_s * spread_history[i];
            sum_xx += spread_history[i] * spread_history[i];
        }

        let theta = if sum_xx.abs() > 1e-12 {
            -sum_xy / sum_xx
        } else {
            0.0
        };

        if theta <= 0.0 {
            f64::INFINITY
        } else {
            f64::ln(2.0) / theta
        }
    }

    /// Get the current model uncertainty.
    /// High covariance → hedge ratio is uncertain → reduce position size.
    pub fn model_confidence(&self) -> f64 {
        if !self.warmed_up {
            return 0.0;
        }
        // Normalize: typical cov after warmup is ~1e-6 to 1e-4
        // Returns 1.0 when very confident, 0.0 when uncertain
        let max_cov = 1e-3;
        1.0 / (1.0 + self.covariance / max_cov)
    }
}
```

### 2.3 Python/NumPy Equivalent (research path)

```python
import numpy as np
from collections import deque
from dataclasses import dataclass

@dataclass
class KalmanPairState:
    beta: float          # hedge ratio estimate
    covariance: float    # state uncertainty P
    q: float             # process noise
    r: float             # observation noise
    spread_mean: float   # EWMA of spread
    spread_var: float    # EWMA of spread variance
    spread_decay: float  # EWMA decay (e.g. 0.995)
    observation_count: int = 0
    warmup_obs: int = 200
    spread_buffer: deque = None  # filled in __post_init__

    def __post_init__(self):
        if self.spread_buffer is None:
            self.spread_buffer = deque(maxlen=1000)

    @property
    def warmed_up(self) -> bool:
        return self.observation_count >= self.warmup_obs

    def update(self, price_a: float, price_b: float) -> tuple:
        """
        Single Kalman filter iteration.
        Returns (spread, z_score, model_confidence).
        """
        self.observation_count += 1

        # ── Predict ───────────────────────────────────────
        beta_pred = self.beta
        cov_pred = self.covariance + self.q

        # ── Innovation ────────────────────────────────────
        spread = price_a - beta_pred * price_b

        # ── Innovation covariance ─────────────────────────
        s = price_b * price_b * cov_pred + self.r
        if s < 1e-12:
            return spread, 0.0, 0.0

        # ── Kalman gain ───────────────────────────────────
        kg = cov_pred * price_b / s

        # ── Update ────────────────────────────────────────
        self.beta = beta_pred + kg * spread
        self.covariance = (1.0 - kg * price_b) * cov_pred

        # ── EWMA spread statistics ────────────────────────
        alpha = 1.0 - self.spread_decay
        delta = spread - self.spread_mean
        self.spread_mean += alpha * delta
        self.spread_var = ((1.0 - alpha) * self.spread_var
                          + alpha * delta * delta)

        self.spread_buffer.append(spread)

        # ── Z-score ───────────────────────────────────────
        spread_std = max(np.sqrt(self.spread_var), 1e-8)
        z_score = ((spread - self.spread_mean) / spread_std
                   if self.warmed_up else 0.0)

        # ── Model confidence ──────────────────────────────
        confidence = 1.0 / (1.0 + self.covariance / 1e-3)

        return spread, z_score, confidence

    def half_life(self) -> float:
        """Estimate mean-reversion half-life from spread buffer."""
        if len(self.spread_buffer) < 30:
            return float('inf')
        spreads = np.array(self.spread_buffer)
        delta_s = np.diff(spreads)
        s_lag = spreads[:-1]

        # OLS: ΔS_t = -θ * S_{t-1} + ε_t
        theta = -np.dot(delta_s, s_lag) / max(np.dot(s_lag, s_lag), 1e-12)
        if theta <= 0:
            return float('inf')
        return np.log(2) / theta


# ─── Multi-Pair Kalman Registry ──────────────────────────────

class PairRegistry:
    """
    Manages Kalman filter states for multiple pairs.

    Also tracks the correlation matrix for basket construction.
    """

    def __init__(self, pairs: list, config: dict):
        self.pairs = pairs  # list of (symbol_a, symbol_b)
        self.states: dict = {}

        # Initialize Kalman states per pair
        for (sym_a, sym_b) in pairs:
            pair_key = f"{sym_a}|{sym_b}"
            self.states[pair_key] = KalmanPairState(
                beta=config.get('init_beta', 1.0),
                covariance=config.get('init_cov', 1e-2),
                q=config.get('process_noise', 1e-6),
                r=config.get('obs_noise', 1e-4),
                spread_decay=config.get('spread_decay', 0.995),
                warmup_obs=config.get('warmup_obs', 200),
            )

        # Correlation matrix (full NxN of all unique symbols)
        self.symbols = list(set(
            s for pair in pairs for s in pair
        ))
        self.n_symbols = len(self.symbols)
        self.corr_matrix = np.eye(self.n_symbols)
        self.price_history: dict = {
            s: deque(maxlen=config.get('corr_window', 500))
            for s in self.symbols
        }

    def update_price(self, symbol: str, mid_price: float):
        self.price_history[symbol].append(mid_price)

    def update_correlation(self):
        """Recompute correlation matrix from rolling price history."""
        min_len = min(len(v) for v in self.price_history.values())
        if min_len < 50:
            return

        returns = {}
        for sym in self.symbols:
            prices = np.array(list(self.price_history[sym])[-min_len:])
            returns[sym] = np.diff(np.log(prices))

        ret_matrix = np.column_stack([returns[s] for s in self.symbols])
        self.corr_matrix = np.corrcoef(ret_matrix.T)

        # Detect broken correlations
        for i, sym_a in enumerate(self.symbols):
            for j, sym_b in enumerate(self.symbols):
                if i >= j:
                    continue
                corr = self.corr_matrix[i, j]
                pair_key = f"{sym_a}|{sym_b}"
                rev_key = f"{sym_b}|{sym_a}"
                if pair_key in self.states:
                    self.states[pair_key]._current_corr = corr
                if rev_key in self.states:
                    self.states[rev_key]._current_corr = corr
```

---

## 3. Regime Detection & Signal Generation

### 3.1 Regime Filters (5 conditions)

The strategy must NOT trade during:

1. **Volatility spike**: Realized vol > 3× trailing median
2. **Earnings window**: ±2 days around earnings (from earnings calendar)
3. **Liquidity drought**: Top-of-book volume < 20% of trailing median
4. **Correlation breakdown**: Rolling 50-bar correlation drops below 0.3 (absolute)
5. **Spread non-stationarity**: Half-life > 500 bars or ADF p-value > 0.10

### 3.2 Signal Generator

```python
from dataclasses import dataclass
from enum import Enum
import time

class PairSignalType(Enum):
    LONG_SPREAD  = 1   # Buy A, Sell B  (spread is too low → expect widening)
    SHORT_SPREAD = -1  # Sell A, Buy B   (spread is too high → expect tightening)
    FLAT = 0

@dataclass
class PairSignal:
    pair_key: str
    signal_type: PairSignalType
    leg_a: str                # symbol
    leg_b: str                # symbol
    hedge_ratio: float        # β_t from Kalman
    spread: float
    z_score: float
    entry_z: float
    exit_z: float
    stop_loss_z: float        # z-score level for emergency exit
    position_size_a: int      # shares (positive = buy, negative = sell)
    position_size_b: int      # shares
    urgency: float            # 0 = passive (post-only), 1 = aggressive (IOC)
    ttl_ms: int               # cancel both legs if not filled within this
    timestamp_ms: int
    model_confidence: float
    half_life_bars: float


class PairSignalGenerator:
    """
    Generates pair trading signals based on Kalman spread z-scores.

    ENTRY:
      - |z| > entry_z AND z * momentum > 0 (aligned)
      - All regime filters pass
      - Model confidence > 0.5
      - Half-life < max_half_life (spread IS mean-reverting)

    EXIT:
      - |z| < exit_z (converged to mean)
      - |z| > stop_loss_z (diverged further — emergency)
      - Time held > max_hold_seconds
      - Correlation drops below breakdown threshold
      - Regime filter trips (vol spike, earnings, liquidity)
    """

    def __init__(self, config: dict):
        # Entry
        self.entry_z        = config.get('entry_z', 2.0)
        self.exit_z         = config.get('exit_z', 0.5)
        self.stop_loss_z    = config.get('stop_loss_z', 4.0)
        self.z_momentum_min = config.get('z_momentum_min', 0.05)

        # Regime
        self.max_half_life  = config.get('max_half_life', 500)   # bars
        self.min_correlation = config.get('min_correlation', 0.30)
        self.vol_spike_mult = config.get('vol_spike_mult', 3.0)
        self.min_liquidity_ratio = config.get('min_liquidity_ratio', 0.20)

        # Timing
        self.max_hold_seconds = config.get('max_hold_seconds', 30)
        self.cooldown_bars    = config.get('cooldown_bars', 10)

        # Sizing
        self.base_capital_per_pair = config.get('base_capital_per_pair', 50_000)
        self.max_position_pct      = config.get('max_position_pct', 0.10)

        # Earnings calendar (offline loaded)
        self.earnings_dates: dict = {}  # symbol -> set of dates

    def evaluate(
        self,
        pair_key: str,
        kalman: KalmanPairState,
        regimes: dict,
        position: dict,
        book_a: dict,
        book_b: dict,
    ) -> PairSignal | None:
        """
        Evaluate signal for a single pair.

        Args:
            kalman: Kalman pair state (contains spread, beta, etc.)
            regimes: per-symbol regime flags
            position: current position state or None
            book_a, book_b: L3 book snapshots for both legs
        """
        now_ms = int(time.time() * 1000)

        # ── Compute current state ─────────────────────────
        mid_a = (book_a['bids'][0][0] + book_a['asks'][0][0]) / 2
        mid_b = (book_b['bids'][0][0] + book_b['asks'][0][0]) / 2
        spread, z_score, confidence = kalman.update(mid_a, mid_b)
        half_life = kalman.half_life()

        # ── EXIT check (if holding a position) ────────────
        if position and position.get('active'):
            exit_signal = self._check_exit(
                z_score, confidence, half_life,
                regimes, position, now_ms, mid_a, mid_b,
            )
            if exit_signal:
                return exit_signal

        # ── ENTRY check (if flat) ─────────────────────────
        if position and position.get('active'):
            return None

        # Condition 1: Z-score threshold
        if abs(z_score) < self.entry_z:
            return None

        # Condition 2: Regime filters
        if not self._regime_ok(regimes, kalman, half_life):
            return None

        # Condition 3: Model confidence
        if confidence < 0.5:
            return None

        # Condition 4: Cooldown
        if position and position.get('last_exit_bar', 0) > 0:
            bars_since = kalman.observation_count - position['last_exit_bar']
            if bars_since < self.cooldown_bars:
                return None

        # ── Determine direction ───────────────────────────
        if z_score > self.entry_z:
            # Spread is too wide → short the spread
            # Sell A (overvalued), Buy B (undervalued)
            signal_type = PairSignalType.SHORT_SPREAD
            size_a = -self._compute_size(kalman, mid_a, confidence)  # sell A
            size_b = int(abs(size_a) * kalman.beta)                   # buy B
        else:
            # Spread is too narrow → long the spread
            signal_type = PairSignalType.LONG_SPREAD
            size_a = self._compute_size(kalman, mid_a, confidence)   # buy A
            size_b = -int(abs(size_a) * kalman.beta)                  # sell B

        # ── Leg order construction ────────────────────────
        sym_a, sym_b = pair_key.split('|')

        return PairSignal(
            pair_key=pair_key,
            signal_type=signal_type,
            leg_a=sym_a,
            leg_b=sym_b,
            hedge_ratio=kalman.beta,
            spread=spread,
            z_score=z_score,
            entry_z=self.entry_z,
            exit_z=self.exit_z,
            stop_loss_z=self.stop_loss_z,
            position_size_a=size_a,
            position_size_b=size_b,
            urgency=0.3 if abs(z_score) < self.entry_z * 1.5 else 0.7,
            ttl_ms=5000,
            timestamp_ms=now_ms,
            model_confidence=confidence,
            half_life_bars=half_life,
        )

    def _check_exit(self, z_score, confidence, half_life,
                    regimes, pos, now_ms, mid_a, mid_b):
        """Check ANY exit condition. Returns signal or None."""

        # Exit 1: Converged to mean
        if abs(z_score) < self.exit_z:
            return self._exit_signal(pos, 'CONVERGED', now_ms)

        # Exit 2: Stop loss — spread widened further
        if abs(z_score) > self.stop_loss_z:
            return self._exit_signal(pos, 'STOP_LOSS', now_ms)

        # Exit 3: Time expiry
        hold_sec = (now_ms - pos['entry_time_ms']) / 1000
        if hold_sec > self.max_hold_seconds:
            return self._exit_signal(pos, 'TIME_EXPIRY', now_ms)

        # Exit 4: Correlation breakdown
        if pos.get('corr_at_entry') and pos.get('current_corr'):
            corr_drop = pos['corr_at_entry'] - pos['current_corr']
            if corr_drop > 0.15:  # correlation dropped 15 points
                return self._exit_signal(pos, 'CORR_BREAKDOWN', now_ms)

        # Exit 5: Regime violation
        if not self._regime_ok(regimes, None, half_life):
            return self._exit_signal(pos, 'REGIME_VIOLATION', now_ms)

        return None

    def _regime_ok(self, regimes, kalman, half_life) -> bool:
        """Check all regime filters."""
        # Volatility spike
        if regimes.get('vol_spike', False):
            return False

        # Earnings window
        if regimes.get('earnings_window', False):
            return False

        # Liquidity drought
        if regimes.get('liquidity_drought', False):
            return False

        # Correlation
        if kalman and hasattr(kalman, '_current_corr'):
            if abs(kalman._current_corr) < self.min_correlation:
                return False

        # Non-stationarity
        if half_life > self.max_half_life:
            return False

        return True

    def _compute_size(self, kalman, price_a, confidence) -> int:
        """Compute position size based on capital, vol, and confidence."""
        capital = self.base_capital_per_pair * confidence
        size = int(capital / price_a * self.max_position_pct)
        # Round to 100-share lots
        return max(100, (size // 100) * 100)

    def _exit_signal(self, pos, reason, now_ms) -> PairSignal:
        return PairSignal(
            pair_key=pos['pair_key'],
            signal_type=PairSignalType.FLAT,
            leg_a=pos['leg_a'],
            leg_b=pos['leg_b'],
            hedge_ratio=pos.get('hedge_ratio', 1.0),
            spread=0.0,
            z_score=0.0,
            entry_z=0.0,
            exit_z=0.0,
            stop_loss_z=0.0,
            position_size_a=-pos['size_a'],  # reverse
            position_size_b=-pos['size_b'],
            urgency=0.95,
            ttl_ms=1000,
            timestamp_ms=now_ms,
            model_confidence=0.0,
            half_life_bars=0.0,
        )
```

---

## 4. Cross-Leg Execution Scheduler

### 4.1 The Core Problem

A pair trade requires filling **two legs** at specific prices. The risks:

| Risk | Consequence | Mitigation |
|---|---|---|
| Leg A fills, Leg B doesn't | Naked directional exposure | Timeout → cancel Leg A or market B |
| Leg A fills at worse price | Hedge ratio skewed | Dynamic β adjustment on partial fills |
| Queue position uncertainty | One leg fills, other stuck | L3 queue depth analysis per leg |
| Slippage asymmetry | P&L leakage on large spreads | Slice into child orders, TWAP |

### 4.2 Execution Scheduler (Python)

```python
import time
from enum import Enum
from dataclasses import dataclass, field
from collections import deque

class LegStatus(Enum):
    PENDING = "pending"
    WORKING = "working"     # order sent, waiting for fill
    PARTIAL  = "partial"    # partially filled
    FILLED   = "filled"
    CANCELLED = "cancelled"
    FAILED    = "failed"

@dataclass
class LegState:
    symbol: str
    side: str              # 'BUY' | 'SELL'
    target_qty: int
    filled_qty: int = 0
    avg_fill_price: float = 0.0
    status: LegStatus = LegStatus.PENDING
    order_id: str = ""
    limit_price: float = 0.0
    slices_sent: int = 0
    slices_filled: int = 0
    entry_time_ms: int = 0
    last_fill_time_ms: int = 0
    slippage_ticks: int = 0

@dataclass
class CrossLegState:
    pair_key: str
    signal: PairSignal
    leg_a: LegState
    leg_b: LegState
    hedge_ratio: float
    entry_z: float
    exit_z: float
    stop_loss_z: float
    status: str = "ARMED"    # ARMED | PARTIAL | EXECUTING | DONE | ABORTED
    fill_deadline_ms: int = 0
    abort_reason: str = ""


class CrossLegScheduler:
    """
    Coordinates execution of both legs of a pair trade.

    Core protocol:
      1. ARM: both legs created, not yet sent
      2. Slice & send both legs simultaneously
      3. Wait for fills (configurable fill window, default 50ms)
      4. On partial: rebalance remaining qty to maintain hedge ratio
      5. On timeout: cancel unfilled leg, market the filled leg to flatten
      6. DONE: both legs filled or pair aborted

    Parameters:
      fill_window_ms: how long to wait for the slower leg
      slice_size_pct: fraction of total order per slice (e.g., 0.25)
      max_slices: maximum number of slices
      abort_if_leg_fails: if True, cancel both when one leg fails
    """

    def __init__(self, config: dict):
        self.fill_window_ms   = config.get('fill_window_ms', 50)
        self.slice_size_pct   = config.get('slice_size_pct', 0.25)
        self.max_slices       = config.get('max_slices', 4)
        self.slice_interval_ms = config.get('slice_interval_ms', 25)
        self.abort_if_leg_fails = config.get('abort_if_leg_fails', True)
        self.max_slippage_bps = config.get('max_slippage_bps', 10.0)

        # Active cross-leg executions
        self.active: dict[str, CrossLegState] = {}

    def arm(self, signal: PairSignal, book_a: dict, book_b: dict) -> CrossLegState:
        """Arm a new cross-leg execution from a pair signal."""
        now_ms = int(time.time() * 1000)

        mid_a = (book_a['bids'][0][0] + book_a['asks'][0][0]) / 2
        mid_b = (book_b['bids'][0][0] + book_b['asks'][0][0]) / 2

        # Determine limit prices based on signal direction
        if signal.signal_type == PairSignalType.LONG_SPREAD:
            # Buy A (use ask-side), Sell B (use bid-side)
            limit_a = book_a['asks'][0][0]   # lift offer
            limit_b = book_b['bids'][0][0]   # hit bid
        else:
            # Sell A (bid), Buy B (ask)
            limit_a = book_a['bids'][0][0]
            limit_b = book_b['asks'][0][0]

        leg_a = LegState(
            symbol=signal.leg_a,
            side='BUY' if signal.position_size_a > 0 else 'SELL',
            target_qty=abs(signal.position_size_a),
            limit_price=limit_a,
            entry_time_ms=now_ms,
        )
        leg_b = LegState(
            symbol=signal.leg_b,
            side='BUY' if signal.position_size_b > 0 else 'SELL',
            target_qty=abs(signal.position_size_b),
            limit_price=limit_b,
            entry_time_ms=now_ms,
        )

        state = CrossLegState(
            pair_key=signal.pair_key,
            signal=signal,
            leg_a=leg_a,
            leg_b=leg_b,
            hedge_ratio=signal.hedge_ratio,
            entry_z=signal.entry_z,
            exit_z=signal.exit_z,
            stop_loss_z=signal.stop_loss_z,
            fill_deadline_ms=now_ms + signal.ttl_ms,
        )

        self.active[signal.pair_key] = state
        return state

    def get_next_slices(self, pair_key: str) -> list[dict]:
        """
        Return next slice orders for both legs.

        Called by the order manager each cycle until pair is done.
        """
        state = self.active.get(pair_key)
        if state is None or state.status in ('DONE', 'ABORTED'):
            return []

        now_ms = int(time.time() * 1000)

        # ── Check deadline ────────────────────────────────
        if now_ms > state.fill_deadline_ms:
            self._abort(state, 'DEADLINE_EXCEEDED')
            return self._flatten_orders(state)

        # ── Check if both legs done ───────────────────────
        if (state.leg_a.status == LegStatus.FILLED and
            state.leg_b.status == LegStatus.FILLED):
            state.status = 'DONE'
            return []

        # ── Check if one leg filled, other didn't ─────────
        if state.leg_a.status == LegStatus.FILLED and state.leg_b.status != LegStatus.FILLED:
            # Leg A done, B lagging. Check if B should be market'd.
            elapsed_b = now_ms - state.leg_b.entry_time_ms
            if elapsed_b > self.fill_window_ms:
                # Time's up: market the remaining B quantity
                return self._market_remaining(state.leg_b)

        if state.leg_b.status == LegStatus.FILLED and state.leg_a.status != LegStatus.FILLED:
            elapsed_a = now_ms - state.leg_a.entry_time_ms
            if elapsed_a > self.fill_window_ms:
                return self._market_remaining(state.leg_a)

        # ── Send next slice for unfilled legs ─────────────
        orders = []
        for leg in [state.leg_a, state.leg_b]:
            if leg.status in (LegStatus.PENDING, LegStatus.PARTIAL):
                remaining = leg.target_qty - leg.filled_qty
                if remaining <= 0:
                    leg.status = LegStatus.FILLED
                    continue

                slice_qty = max(100, int(leg.target_qty * self.slice_size_pct))
                slice_qty = min(slice_qty, remaining)

                if leg.slices_sent >= self.max_slices:
                    # Max slices reached: market the rest
                    orders.append({
                        'symbol': leg.symbol,
                        'side': leg.side,
                        'qty': remaining,
                        'order_type': 'MARKET',
                        'price': None,
                        'pair_key': pair_key,
                        'leg': 'a' if leg == state.leg_a else 'b',
                    })
                    leg.slices_sent += 1
                    leg.status = LegStatus.WORKING
                else:
                    orders.append({
                        'symbol': leg.symbol,
                        'side': leg.side,
                        'qty': slice_qty,
                        'order_type': 'LIMIT',
                        'price': leg.limit_price,
                        'pair_key': pair_key,
                        'leg': 'a' if leg == state.leg_a else 'b',
                    })
                    leg.slices_sent += 1
                    if leg.status == LegStatus.PENDING:
                        leg.status = LegStatus.WORKING

        return orders

    def on_fill(self, pair_key: str, leg: str, fill_qty: int, fill_price: float):
        """Process a fill for one leg."""
        state = self.active.get(pair_key)
        if state is None:
            return

        leg_state = state.leg_a if leg == 'a' else state.leg_b
        leg_state.filled_qty += fill_qty
        leg_state.slices_filled += 1
        leg_state.last_fill_time_ms = int(time.time() * 1000)

        # Update average fill price
        total_qty = leg_state.filled_qty
        old_avg = leg_state.avg_fill_price
        leg_state.avg_fill_price = (
            (old_avg * (total_qty - fill_qty) + fill_price * fill_qty)
            / total_qty
        )

        # Track slippage
        if leg_state.limit_price:
            ticks = abs(fill_price - leg_state.limit_price) / 0.01
            leg_state.slippage_ticks += int(ticks)

        if leg_state.filled_qty >= leg_state.target_qty:
            leg_state.status = LegStatus.FILLED
        else:
            leg_state.status = LegStatus.PARTIAL

        # ── Rebalance: adjust other leg's remaining qty ────
        if leg_state.status == LegStatus.PARTIAL:
            # If we filled more/less than the proportional slice,
            # adjust the other leg's target to maintain hedge ratio
            self._rebalance_legs(state)

    def _rebalance_legs(self, state: CrossLegState):
        """Adjust remaining quantities to maintain hedge ratio."""
        filled_a = state.leg_a.filled_qty
        filled_b = state.leg_b.filled_qty

        if filled_a > 0 and filled_b > 0:
            actual_ratio = filled_b / max(filled_a, 1)
            drift = abs(actual_ratio - state.hedge_ratio) / state.hedge_ratio

            # If ratio has drifted more than 5%, rebalance
            if drift > 0.05:
                # Adjust the less-filled leg's target
                target_b_from_a = filled_a * state.hedge_ratio
                if filled_b < target_b_from_a:
                    deficit = int(target_b_from_a - filled_b)
                    state.leg_b.target_qty = filled_b + deficit
                elif filled_b > target_b_from_a:
                    # We over-bought B. Don't sell excess (would create wash).
                    # Instead, lock the ratio and stop adding to B.
                    state.leg_b.target_qty = filled_b

    def _abort(self, state: CrossLegState, reason: str):
        state.status = 'ABORTED'
        state.abort_reason = reason

    def _flatten_orders(self, state: CrossLegState) -> list[dict]:
        """Generate orders to flatten both legs (market orders)."""
        orders = []
        for leg in [state.leg_a, state.leg_b]:
            if leg.filled_qty > 0:
                orders.append({
                    'symbol': leg.symbol,
                    'side': 'SELL' if leg.side == 'BUY' else 'BUY',
                    'qty': leg.filled_qty,
                    'order_type': 'MARKET',
                    'price': None,
                    'pair_key': state.pair_key,
                    'leg': 'a' if leg == state.leg_a else 'b',
                    'flatten': True,
                })
        return orders

    def _market_remaining(self, leg: LegState) -> list[dict]:
        """Market the remaining unfilled quantity."""
        remaining = leg.target_qty - leg.filled_qty
        if remaining <= 0:
            return []
        return [{
            'symbol': leg.symbol,
            'side': leg.side,
            'qty': remaining,
            'order_type': 'MARKET',
            'price': None,
            'leg': leg.symbol,
            'market_remaining': True,
        }]
```

### 4.3 L3 Queue Depth Analysis for Leg Selection

```python
def estimate_leg_fill_probability(
    book: dict,
    side: str,        # 'BUY' or 'SELL'
    limit_price: float,
    qty: int,
) -> dict:
    """
    Estimate probability and expected time of fill for a limit order
    at the given price level using L3 queue data.

    Returns:
      - queue_position: 0.0 (front) to 1.0 (back)
      - estimated_fill_time_ms: expected time to fill
      - adverse_selection_risk: 0-1 score
      - recommended: 'limit' | 'market' | 'avoid'
    """
    if side == 'BUY':
        levels = book['bids']
        our_side = 'bids'
    else:
        levels = book['asks']
        our_side = 'asks'

    # Find our price level
    target_level = None
    for lvl in levels:
        if abs(lvl[0] - limit_price) < 0.005:
            target_level = lvl
            break

    if target_level is None:
        # Price level doesn't exist → we'd be inside the spread
        return {
            'queue_position': 0.0,
            'estimated_fill_time_ms': 10,
            'adverse_selection_risk': 0.5,
            'recommended': 'market',
        }

    volume_at_level = target_level[1]
    order_count = target_level[2]

    # Queue position: we join at the back
    queue_pos = 1.0  # default: back of queue

    # Estimate depletion rate from recent trade sizes at this level
    # (requires trade history — simplified here)
    depletion_per_trade = 500  # avg shares consumed per trade

    # How many trades to clear the queue ahead of us?
    volume_ahead = volume_at_level * queue_pos
    trades_to_clear = volume_ahead / max(depletion_per_trade, 1)

    # Average trade interval at this level (from tape)
    avg_trade_interval_ms = 200  # placeholder
    fill_time_ms = trades_to_clear * avg_trade_interval_ms

    # Adverse selection: if our qty > 50% of level volume, we're the
    # "large order" that signals information
    adverse_risk = min(qty / max(volume_at_level, 1), 1.0)

    # Recommendation
    if fill_time_ms < 100 and adverse_risk < 0.3:
        rec = 'limit'
    elif fill_time_ms < 500:
        rec = 'limit'  # acceptable
    else:
        rec = 'market'  # too slow, cross the spread

    return {
        'queue_position': round(queue_pos, 3),
        'estimated_fill_time_ms': round(fill_time_ms, 1),
        'adverse_selection_risk': round(adverse_risk, 3),
        'recommended': rec,
    }
```

---

## 5. Risk: Correlation Breakdown, Margin, Borrow Costs

### 5.1 Correlation Breakdown Monitor

```python
class CorrelationBreakdownMonitor:
    """
    Monitors pair correlation in real-time and triggers
    position liquidation if correlation decays below threshold.

    This is the #1 risk control for stat arb — when pairs decouple,
    the mean-reversion assumption breaks and you hold two naked
    directional positions.
    """

    def __init__(self, config: dict):
        self.corr_window_short = config.get('corr_window_short', 50)   # fast detection
        self.corr_window_long  = config.get('corr_window_long', 200)   # baseline
        self.breakdown_threshold = config.get('breakdown_threshold', 0.20)  # abs corr below this
        self.decoupling_threshold = config.get('decoupling_threshold', -0.15)  # corr drop in N bars
        self.kill_on_breakdown = config.get('kill_on_breakdown', True)

    def check(
        self,
        pair_key: str,
        returns_a: np.ndarray,
        returns_b: np.ndarray,
        position: dict,
    ) -> dict:
        """
        Returns dict with:
          - corr_short: float
          - corr_long: float
          - corr_delta: float (short - long, positive = increasing)
          - breakdown: bool
          - action: 'HOLD' | 'REDUCE' | 'LIQUIDATE'
        """
        n = min(len(returns_a), len(returns_b))

        if n < self.corr_window_short:
            return {'action': 'HOLD', 'breakdown': False}

        corr_short = np.corrcoef(
            returns_a[-self.corr_window_short:],
            returns_b[-self.corr_window_short:],
        )[0, 1]

        corr_long = corr_short
        if n >= self.corr_window_long:
            corr_long = np.corrcoef(
                returns_a[-self.corr_window_long:],
                returns_b[-self.corr_window_long:],
            )[0, 1]

        corr_delta = corr_short - corr_long
        breakdown = (
            abs(corr_short) < self.breakdown_threshold
            or corr_delta < self.decoupling_threshold
        )

        if breakdown and self.kill_on_breakdown:
            action = 'LIQUIDATE'
        elif abs(corr_short) < self.breakdown_threshold * 1.5:
            action = 'REDUCE'
        else:
            action = 'HOLD'

        return {
            'corr_short': round(corr_short, 4),
            'corr_long': round(corr_long, 4),
            'corr_delta': round(corr_delta, 4),
            'breakdown': breakdown,
            'action': action,
        }
```

### 5.2 Margin & Collateral Model

```python
class MarginModel:
    """
    US Equity margin modeling.

    Reg T (standard):
      - Long: 50% initial margin, 25% maintenance
      - Short: 150% initial (50% margin + 100% borrow value),
        30% maintenance on short market value

    Portfolio Margin (eligible accounts > $110K):
      - Risk-based: 15-20% of net position under TIMS framework
      - Pair trades: margin offset = correlation-dependent
        High corr pair → lower margin requirement

    This model implements the simpler Reg T for conservatism.
    """

    def __init__(self, config: dict):
        self.long_initial_pct   = config.get('long_initial_pct', 0.50)
        self.long_maintenance   = config.get('long_maintenance', 0.25)
        self.short_initial_pct  = config.get('short_initial_pct', 1.50)
        self.short_maintenance  = config.get('short_maintenance', 0.30)
        self.portfolio_margin   = config.get('portfolio_margin', False)

        # Pair offset: for correlated pairs, margin is reduced
        # by (correlation * offset_factor)
        self.pair_offset_factor = config.get('pair_offset_factor', 0.40)

    def required_margin(self, positions: list[dict]) -> float:
        """
        Compute total margin requirement for all positions.

        For a pair (long A, short B) with correlation ρ:
          margin = max(0, long_margin + short_margin - offset)
          offset = ρ * offset_factor * (|long_value| + |short_value|)
        """
        total_margin = 0.0

        for pos in positions:
            value = abs(pos['qty'] * pos['price'])
            if pos['side'] == 'LONG':
                total_margin += value * self.long_initial_pct
            else:  # SHORT
                total_margin += value * self.short_initial_pct

        # Apply pair offsets
        for i in range(0, len(positions), 2):
            if i + 1 >= len(positions):
                break
            pos_a = positions[i]
            pos_b = positions[i + 1]

            # Check this is a pair (opposite sides)
            if pos_a['side'] != pos_b['side']:
                corr = pos_a.get('correlation', 0.5)
                offset = (corr * self.pair_offset_factor
                         * (abs(pos_a['qty'] * pos_a['price'])
                          + abs(pos_b['qty'] * pos_b['price'])))
                total_margin = max(0, total_margin - offset)

        return total_margin

    def margin_utilization(self, equity: float, margin: float) -> float:
        """Return margin utilization ratio (0-1)."""
        if equity <= 0:
            return 1.0
        return margin / equity
```

### 5.3 Borrow Cost Accrual

```python
class BorrowCostModel:
    """
    Tracks borrow costs for short positions.

    Hard-to-borrow (HTB) rates can range from 0.25% to 100%+ annualized
    for heavily shorted names. This can completely erase pair trade profits.

    Data source: broker HTB list, updated daily.
    """

    def __init__(self, config: dict):
        # Annual borrow fee rates per symbol (fraction, e.g., 0.05 = 5%)
        self.borrow_rates: dict[str, float] = config.get('borrow_rates', {})
        self.default_rate: float = config.get('default_borrow_rate', 0.003)  # 30 bps
        self.days_per_year = 365

    def daily_cost(self, symbol: str, short_value: float) -> float:
        """Compute daily borrow cost for a short position."""
        rate = self.borrow_rates.get(symbol, self.default_rate)
        return short_value * rate / self.days_per_year

    def cost_per_second(self, symbol: str, short_value: float) -> float:
        """Compute per-second borrow cost (for intraday tracking)."""
        return self.daily_cost(symbol, short_value) / (24 * 3600)

    def is_borrowable(self, symbol: str) -> bool:
        """Check if the symbol is available to short."""
        rate = self.borrow_rates.get(symbol)
        if rate is None:
            return True  # assume borrowable if not in the list
        return rate < 1.0  # rates > 100% = effectively unborrowable

    def accrue(self, positions: list[dict], elapsed_seconds: float) -> float:
        """Accrue borrow costs for all short positions over elapsed time."""
        total = 0.0
        for pos in positions:
            if pos['side'] == 'SHORT':
                value = pos['qty'] * pos['price']
                total += self.cost_per_second(pos['symbol'], value) * elapsed_seconds
        return total
```

---

## 6. Event-Driven Multi-Asset Integration

### 6.1 PairSyncGate — Leg Synchronization

```python
import time
from collections import deque
from dataclasses import dataclass

@dataclass
class SyncTick:
    symbol: str
    seq_num: int
    mid_price: float
    timestamp_ms: int
    book_snapshot: dict

class PairSyncGate:
    """
    Synchronizes multi-asset tick streams for pair evaluation.

    Problem: AAPL and MSFT ticks arrive independently.
    When should we evaluate the spread?

    Answer: When BOTH books have been updated since the last evaluation.
    We track the latest seq_num for each symbol. When a tick arrives,
    we check if the OTHER symbol has a seq_num >= the last evaluation's
    seq_nums. If yes → evaluate. If no → buffer the tick and wait.

    This guarantees the spread is computed using the most recent price
    available for BOTH legs at the moment of evaluation.
    """

    def __init__(self, pair_key: str, leg_a: str, leg_b: str):
        self.pair_key = pair_key
        self.leg_a = leg_a
        self.leg_b = leg_b

        # Latest known state per leg
        self.latest: dict[str, SyncTick | None] = {
            leg_a: None,
            leg_b: None,
        }

        # Last evaluated sequence numbers
        self.last_eval_seq: dict[str, int] = {
            leg_a: -1,
            leg_b: -1,
        }

        # Buffer for ticks that arrived but can't be evaluated yet
        self.buffer: dict[str, deque[SyncTick]] = {
            leg_a: deque(maxlen=100),
            leg_b: deque(maxlen=100),
        }

        # Stats
        self.eval_count: int = 0
        self.stale_count: int = 0  # evaluations where one leg was stale

    def push(self, tick: SyncTick) -> SyncTick | None:
        """
        Push a tick for one leg. Returns a (tick_a, tick_b) tuple if
        both legs are ready for evaluation, or None.
        """
        symbol = tick.symbol
        self.latest[symbol] = tick

        # Check if both legs have data
        other = self.leg_b if symbol == self.leg_a else self.leg_a
        other_tick = self.latest.get(other)

        if other_tick is None:
            # Other leg hasn't arrived yet — buffer this tick
            self.buffer[symbol].append(tick)
            return None

        # Both legs have data. Check if the evaluation would use
        # ticks newer than last evaluation.
        if (tick.seq_num > self.last_eval_seq[symbol]
            and other_tick.seq_num > self.last_eval_seq[other]):

            self.last_eval_seq[self.leg_a] = tick.seq_num if symbol == self.leg_a else other_tick.seq_num
            self.last_eval_seq[self.leg_b] = tick.seq_num if symbol == self.leg_b else other_tick.seq_num
            self.eval_count += 1

            # Drain buffer — process any queued ticks
            self._drain_buffer()

            return tick  # return the NEW tick (caller handles the pair)

        # Data exists but one side is stale
        self.stale_count += 1
        self.buffer[symbol].append(tick)
        return None

    def _drain_buffer(self):
        """Process buffered ticks that are now evaluable."""
        # Implementation: iterate buffer, check seq_nums, evaluate
        pass

    @property
    def staleness_ratio(self) -> float:
        """Fraction of evaluations where one leg was stale."""
        total = self.eval_count + self.stale_count
        return self.stale_count / max(total, 1)
```

### 6.2 Multi-Pair Event Loop

```python
class StatArbEventLoop:
    """
    Main event loop for multi-pair statistical arbitrage.

    Processes:
      1. Tick → L3Book update (per symbol)
      2. Tick → PairSyncGate (per pair)
      3. SyncGate release → Kalman update + signal evaluation
      4. Signal → CrossLegScheduler
      5. Scheduler → OrderManager (per leg)
      6. Fill → P&L update + risk check

    All processing is single-threaded and deterministic.
    """

    def __init__(self, pairs: list[tuple[str, str]], config: dict):
        # Per-symbol books
        self.symbols = list(set(s for pair in pairs for s in pair))
        self.books: dict[str, L3OrderBook] = {
            s: L3OrderBook(s) for s in self.symbols
        }

        # Per-pair sync gates
        self.sync_gates: dict[str, PairSyncGate] = {}
        for (a, b) in pairs:
            key = f"{a}|{b}"
            self.sync_gates[key] = PairSyncGate(key, a, b)

        # Kalman pair registry
        self.pair_registry = PairRegistry(pairs, config.get('kalman', {}))

        # Signal generator
        self.signal_gen = PairSignalGenerator(config.get('signal', {}))

        # Execution scheduler
        self.scheduler = CrossLegScheduler(config.get('execution', {}))

        # Risk
        self.corr_monitor = CorrelationBreakdownMonitor(config.get('risk', {}))
        self.margin_model = MarginModel(config.get('margin', {}))
        self.borrow_model = BorrowCostModel(config.get('borrow', {}))

        # State
        self.positions: dict[str, dict] = {}  # pair_key → position
        self.pnl_log: list[dict] = []
        self.regimes: dict[str, dict] = {}    # symbol → regime flags
        self.order_manager = OrderManager(config.get('oms', {}))

    def on_tick(self, raw_tick: dict):
        """Entry point for each market data tick."""
        symbol = raw_tick['symbol']

        # 1. Update L3 book
        book = self.books[symbol]
        self._apply_tick_to_book(book, raw_tick)

        # 2. Update price history (for correlation)
        mid = self._mid_price(book)
        self.pair_registry.update_price(symbol, mid)

        # 3. Update regime flags
        self.regimes[symbol] = self._update_regime(symbol, book, mid)

        # 4. Route to pair sync gates
        sync_tick = SyncTick(
            symbol=symbol,
            seq_num=book.sequence,
            mid_price=mid,
            timestamp_ms=int(time.time() * 1000),
            book_snapshot=book.snapshot(10),
        )

        for pair_key, gate in self.sync_gates.items():
            a, b = pair_key.split('|')
            if symbol not in (a, b):
                continue

            result = gate.push(sync_tick)
            if result is not None:
                # Both legs ready — evaluate pair
                self._evaluate_pair(pair_key, a, b)

        # 5. Process pending cross-leg executions
        self._process_executions()

        # 6. Accrue borrow costs every second
        self._accrue_borrow_costs()

    def _evaluate_pair(self, pair_key: str, leg_a: str, leg_b: str):
        """Evaluate a pair when both books are fresh."""
        book_a = self.books[leg_a].snapshot(10)
        book_b = self.books[leg_b].snapshot(10)
        kalman = self.pair_registry.states[pair_key]

        # Update Kalman spread
        mid_a = book_a['bids'][0][0] + book_a['asks'][0][0]
        mid_b = book_b['bids'][0][0] + book_b['asks'][0][0]

        # Build combined regime dict
        regimes = {
            'vol_spike': (
                self.regimes.get(leg_a, {}).get('vol_spike', False)
                or self.regimes.get(leg_b, {}).get('vol_spike', False)
            ),
            'earnings_window': (
                self.regimes.get(leg_a, {}).get('earnings', False)
                or self.regimes.get(leg_b, {}).get('earnings', False)
            ),
            'liquidity_drought': (
                self.regimes.get(leg_a, {}).get('liq_drought', False)
                or self.regimes.get(leg_b, {}).get('liq_drought', False)
            ),
        }

        # Generate signal
        pos = self.positions.get(pair_key)
        signal = self.signal_gen.evaluate(
            pair_key, kalman, regimes, pos, book_a, book_b
        )

        if signal is None:
            return

        if signal.signal_type == PairSignalType.FLAT:
            # Exit existing position
            self._exit_pair(pair_key, signal)
        else:
            # New entry
            self._enter_pair(pair_key, signal, book_a, book_b)

    def _enter_pair(self, pair_key, signal, book_a, book_b):
        """Arm a new pair trade."""
        state = self.scheduler.arm(signal, book_a, book_b)
        self.positions[pair_key] = {
            'active': True,
            'pair_key': pair_key,
            'leg_a': signal.leg_a,
            'leg_b': signal.leg_b,
            'signal_type': signal.signal_type,
            'hedge_ratio': signal.hedge_ratio,
            'entry_z': signal.z_score,
            'size_a': signal.position_size_a,
            'size_b': signal.position_size_b,
            'entry_time_ms': signal.timestamp_ms,
            'corr_at_entry': self.pair_registry.corr_matrix[
                self.pair_registry.symbols.index(signal.leg_a),
                self.pair_registry.symbols.index(signal.leg_b),
            ],
        }

    def _exit_pair(self, pair_key, signal):
        """Exit an existing pair position."""
        pos = self.positions.get(pair_key)
        if pos is None:
            return

        # Flatten both legs
        flatten_orders = self.scheduler._flatten_orders(
            self.scheduler.active.get(pair_key)
        )
        for order in flatten_orders:
            self.order_manager.send(order)

        # Record P&L
        self._record_pair_pnl(pos, signal)

        # Clean up
        self.positions.pop(pair_key, None)
        self.scheduler.active.pop(pair_key, None)

    def _process_executions(self):
        """Process pending cross-leg execution slices."""
        for pair_key in list(self.scheduler.active.keys()):
            orders = self.scheduler.get_next_slices(pair_key)
            for order in orders:
                self.order_manager.send(order)

    def _record_pair_pnl(self, pos, exit_signal):
        """Record realized P&L for a completed pair trade."""
        # Compute leg-level P&L
        pnl_a = pos.get('realized_pnl_a', 0)
        pnl_b = pos.get('realized_pnl_b', 0)
        borrow_cost = pos.get('accrued_borrow', 0)
        net_pnl = pnl_a + pnl_b - borrow_cost

        self.pnl_log.append({
            'pair_key': pos['pair_key'],
            'entry_time_ms': pos['entry_time_ms'],
            'exit_time_ms': exit_signal.timestamp_ms,
            'entry_z': pos['entry_z'],
            'exit_z': exit_signal.z_score,
            'pnl_a': pnl_a,
            'pnl_b': pnl_b,
            'borrow_cost': borrow_cost,
            'net_pnl': net_pnl,
            'hold_seconds': (
                exit_signal.timestamp_ms - pos['entry_time_ms']
            ) / 1000,
        })
```

---

## 7. Backtest Configuration

### 7.1 Master Config

```yaml
# config/stat_arb.yaml
strategy:
  name: "KalmanPairsStatArb"
  version: "2.0.0"
  pairs:
    - ["AAPL", "MSFT"]
    - ["GOOGL", "GOOG"]
    - ["KO", "PEP"]
    - ["XOM", "CVX"]
    - ["JPM", "GS"]

kalman:
  init_beta: 1.0
  init_cov: 0.01
  process_noise: 1.0e-6
  obs_noise: 1.0e-4
  spread_decay: 0.995
  warmup_obs: 200
  corr_window: 500

signal:
  entry_z: 2.0
  exit_z: 0.5
  stop_loss_z: 4.0
  z_momentum_min: 0.05
  max_half_life: 500
  min_correlation: 0.30
  vol_spike_mult: 3.0
  min_liquidity_ratio: 0.20
  max_hold_seconds: 30
  cooldown_bars: 10
  base_capital_per_pair: 50000
  max_position_pct: 0.10

execution:
  fill_window_ms: 50
  slice_size_pct: 0.25
  max_slices: 4
  slice_interval_ms: 25
  abort_if_leg_fails: true
  max_slippage_bps: 10.0

risk:
  corr_window_short: 50
  corr_window_long: 200
  breakdown_threshold: 0.20
  decoupling_threshold: -0.15
  kill_on_breakdown: true

margin:
  long_initial_pct: 0.50
  long_maintenance: 0.25
  short_initial_pct: 1.50
  short_maintenance: 0.30
  pair_offset_factor: 0.40
  portfolio_margin: false

borrow:
  default_borrow_rate: 0.003
  # Per-symbol borrow rates (annual)
  borrow_rates:
    AAPL: 0.0025
    MSFT: 0.0025
    GOOGL: 0.0025

fees:
  maker_rebate: -0.0025
  taker_fee: 0.0030
  sec_fee_bps: 0.00221
  taf_per_share: 0.0000221

latency:
  md_delay_ms: 5
  send_delay_ms: 5
  jitter_ms: 2
  queue_delay_ms: 50
```

### 7.2 Walk-Forward Config

```yaml
# config/stat_arb_walk_forward.yaml
validation:
  method: "purged_walk_forward"
  train_months: 6
  test_months: 1
  step_months: 1
  purge_bars: 500        # purge samples within 500 bars of boundary
  embargo_bars: 100      # skip 100 bars after a trade
  min_trades_per_split: 50

parameter_grid:
  entry_z: [1.5, 2.0, 2.5, 3.0]
  exit_z: [0.0, 0.5, 1.0]
  stop_loss_z: [3.0, 4.0, 5.0]
  process_noise: [1e-7, 1e-6, 1e-5]
  max_hold_seconds: [15, 30, 60, 120]
  spread_decay: [0.99, 0.995, 0.999]
```

---

## 8. Walk-Forward & Regime Detection Pipeline

### 8.1 Regime Detection

```python
class RegimeDetector:
    """
    Detects market regimes that affect pair trading performance.

    Three primary regimes for stat arb:
      1. NORMAL: spread is stationary, correlation is stable → TRADE
      2. STRESS: high vol, low liquidity → REDUCE
      3. DECOUPLING: correlation breaking down → FLATTEN ALL

    Detection uses:
      - Realized volatility (30-bar, normalized by 200-bar median)
      - Top-of-book depth (normalized by 200-bar median)
      - VIX proxy (30-day ATM implied vol if available, else realized)
      - Sector ETF correlation (e.g., XLK for tech pairs)
    """

    def __init__(self, config: dict):
        self.vol_window = config.get('vol_window', 30)
        self.vol_baseline = config.get('vol_baseline', 200)
        self.depth_window = config.get('depth_window', 30)
        self.depth_baseline = config.get('depth_baseline', 200)
        self.price_buffer: dict[str, deque] = {}
        self.depth_buffer: dict[str, deque] = {}

    def update(self, symbol: str, mid_price: float, book_depth: float):
        if symbol not in self.price_buffer:
            self.price_buffer[symbol] = deque(maxlen=self.vol_baseline)
            self.depth_buffer[symbol] = deque(maxlen=self.depth_baseline)
        self.price_buffer[symbol].append(mid_price)
        self.depth_buffer[symbol].append(book_depth)

    def detect(self, symbol: str) -> dict:
        prices = list(self.price_buffer.get(symbol, []))
        depths = list(self.depth_buffer.get(symbol, []))

        n = len(prices)
        if n < self.vol_baseline:
            return {'regime': 'NORMAL', 'vol_spike': False,
                    'liq_drought': False}

        # Volatility spike: short-term vol > 3x long-term median vol
        returns = np.diff(np.log(prices))
        short_vol = np.std(returns[-self.vol_window:])
        long_vol = np.median([
            np.std(returns[i:i+self.vol_window])
            for i in range(n - self.vol_baseline,
                           n - self.vol_window,
                           self.vol_window)
        ])
        vol_spike = short_vol > 3.0 * max(long_vol, 1e-8)

        # Liquidity drought
        short_depth = np.mean(depths[-self.depth_window:])
        long_depth = np.median([
            np.mean(depths[i:i+self.depth_window])
            for i in range(n - self.depth_baseline,
                           n - self.depth_window,
                           self.depth_window)
        ])
        liq_drought = short_depth < 0.20 * max(long_depth, 1)

        # Regime classification
        if vol_spike and liq_drought:
            regime = 'STRESS'
        elif vol_spike:
            regime = 'STRESS'
        else:
            regime = 'NORMAL'

        return {
            'regime': regime,
            'vol_spike': vol_spike,
            'liq_drought': liq_drought,
            'short_vol': round(short_vol * 10000, 1),
            'long_vol': round(long_vol * 10000, 1),
            'depth_ratio': round(short_depth / max(long_depth, 1), 3),
        }
```

### 8.2 Walk-Forward Orchestrator

```python
class PurgedWalkForward:
    """
    Walk-forward validation with purging and embargo for stat arb.

    Key insight for pairs trading: if a pair was cointegrated in
    month 3, the spread observations in month 3.1 are NOT independent
    of each other. Purging the boundary between train and test prevents
    information leakage from overlapping spread windows.
    """

    def __init__(self, config: dict):
        self.train_months = config['train_months']
        self.test_months = config['test_months']
        self.step_months = config['step_months']
        self.purge_bars = config.get('purge_bars', 500)
        self.embargo_bars = config.get('embargo_bars', 100)
        self.min_trades = config.get('min_trades_per_split', 50)

    def generate_splits(self, total_bars: int, bars_per_day: int) -> list[dict]:
        """Generate purged train/test split indices."""
        bars_per_month = bars_per_day * 21  # trading days
        splits = []
        start = 0
        split_idx = 0

        while True:
            train_start = start
            train_end = train_start + self.train_months * bars_per_month
            test_start = train_end + self.purge_bars  # purge boundary
            test_end = test_start + self.test_months * bars_per_month

            if test_end > total_bars:
                break

            splits.append({
                'split': split_idx,
                'train': (train_start, train_end),
                'test': (test_start, test_end),
                'purge': (train_end, test_start),
            })

            start += self.step_months * bars_per_month
            split_idx += 1

        return splits

    def evaluate_split(
        self,
        split: dict,
        strategy: StatArbEventLoop,
        data: list,
    ) -> dict:
        """
        Run one walk-forward split.

        1. Train: run strategy over train window, collect trades
        2. Test: run strategy over test window, compute metrics
        3. Return OOS performance metrics
        """
        # Train
        train_trades = self._run_window(
            strategy, data[split['train'][0]:split['train'][1]]
        )

        # Test (with embargo)
        test_trades = self._run_window(
            strategy, data[split['test'][0]:split['test'][1]]
        )

        # Compute metrics
        return self._compute_metrics(train_trades, test_trades)

    def _run_window(self, strategy, data_window) -> list:
        """Feed data through strategy, return trade log."""
        for tick in data_window:
            strategy.on_tick(tick)
        return strategy.pnl_log.copy()

    def _compute_metrics(self, train_trades, test_trades) -> dict:
        """Compute OOS performance metrics."""
        if len(test_trades) < self.min_trades:
            return {'valid': False, 'reason': 'insufficient_trades'}

        returns = np.array([t['net_pnl'] for t in test_trades])
        sharpe = np.mean(returns) / np.std(returns) * np.sqrt(252)

        # Deflated Sharpe (simplified — full implementation in previous doc)
        from scipy.stats import norm
        n = len(returns)
        sr_var = (1 + 0.5 * sharpe**2) / n
        dsr = norm.cdf(sharpe / np.sqrt(sr_var))

        return {
            'valid': True,
            'n_trades': len(test_trades),
            'sharpe': round(sharpe, 3),
            'dsr': round(dsr, 4),
            'total_pnl': round(returns.sum(), 2),
            'win_rate': round(np.mean(returns > 0), 3),
            'avg_trade': round(np.mean(returns), 2),
            'max_drawdown': round(self._max_dd(returns), 2),
        }

    def _max_dd(self, returns):
        cum = np.cumsum(returns)
        peak = np.maximum.accumulate(cum)
        return np.max(peak - cum)
```

---

## 9. Deployment Roadmap

### Phase 1: Research & Model Validation (Week 1–3)

- [ ] Select 10 candidate pairs based on fundamental similarity (sector, market cap, business model)
- [ ] Run Engle-Granger + Johansen cointegration tests on 2 years of daily data
- [ ] Implement Kalman filter prototype in Python, validate on 1 month of tick data
- [ ] Plot spread z-scores, half-life distribution, correlation stability
- [ ] Eliminate pairs with half-life > 500 bars, correlation < 0.3
- [ ] Benchmark: Kalman vs OLS hedge ratio — which gives tighter spreads?

### Phase 2: Backtesting Engine (Week 4–6)

- [ ] Implement `L3OrderBook` for all symbols (reuse from OrderBook Imbalance blueprint)
- [ ] Implement `PairSyncGate` + multi-asset event routing
- [ ] Implement `CrossLegScheduler` with realistic fill simulation
- [ ] Run walk-forward on 12 months of tick data
- [ ] Parameter sweep: entry_z, exit_z, stop_loss_z, process_noise, max_hold
- [ ] Select robust parameters (lowest OOS Sharpe variance across splits)

### Phase 3: Risk & Execution Hardening (Week 7–8)

- [ ] Implement `CorrelationBreakdownMonitor` with live kill switch
- [ ] Integrate borrow cost data feed (broker API or vendor)
- [ ] Implement `MarginModel` — validate against broker margin calls
- [ ] Stress test: simulate a correlation breakdown event (e.g., acquisition announcement)
- [ ] Measure P&L impact of borrow costs on net returns

### Phase 4: Paper Trading (Week 9–10)

- [ ] Connect to live market data (Polygon.io or IEX Cloud for L3-like)
- [ ] Run paper trading for 2 weeks with all risk controls active
- [ ] Compare live fill rates vs backtest assumptions
- [ ] Tune `fill_window_ms` and `slice_size_pct` based on observed latency
- [ ] Daily P&L reconciliation

### Phase 5: Production Deployment (Week 11–12)

- [ ] Port Kalman filter to Rust for production (replace Python prototype)
- [ ] Set up FIX connectivity to broker (TT, Lime, or in-house)
- [ ] Deploy to dedicated server with redundant market data feeds
- [ ] Configure alerting: correlation breakdown, margin utilization > 80%, drawdown > 10%
- [ ] Go live with 10% of target capital, scale up over 4 weeks

---

## 10. Live Expectations & Correlation Decay Prevention

### 10.1 Realistic Performance Targets

| Metric | Target | Rationale |
|---|---|---|
| Sharpe Ratio | 2.0–4.5 | Achievable for well-constructed stat arb portfolios. Above 4.5 requires high turnover or many pairs. |
| Win Rate | 60–75% | Mean-reversion trades have natural edge if spread is truly stationary. Below 55% = non-stationary. |
| Avg Hold Time | 100ms–30s | Faster exits = less exposure to correlation drift. Longer = more borrow cost but more convergence. |
| Trades/Day (per pair) | 5–30 | 2–3 z-score crossings per hour is typical for a volatile pair. |
| Max Drawdown | <12% | With correlation breakdown kill switches. |
| Capacity | $50K–$500K/pair | Liquidity-constrained. Above $1M/side, market impact erodes edge. |
| Borrow Cost Drag | <15 bps/day | On the short leg. If borrow > 50 bps/day, the pair is not tradeable. |

### 10.2 Correlation Decay Prevention — The 7 Guards

Correlation decay is the **#1 cause of stat arb blow-ups**. When a historically cointegrated pair decouples, you're holding two uncorrelated directional bets. The following seven guards prevent this:

```
GUARD 1 — Kalman Process Noise Monitoring
  If the Kalman covariance P_{t|t} increases above the 95th percentile
  of its trailing distribution, the hedge ratio is unstable → FLATTEN.
  Implementation: track P_t in a rolling buffer, set dynamic threshold.

GUARD 2 — Rolling Correlation Floor
  Compute 50-bar and 200-bar rolling correlation on log returns.
  If 50-bar drops below 0.20 OR drops >0.15 below 200-bar → FLATTEN.
  This catches decoupling within ~12 minutes (50 bars × 15 sec/bar).

GUARD 3 — Half-Life Drift Detection
  Re-estimate half-life every 100 bars. If half-life increases by >3×
  from its trailing median, the spread is no longer mean-reverting → FLATTEN.

GUARD 4 — Sector ETF Hedge
  For each pair, identify the relevant sector ETF (e.g., XLK for tech).
  Compute residual spread: spread_t = P_A - β*P_B - γ*P_ETF.
  Residual should be MORE stationary than raw spread. If not,
  sector-wide movement is driving the pair → reduce size.

GUARD 5 — Cointegration Test Refresh
  Every hour, run ADF test on the spread over the past 500 bars.
  If p-value > 0.10 → spread is non-stationary → FLATTEN ALL for that pair.

GUARD 6 — Fundamental Dislocation Detection
  Monitor news feed for each leg. If one leg has an earnings report,
  FDA approval, merger announcement, or CEO departure → FLATTEN.
  These events cause structural breaks that break cointegration.

GUARD 7 — Cross-Pair Contagion Check
  If >30% of all active pairs simultaneously trigger correlation
  breakdown, this indicates a market-wide regime shift (e.g., 2008,
  COVID). FLATTEN ALL pairs and go to cash. Resume when cross-pair
  correlation stabilizes.
```

### 10.3 Guard Implementation (Rust Skeleton)

```rust
use std::collections::VecDeque;

pub struct CorrelationGuard {
    /// 50-bar rolling correlation buffer
    corr_short_buffer: VecDeque<f64>,
    /// 200-bar rolling correlation buffer
    corr_long_buffer: VecDeque<f64>,
    /// Kalman covariance trailing buffer
    cov_buffer: VecDeque<f64>,
    /// Half-life trailing buffer
    half_life_buffer: VecDeque<f64>,
    /// Thresholds
    corr_floor: f64,
    corr_drop_threshold: f64,
    cov_percentile: f64,       // e.g., 0.95
    half_life_mult: f64,       // e.g., 3.0
    adf_p_threshold: f64,      // e.g., 0.10
    /// State
    pub is_flattened: bool,
    pub flatten_reason: Option<String>,
}

impl CorrelationGuard {
    pub fn check(&mut self, kalman: &KalmanHedgeRatio,
                 corr_short: f64, corr_long: f64,
                 half_life: f64, adf_pvalue: f64) -> GuardAction {

        // Guard 1: Kalman covariance spike
        self.cov_buffer.push_back(kalman.covariance);
        let cov_95 = Self::percentile(&self.cov_buffer, 0.95);
        if kalman.covariance > cov_95 * 1.5 {
            return GuardAction::Flatten("COV_SPIKE".into());
        }

        // Guard 2: Correlation floor / drop
        self.corr_short_buffer.push_back(corr_short);
        self.corr_long_buffer.push_back(corr_long);

        if corr_short.abs() < self.corr_floor {
            return GuardAction::Flatten("CORR_BELOW_FLOOR".into());
        }

        let corr_drop = corr_long.abs() - corr_short.abs();
        if corr_drop > self.corr_drop_threshold {
            return GuardAction::Flatten("CORR_DECOUPLING".into());
        }

        // Guard 3: Half-life drift
        self.half_life_buffer.push_back(half_life);
        let hl_median = Self::median(&self.half_life_buffer);
        if half_life > hl_median * self.half_life_mult {
            return GuardAction::Flatten("HALF_LIFE_DRIFT".into());
        }

        // Guard 5: ADF non-stationarity
        if adf_pvalue > self.adf_p_threshold {
            return GuardAction::Flatten("ADF_NON_STATIONARY".into());
        }

        GuardAction::Hold
    }

    fn percentile(buf: &VecDeque<f64>, p: f64) -> f64 {
        let mut v: Vec<f64> = buf.iter().copied().collect();
        v.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let idx = ((v.len() as f64 - 1.0) * p) as usize;
        v[idx.min(v.len() - 1)]
    }

    fn median(buf: &VecDeque<f64>) -> f64 {
        Self::percentile(buf, 0.5)
    }
}

pub enum GuardAction {
    Hold,
    Reduce(f64),          // reduce size to fraction
    Flatten(String),      // emergency — reason
}
```

---

## Appendix A: ADF Test for Spread Stationarity

```python
import numpy as np
from scipy import stats

def adf_test(spread: np.ndarray, max_lags: int = 10) -> tuple[float, float]:
    """
    Augmented Dickey-Fuller test for spread stationarity.

    H0: spread has a unit root (non-stationary)
    H1: spread is stationary

    Returns (test_statistic, p_value).
    p < 0.05 → reject H0 → spread IS stationary.
    """
    n = len(spread)
    if n < 30:
        return 0.0, 1.0  # not enough data

    delta_y = np.diff(spread)
    y_lag = spread[:-1]

    # Determine optimal lag length (simple: use AIC-minimizing)
    # For production, use BIC or fixed lag based on frequency
    best_aic = float('inf')
    best_lag = 1

    for lag in range(1, min(max_lags, n // 4)):
        # Construct lagged differences
        X = y_lag[lag:].reshape(-1, 1)
        for i in range(1, lag + 1):
            col = delta_y[lag - i: len(delta_y) - i]
            X = np.column_stack([X, col])

        y = delta_y[lag:]
        beta = np.linalg.lstsq(X, y, rcond=None)[0]
        resid = y - X @ beta
        sigma2 = np.sum(resid**2) / len(resid)
        aic = np.log(sigma2) + 2 * (lag + 1) / len(resid)

        if aic < best_aic:
            best_aic = aic
            best_lag = lag

    # Run ADF with optimal lag
    X = y_lag[best_lag:].reshape(-1, 1)
    for i in range(1, best_lag + 1):
        col = delta_y[best_lag - i: len(delta_y) - i]
        X = np.column_stack([X, col])

    y = delta_y[best_lag:]
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    resid = y - X @ beta

    # Test statistic = beta[0] / SE(beta[0])
    se = np.sqrt(np.sum(resid**2) / len(resid)
                 * np.linalg.inv(X.T @ X)[0, 0])
    adf_stat = beta[0] / se

    # Critical values (MacKinnon 1994, approximate)
    # For n > 500, the 5% critical value ≈ -2.86
    # We use scipy's t-distribution as approximation
    p_value = stats.t.sf(abs(adf_stat), df=len(resid) - X.shape[1])

    return float(adf_stat), float(p_value * 2)  # two-sided
```

## Appendix B: Complete Rust Cargo.toml

```toml
[package]
name = "stat-arb-engine"
version = "0.1.0"
edition = "2021"

[dependencies]
ndarray = { version = "0.15", features = ["approx"] }
ndarray-linalg = "0.16"
ndarray-stats = "0.5"
rand = "0.8"
rand_distr = "0.4"
serde = { version = "1", features = ["derive"] }
serde_yaml = "0.9"
tokio = { version = "1", features = ["full"] }
dashmap = "5"          # concurrent hashmap for order books
crossbeam = "0.8"       # lock-free queues
parking_lot = "0.12"    # faster mutexes
bitflags = "2"
chrono = "0.4"
log = "0.4"
env_logger = "0.10"
thiserror = "1"

[profile.release]
lto = true
codegen-units = 1
opt-level = 3
```

---

*Blueprint v2.0. Designed for ~150ms local latency US equities stat arb with Kalman-filtered dynamic hedge ratios, cross-leg execution scheduling, and seven correlation-decay prevention guards. All components are language-agnostic in design with Rust (production path) and Python (research path) implementations provided.*
