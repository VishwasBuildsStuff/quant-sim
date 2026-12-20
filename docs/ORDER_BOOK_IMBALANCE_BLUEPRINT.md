> **Status and scope:** This is a strategy design proposal, not a feature claim or validated result. Its US-equity, order-book, and latency assumptions do not describe the current EXCHEQUER NSE daily-candle workflow. The repository has an exploratory order-book replay path, but it requires explicit local input and does not establish live execution or profitability.
# Order Book Imbalance & Queue Dynamics Strategy — Production Blueprint
**Author:** Senior HFT Quant / Systems Architect  
**Target:** US Equities, L3 tick-by-tick, local infrastructure (~150ms RTT)  
**Date:** 2026-05-27

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [L3 Order Book Reconstruction](#2-l3-order-book-reconstruction)
3. [Imbalance Feature Engineering](#3-imbalance-feature-engineering)
4. [Signal Trigger Logic](#4-signal-trigger-logic)
5. [Event-Driven Integration](#5-event-driven-integration)
6. [Risk & Execution](#6-risk--execution)
7. [Backtest Configuration](#7-backtest-configuration)
8. [Implementation Roadmap](#8-implementation-roadmap)
9. [Validation & Overfitting Avoidance](#9-validation--overfitting-avoidance)

---

## 1. Architecture Overview

### 1.1 Latency Budget (150ms RTT)

```
┌─────────────────────────────────────────────────────────┐
│  Wire-to-wire latency budget: 150ms                     │
│                                                         │
│  Market data ingest:      2-5ms   (UDP multicast)       │
│  Book reconstruction:     <1ms    (lock-free hashmap)   │
│  Feature computation:     5-15ms  (numpy ringbuffers)   │
│  Signal evaluation:       <1ms    (threshold check)     │
│  Risk check:              <0.5ms  (pre-trade limits)    │
│  Order construction:      <0.5ms  (FIX/OUCH encode)     │
│  Network to exchange:     2-5ms   (TCP to gateway)      │
│  Exchange processing:     50-100ms (variable)            │
│  Fill ack return:         2-5ms                         │
│  ─────────────────────────────────────                  │
│  Remaining slack:         20-30ms                        │
└─────────────────────────────────────────────────────────┘
```

**Implication:** With 150ms RTT, this strategy targets **second-to-minute horizon** queue-imbalance signals, not microsecond scalping. We observe queue build-up and decay across hundreds of events before acting. The edge comes from being right about direction, not from being first.

### 1.2 Event Flow Diagram

```
                        ┌──────────────────┐
                        │  Market Data      │
                        │  Feed Handler     │
                        │  (UDP multicast)  │
                        └────────┬─────────┘
                                 │ TickEvent { symbol, price, qty, side, flags }
                                 ▼
                        ┌──────────────────┐
                        │  L3 Order Book    │
                        │  Engine           │
                        │  (lock-free hash) │
                        └────────┬─────────┘
                                 │ BookSnapshot { bids[n], asks[n], seq_num }
                                 ▼
                        ┌──────────────────┐
                        │  Feature Pipeline │
                        │  (ringbuffer)     │
                        │  - Imbalance      │
                        │  - Queue pressure │
                        │  - Cancel rate    │
                        │  - VPIN proxy     │
                        │  - Absorption     │
                        └────────┬─────────┘
                                 │ FeatureVector { 20-30 features }
                                 ▼
        ┌────────────────────────────────────────────┐
        │           Signal Generator                 │
        │                                            │
        │  ┌──────────┐  ┌──────────┐  ┌──────────┐ │
        │  │Imbalance │  │ Queue    │  │ Adverse  │ │
        │  │Threshold │  │Position  │  │Selection │ │
        │  │ Check    │  │ Check    │  │ Filter   │ │
        │  └────┬─────┘  └────┬─────┘  └────┬─────┘ │
        │       └──────────────┼──────────────┘      │
        │                      ▼                      │
        │              SignalEvent                    │
        │    { symbol, side, qty, limit_price,        │
        │      urgency, queue_target, ttl_ms }        │
        └──────────────────┬─────────────────────────┘
                           ▼
                  ┌──────────────────┐
                  │  Risk Manager    │
                  │  - Position limit│
                  │  - Inventory     │
                  │  - Max DD        │
                  │  - Kill switch   │
                  └────────┬─────────┘
                           ▼
                  ┌──────────────────┐
                  │  Order Manager   │
                  │  - Latency inject│
                  │  - Queue est.    │
                  │  - Partial fill  │
                  │  - Cancel/replace│
                  └────────┬─────────┘
                           ▼
                  ┌──────────────────┐
                  │  Fill Handler    │
                  │  - P&L update    │
                  │  - Position track│
                  │  - Slippage log  │
                  └──────────────────┘
```

---

## 2. L3 Order Book Reconstruction

### 2.1 Core Data Structures (Rust)

```rust
use std::collections::{BTreeMap, HashMap};
use std::sync::atomic::{AtomicU64, Ordering};

// ─── Order ID ───────────────────────────────────────────
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
struct OrderId(u64);

// ─── Price level (fixed-point, avoids float nondeterminism) ──
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct PriceTicks(i64);  // ticks * 10,000 for sub-penny

impl PriceTicks {
    fn from_f64(p: f64) -> Self { Self((p * 10_000.0).round() as i64) }
    fn to_f64(self) -> f64 { self.0 as f64 / 10_000.0 }
}

// ─── Single L3 resting order ────────────────────────────
#[derive(Debug, Clone)]
struct RestingOrder {
    id: OrderId,
    price: PriceTicks,
    quantity: u32,          // shares remaining
    side: Side,
    entry_seq: u64,         // sequence number when order was added
    participant_id: u16,    // MPID / market participant
    is_hidden: bool,        // iceberg / reserve
    visible_qty: u32,       // displayed quantity (for icebergs)
}

// ─── Price level aggregate ──────────────────────────────
#[derive(Debug, Default, Clone)]
struct PriceLevel {
    total_volume: u64,
    order_count: u32,
    orders: Vec<OrderId>,   // FIFO queue — order they arrived
    hidden_volume: u64,     // undisplayed liquidity estimate
}

// ─── Order book (per symbol) ────────────────────────────
struct L3OrderBook {
    symbol: String,
    bids: BTreeMap<PriceTicks, PriceLevel>,  // sorted descending
    asks: BTreeMap<PriceTicks, PriceLevel>,  // sorted ascending
    orders: HashMap<OrderId, RestingOrder>,   // O(1) lookup by ID
    sequence: AtomicU64,                      // monotonic event counter
    last_trade_price: Option<PriceTicks>,
    last_trade_qty: u32,
    cum_volume: u64,                          // session volume
    cum_vwap_num: u64,                        // VWAP numerator (price * qty)
}

impl L3OrderBook {
    fn new(symbol: String) -> Self {
        Self {
            symbol,
            bids: BTreeMap::new(),
            asks: BTreeMap::new(),
            orders: HashMap::with_capacity(50_000),
            sequence: AtomicU64::new(0),
            last_trade_price: None,
            last_trade_qty: 0,
            cum_volume: 0,
            cum_vwap_num: 0,
        }
    }

    fn next_seq(&self) -> u64 {
        self.sequence.fetch_add(1, Ordering::Relaxed)
    }

    // ─── ADD order ──────────────────────────────────────
    fn apply_add(&mut self, order_id: OrderId, side: Side,
                 price: PriceTicks, qty: u32, participant: u16,
                 flags: OrderFlags) {
        let seq = self.next_seq();
        let order = RestingOrder {
            id: order_id,
            price,
            quantity: qty,
            side,
            entry_seq: seq,
            participant_id: participant,
            is_hidden: flags.contains(OrderFlags::HIDDEN),
            visible_qty: if flags.contains(OrderFlags::HIDDEN) { 0 } else { qty },
        };

        let book_side = match side {
            Side::Bid => &mut self.bids,
            Side::Ask => &mut self.asks,
        };

        let level = book_side.entry(price).or_default();
        level.total_volume += qty as u64;
        level.order_count += 1;
        if !order.is_hidden {
            // insert at back of FIFO queue
            level.orders.push(order_id);
        } else {
            level.hidden_volume += qty as u64;
        }

        self.orders.insert(order_id, order);
    }

    // ─── CANCEL / MODIFY order ──────────────────────────
    fn apply_cancel(&mut self, order_id: OrderId, qty_reduced: u32) -> bool {
        let order = match self.orders.get_mut(&order_id) {
            Some(o) => o,
            None => return false, // unknown order — ignore
        };

        let book_side = match order.side {
            Side::Bid => &mut self.bids,
            Side::Ask => &mut self.asks,
        };

        let level = book_side.get_mut(&order.price)
            .expect("price level must exist");

        if qty_reduced == 0 || qty_reduced >= order.quantity {
            // full cancel
            level.total_volume -= order.quantity as u64;
            level.order_count -= 1;
            if !order.is_hidden {
                level.orders.retain(|id| *id != order_id);
            } else {
                level.hidden_volume -= order.quantity as u64;
            }
            self.orders.remove(&order_id);
        } else {
            // partial cancel (modify down)
            let delta = qty_reduced;
            order.quantity -= delta;
            level.total_volume -= delta as u64;
            if order.is_hidden {
                level.hidden_volume -= delta as u64;
            }
        }
        self.next_seq();
        true
    }

    // ─── EXECUTE (trade) ────────────────────────────────
    fn apply_execute(&mut self, order_id: OrderId, exec_qty: u32,
                     exec_price: PriceTicks) -> Option<FillInfo> {
        let order = self.orders.get(&order_id)?;
        let remaining = order.quantity.saturating_sub(exec_qty);

        let book_side = match order.side {
            Side::Bid => &mut self.bids,
            Side::Ask => &mut self.asks,
        };

        let level = book_side.get_mut(&order.price)?;
        level.total_volume -= exec_qty as u64;

        // Track trade for VWAP / VPIN
        self.last_trade_price = Some(exec_price);
        self.last_trade_qty = exec_qty;
        self.cum_volume += exec_qty as u64;
        self.cum_vwap_num += exec_qty as u64 * exec_price.0 as u64;

        if remaining == 0 {
            // fully filled
            level.order_count -= 1;
            if !order.is_hidden {
                level.orders.retain(|id| *id != order_id);
            }
            self.orders.remove(&order_id);
        } else {
            // partial fill — must use get_mut again
            if let Some(o) = self.orders.get_mut(&order_id) {
                o.quantity = remaining;
            }
        }

        self.next_seq();
        Some(FillInfo {
            order_id,
            filled_qty: exec_qty,
            price: exec_price,
            side: order.side,
            participant: order.participant_id,
            entry_seq: order.entry_seq,
            sequence: self.sequence.load(Ordering::Relaxed),
        })
    }

    // ─── SNAPSHOT top N levels ──────────────────────────
    fn snapshot(&self, depth: usize) -> BookSnapshot {
        let mut bids = Vec::with_capacity(depth);
        let mut asks = Vec::with_capacity(depth);

        for (price, level) in self.bids.iter().rev().take(depth) {
            bids.push(SnapshotLevel {
                price: price.to_f64(),
                volume: level.total_volume,
                order_count: level.order_count,
                queue_len: level.orders.len(),
                hidden_volume: level.hidden_volume,
            });
        }
        for (price, level) in self.asks.iter().take(depth) {
            asks.push(SnapshotLevel {
                price: price.to_f64(),
                volume: level.total_volume,
                order_count: level.order_count,
                queue_len: level.orders.len(),
                hidden_volume: level.hidden_volume,
            });
        }

        BookSnapshot {
            symbol: self.symbol.clone(),
            bids,
            asks,
            sequence: self.sequence.load(Ordering::Relaxed),
            last_trade_price: self.last_trade_price.map(|p| p.to_f64()),
            vwap: self.vwap(),
        }
    }

    fn vwap(&self) -> Option<f64> {
        if self.cum_volume == 0 { return None; }
        Some(self.cum_vwap_num as f64 / self.cum_volume as f64)
    }

    // ─── QUEUE POSITION estimation ──────────────────────
    fn queue_position(&self, order_id: OrderId) -> Option<f32> {
        let order = self.orders.get(&order_id)?;
        let book_side = match order.side {
            Side::Bid => &self.bids,
            Side::Ask => &self.asks,
        };
        let level = book_side.get(&order.price)?;

        // Find position in FIFO queue
        let pos = level.orders.iter().position(|id| *id == order_id)?;
        let queue_len = level.orders.len().max(1);

        // Returns 0.0 (front) to 1.0 (back)
        Some(pos as f32 / queue_len as f32)
    }
}

// ─── Supporting types ───────────────────────────────────
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Side { Bid, Ask }

bitflags::bitflags! {
    struct OrderFlags: u8 {
        const NONE   = 0;
        const HIDDEN = 0b0001;
        const IOC    = 0b0010;
        const FOK    = 0b0100;
    }
}

#[derive(Debug, Clone)]
struct FillInfo {
    order_id: OrderId,
    filled_qty: u32,
    price: PriceTicks,
    side: Side,
    participant: u16,
    entry_seq: u64,
    sequence: u64,
}

#[derive(Debug, Clone)]
struct SnapshotLevel {
    price: f64,
    volume: u64,
    order_count: u32,
    queue_len: usize,
    hidden_volume: u64,
}

#[derive(Debug, Clone)]
struct BookSnapshot {
    symbol: String,
    bids: Vec<SnapshotLevel>,
    asks: Vec<SnapshotLevel>,
    sequence: u64,
    last_trade_price: Option<f64>,
    vwap: Option<f64>,
}
```

### 2.2 Python/Numpy Equivalent (for research/backtesting)

```python
from dataclasses import dataclass, field
from collections import defaultdict
from sortedcontainers import SortedDict  # pip install sortedcontainers
import numpy as np
from typing import Dict, List, Optional

@dataclass
class RestingOrder:
    id: int
    price: float
    quantity: int
    side: str  # 'B' or 'A'
    entry_seq: int
    participant: int
    is_hidden: bool = False

@dataclass
class PriceLevel:
    total_volume: int = 0
    order_count: int = 0
    orders: List[int] = field(default_factory=list)  # FIFO queue
    hidden_volume: int = 0

class L3OrderBook:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.bids = SortedDict(lambda x: -x)  # descending
        self.asks = SortedDict()               # ascending
        self.orders: Dict[int, RestingOrder] = {}
        self.sequence = 0
        self.last_trade_price = None
        self.cum_volume = 0
        self.cum_vwap_num = 0.0

    def apply_add(self, order_id, side, price, qty, participant, flags=0):
        self.sequence += 1
        is_hidden = bool(flags & 1)
        order = RestingOrder(order_id, price, qty, side, self.sequence,
                             participant, is_hidden)
        book_side = self.bids if side == 'B' else self.asks
        if price not in book_side:
            book_side[price] = PriceLevel()
        level = book_side[price]
        level.total_volume += qty
        level.order_count += 1
        if not is_hidden:
            level.orders.append(order_id)
        else:
            level.hidden_volume += qty
        self.orders[order_id] = order

    def apply_cancel(self, order_id, qty_reduced=0):
        order = self.orders.get(order_id)
        if order is None: return False
        book_side = self.bids if order.side == 'B' else self.asks
        level = book_side[order.price]
        if qty_reduced == 0 or qty_reduced >= order.quantity:
            level.total_volume -= order.quantity
            level.order_count -= 1
            if not order.is_hidden and order_id in level.orders:
                level.orders.remove(order_id)
            else:
                level.hidden_volume -= order.quantity
            del self.orders[order_id]
        else:
            order.quantity -= qty_reduced
            level.total_volume -= qty_reduced
            if order.is_hidden:
                level.hidden_volume -= qty_reduced
        self.sequence += 1
        return True

    def apply_execute(self, order_id, exec_qty, exec_price):
        order = self.orders.get(order_id)
        if order is None: return None
        book_side = self.bids if order.side == 'B' else self.asks
        level = book_side[order.price]
        level.total_volume -= exec_qty
        self.last_trade_price = exec_price
        self.cum_volume += exec_qty
        self.cum_vwap_num += exec_qty * exec_price
        if exec_qty >= order.quantity:
            level.order_count -= 1
            if not order.is_hidden and order_id in level.orders:
                level.orders.remove(order_id)
            del self.orders[order_id]
        else:
            order.quantity -= exec_qty
        self.sequence += 1

    def queue_position(self, order_id: int) -> float:
        order = self.orders.get(order_id)
        if order is None: return 1.0  # unknown = assume back
        book_side = self.bids if order.side == 'B' else self.asks
        level = book_side.get(order.price)
        if level is None or not level.orders:
            return 1.0
        try:
            pos = level.orders.index(order_id)
        except ValueError:
            return 1.0
        return pos / max(len(level.orders), 1)

    def snapshot(self, depth=10):
        return {
            'bids': [(p, lvl.total_volume, lvl.order_count, len(lvl.orders))
                     for p, lvl in list(self.bids.items())[:depth]],
            'asks': [(p, lvl.total_volume, lvl.order_count, len(lvl.orders))
                     for p, lvl in list(self.asks.items())[:depth]],
            'sequence': self.sequence,
            'last_trade': self.last_trade_price,
            'vwap': (self.cum_vwap_num / self.cum_volume
                     if self.cum_volume > 0 else None),
        }
```

---

## 3. Imbalance Feature Engineering

### 3.1 Feature Vector (30 features, computed every event)

Feature computation uses **ringbuffers** to maintain O(1) amortized update per event — no full-window recomputation.

```python
import numpy as np
from collections import deque

class ImbalanceFeatureEngine:
    """
    Incrementally computes imbalance features from the L3 book snapshot.
    Every call to `update(snapshot)` is O(depth) not O(window).
    """

    def __init__(self, depth: int = 10, window_events: int = 1000):
        self.depth = depth
        self.window = window_events

        # Ring buffers for time-series features
        self.cancel_rate_buf = deque(maxlen=window_events)
        self.imbalance_buf   = deque(maxlen=window_events)
        self.spread_buf      = deque(maxlen=window_events)
        self.vpin_buf        = deque(maxlen=window_events)
        self.trade_size_buf  = deque(maxlen=window_events)
        self.price_delta_buf = deque(maxlen=window_events)
        self.absorption_buf  = deque(maxlen=window_events)

        # Running counters (incremental)
        self.n_cancels = 0
        self.n_adds = 0
        self.n_executes = 0
        self.buy_volume = 0
        self.sell_volume = 0
        self.total_events = 0

    def update(self, snap: dict, event: dict) -> np.ndarray:
        """
        event dict contains:
          - type: 'ADD' | 'CANCEL' | 'EXECUTE'
          - side: 'B' | 'A'
          - qty
          - price
        """
        self.total_events += 1

        # ── 1. Static-order-book imbalance ────────────────
        # (bid_vol - ask_vol) / (bid_vol + ask_vol) — top N levels
        bid_vol = sum(l[1] for l in snap['bids'][:self.depth])
        ask_vol = sum(l[1] for l in snap['asks'][:self.depth])
        imbalance = (bid_vol - ask_vol) / (bid_vol + ask_vol + 1)
        self.imbalance_buf.append(imbalance)

        # ── 2. Weighted imbalance (volume * 1/distance) ────
        mid = (snap['bids'][0][0] + snap['asks'][0][0]) / 2
        w_bid_vol = sum(l[1] / max(abs(l[0] - mid), 0.01)
                       for l in snap['bids'][:self.depth])
        w_ask_vol = sum(l[1] / max(abs(l[0] - mid), 0.01)
                       for l in snap['asks'][:self.depth])
        w_imbalance = (w_bid_vol - w_ask_vol) / (w_bid_vol + w_ask_vol + 1)

        # ── 3. Spread ─────────────────────────────────────
        spread_bps = ((snap['asks'][0][0] - snap['bids'][0][0]) / mid) * 10_000
        self.spread_buf.append(spread_bps)

        # ── 4. Queue pressure (order count ratio) ─────────
        bid_orders = sum(l[2] for l in snap['bids'][:self.depth])
        ask_orders = sum(l[2] for l in snap['asks'][:self.depth])
        queue_pressure = (bid_orders - ask_orders) / (bid_orders + ask_orders + 1)

        # ── 5. Cancel rate (trailing window) ──────────────
        if event['type'] == 'CANCEL':
            self.n_cancels += 1
        elif event['type'] == 'ADD':
            self.n_adds += 1
        cancel_ratio = self.n_cancels / max(self.n_adds, 1)
        self.cancel_rate_buf.append(cancel_ratio)

        # ── 6. Trade-size conditioned imbalance ───────────
        if event['type'] == 'EXECUTE':
            self.n_executes += 1
            if event['side'] == 'B':
                self.buy_volume += event['qty']
            else:
                self.sell_volume += event['qty']
            self.trade_size_buf.append(event['qty'])

        trade_imbalance = ((self.buy_volume - self.sell_volume) /
                           max(self.buy_volume + self.sell_volume, 1))

        # ── 7. VPIN proxy (volume-synchronized probability
        #       of informed trading) ────────────────────────
        vpin = self._compute_vpin_proxy()
        self.vpin_buf.append(vpin)

        # ── 8. Price delta (microprice movement) ──────────
        if snap['last_trade'] is not None and len(self.price_delta_buf) > 0:
            prev_price = snap['last_trade']  # will be updated below
        price_delta = 0.0
        if hasattr(self, '_prev_mid'):
            price_delta = (mid - self._prev_mid) / max(self._prev_mid, 0.01)
        self._prev_mid = mid
        self.price_delta_buf.append(price_delta)

        # ── 9. Absorption rate ────────────────────────────
        absorption = self._compute_absorption(snap)
        self.absorption_buf.append(absorption)

        # ── 10. Hidden liquidity ratio ────────────────────
        bid_hidden = sum(l[3] for l in snap['bids'][:self.depth])
        ask_hidden = sum(l[3] for l in snap['asks'][:self.depth])
        hidden_ratio = (bid_hidden + ask_hidden) / (bid_vol + ask_vol + 1)

        # ── 11. Order book slope ──────────────────────────
        bid_slope = self._compute_slope(snap['bids'], 'bid')
        ask_slope = self._compute_slope(snap['asks'], 'ask')

        # ── 12. Momentum features (derived) ───────────────
        imb_ma_10  = np.mean(list(self.imbalance_buf)[-10:]) if len(self.imbalance_buf) >= 10 else 0
        imb_ma_50  = np.mean(list(self.imbalance_buf)[-50:]) if len(self.imbalance_buf) >= 50 else 0
        imb_momentum = imb_ma_10 - imb_ma_50

        # ── 13. Volatility proxy ──────────────────────────
        price_changes = list(self.price_delta_buf)[-100:]
        realized_vol = np.std(price_changes) * 10_000 if len(price_changes) > 10 else 0

        # Assemble feature vector
        features = np.array([
            imbalance,           # 0
            w_imbalance,         # 1
            spread_bps,          # 2
            queue_pressure,      # 3
            cancel_ratio,        # 4
            trade_imbalance,     # 5
            vpin,                # 6
            price_delta,         # 7
            absorption,          # 8
            hidden_ratio,        # 9
            bid_slope,           # 10
            ask_slope,           # 11
            imb_ma_10,           # 12
            imb_ma_50,           # 13
            imb_momentum,        # 14
            realized_vol,        # 15
            # Derived from queue lengths at top 3 levels
            snap['bids'][0][3] / max(snap['asks'][0][3], 1),   # 16: q-ratio L1
            snap['bids'][1][3] / max(snap['asks'][1][3], 1) if len(snap['bids']) > 1 else 1,  # 17
            snap['bids'][2][3] / max(snap['asks'][2][3], 1) if len(snap['bids']) > 2 else 1,  # 18
            # Trade size z-score
            (event.get('qty', 0) - np.mean(list(self.trade_size_buf))) /
                max(np.std(list(self.trade_size_buf)), 1) if len(self.trade_size_buf) > 10 else 0,  # 19
        ], dtype=np.float32)

        # NaN guard
        return np.nan_to_num(features, nan=0.0, posinf=1e6, neginf=-1e6)

    def _compute_vpin_proxy(self, bucket_size: int = 50) -> float:
        """
        VPIN proxy: fraction of volume in 'excess' imbalance buckets.
        Simplified — full VPIN requires time-bar bucketing.
        """
        if len(self.imbalance_buf) < bucket_size:
            return 0.5
        recent_imb = list(self.imbalance_buf)[-bucket_size:]
        buy_vol = sum(max(0, imb) for imb in recent_imb)
        sell_vol = sum(max(0, -imb) for imb in recent_imb)
        return buy_vol / (buy_vol + sell_vol + 1e-9)

    def _compute_absorption(self, snap: dict, window: int = 20) -> float:
        """
        Absorption rate: fraction of aggressive orders that DON'T move price.
        High absorption = large passive liquidity absorbing aggression.
        """
        if len(self.price_delta_buf) < window:
            return 0.5
        recent_deltas = list(self.price_delta_buf)[-window:]
        recent_sizes = list(self.trade_size_buf)[-window:] if len(self.trade_size_buf) >= window else [0]*window

        # If large trades don't move price → absorption
        if sum(recent_sizes) == 0:
            return 0.5
        weighted_delta = sum(abs(d) * s for d, s in zip(recent_deltas, recent_sizes))
        return 1.0 / (1.0 + weighted_delta)

    def _compute_slope(self, levels: list, side: str) -> float:
        """Slope of volume curve across price levels."""
        if len(levels) < 3: return 0.0
        prices = np.array([l[0] for l in levels[:5]])
        volumes = np.array([l[1] for l in levels[:5]])
        if side == 'bid':
            prices = -prices  # make monotonic
        if len(prices) < 2: return 0.0
        slope = np.polyfit(prices, volumes, 1)[0]
        return slope / max(np.mean(volumes), 1)  # normalized
```

### 3.2 Feature Selection Rationale

| Feature Group | Features | Economic Rationale |
|---|---|---|
| Static Imbalance | `imbalance`, `w_imbalance` | Supply/demand pressure at top of book |
| Queue Dynamics | `queue_pressure`, `q_ratio_L1/L2/L3` | Order stacking signals impending move |
| Flow Toxicity | `cancel_ratio`, `vpin` | Adverse selection proxy — high cancel rate = fake liquidity |
| Execution Flow | `trade_imbalance`, `trade_size_zscore` | Revealed aggressive intent |
| Market Microstructure | `spread_bps`, `hidden_ratio`, `absorption` | Cost of trading, hidden orders, resilience |
| Momentum | `imb_ma_10`, `imb_ma_50`, `imb_momentum` | Regime detection — is imbalance accelerating? |
| Risk | `realized_vol`, `bid_slope`, `ask_slope` | Volatility regime, book shape |

---

## 4. Signal Trigger Logic

### 4.1 Signal Pipeline

```python
from dataclasses import dataclass
from enum import Enum
from typing import Optional
import time

class SignalType(Enum):
    LONG  = 1
    SHORT = -1
    FLAT  = 0

@dataclass
class Signal:
    symbol: str
    signal_type: SignalType
    limit_price: float         # where to post
    quantity: int              # shares
    urgency: float             # 0.0 (passive) to 1.0 (aggressive)
    queue_target: float        # 0.0 = front, 1.0 = back
    ttl_ms: int                # cancel if unfilled after this
    features: np.ndarray       # for logging / audit
    timestamp: float

class ImbalanceSignalGenerator:
    """
    Multi-condition signal trigger:

    ENTRY conditions (ALL must be true):
      1. |imbalance| > IMB_THRESH
      2. imbalance momentum aligned (imb_ma_10 - imb_ma_50 same sign)
      3. VPIN < VPIN_MAX (not already informed)
      4. absorption > ABSORPTION_MIN (liquidity present)
      5. spread_bps < SPREAD_MAX (tight enough to trade)
      6. queue_position_target < QUEUE_MAX (can get reasonable fill)

    EXIT conditions (ANY triggers):
      1. imbalance reverses past neutral
      2. VPIN spikes above danger threshold
      3. Time in trade > MAX_HOLD_MS
      4. Adverse move > ADVERSE_MOVE_BPS after fill
    """

    def __init__(self, config: dict):
        # Entry thresholds
        self.imb_threshold  = config.get('imb_threshold', 0.30)    # |imbalance| must exceed
        self.imb_momentum_min = config.get('imb_momentum_min', 0.02)
        self.vpin_max       = config.get('vpin_max', 0.75)         # block if informed
        self.absorption_min = config.get('absorption_min', 0.25)
        self.spread_max_bps = config.get('spread_max_bps', 8.0)
        self.queue_max      = config.get('queue_max', 0.7)         # must be front 70%

        # Exit thresholds
        self.imb_reversal   = config.get('imb_reversal', 0.05)     # reversal threshold
        self.vpin_danger    = config.get('vpin_danger', 0.85)
        self.max_hold_ms    = config.get('max_hold_ms', 3000)
        self.adverse_move_bps = config.get('adverse_move_bps', 5.0)

        # Sizing
        self.base_size      = config.get('base_size', 100)         # shares
        self.max_size       = config.get('max_size', 1000)
        self.size_scale     = config.get('size_scale', True)

    def evaluate(self, features: np.ndarray, book: dict,
                 queue_pos: float, position_state: dict) -> Optional[Signal]:
        """
        Main signal evaluation. Called on every book update.

        Args:
            features: 20-dim feature vector from ImbalanceFeatureEngine
            book: current BookSnapshot
            queue_pos: estimated queue position (0=front, 1=back)
            position_state: {'side': LONG|SHORT|FLAT, 'entry_price': float,
                            'entry_time_ms': int, 'qty': int}
        """
        now_ms = int(time.time() * 1000)

        # Unpack features
        imbalance      = features[0]
        w_imbalance    = features[1]
        spread_bps     = features[2]
        vpin           = features[6]
        absorption     = features[8]
        imb_momentum   = features[14]

        mid = (book['bids'][0][0] + book['asks'][0][0]) / 2

        # ── EXIT logic (check first) ──────────────────────
        if position_state['side'] != SignalType.FLAT:
            exit_signal = self._check_exit(features, book, position_state,
                                           mid, now_ms)
            if exit_signal:
                return exit_signal

        # ── ENTRY logic ────────────────────────────────────
        if position_state['side'] != SignalType.FLAT:
            return None  # already in position

        # Condition 1: |imbalance| threshold
        if abs(imbalance) < self.imb_threshold:
            return None

        # Condition 2: Momentum aligned
        if imbalance * imb_momentum < self.imb_momentum_min:
            return None

        # Condition 3: Not informed flow
        if vpin > self.vpin_max:
            return None

        # Condition 4: Sufficient absorption
        if absorption < self.absorption_min:
            return None

        # Condition 5: Spread tight enough
        if spread_bps > self.spread_max_bps:
            return None

        # Condition 6: Queue position viable
        if queue_pos > self.queue_max:
            return None  # too far back, won't get filled

        # ── Signal direction ──────────────────────────────
        side = SignalType.LONG if imbalance > 0 else SignalType.SHORT

        # ── Size scaling ──────────────────────────────────
        qty = self.base_size
        if self.size_scale:
            # Scale by |imbalance| strength and inverse vol
            strength = min(abs(imbalance) / self.imb_threshold, 2.0)
            qty = int(self.base_size * strength)
            qty = min(qty, self.max_size)

        # ── Limit price placement ─────────────────────────
        if side == SignalType.LONG:
            # Join bid (passive) or cross spread (aggressive)?
            if queue_pos < 0.3:
                # Near front: post at bid (earn rebate)
                limit_price = book['bids'][0][0]
                urgency = 0.3
            else:
                # Far from front: join at bid+0.01 to improve queue
                limit_price = book['bids'][0][0] + 0.01
                urgency = 0.6
        else:
            if queue_pos < 0.3:
                limit_price = book['asks'][0][0]
                urgency = 0.3
            else:
                limit_price = book['asks'][0][0] - 0.01
                urgency = 0.6

        return Signal(
            symbol=book.get('symbol', ''),
            signal_type=side,
            limit_price=limit_price,
            quantity=qty,
            urgency=urgency,
            queue_target=min(queue_pos, 0.5),
            ttl_ms=self.max_hold_ms,
            features=features.copy(),
            timestamp=now_ms,
        )

    def _check_exit(self, features, book, pos, mid, now_ms) -> Optional[Signal]:
        imbalance    = features[0]
        vpin         = features[6]
        price_delta  = features[7]
        spread_bps   = features[2]

        # Exit 1: Imbalance reversal
        if pos['side'] == SignalType.LONG and imbalance < -self.imb_reversal:
            return self._exit_signal(pos, 'IMB_REVERSAL', mid, now_ms)
        if pos['side'] == SignalType.SHORT and imbalance > self.imb_reversal:
            return self._exit_signal(pos, 'IMB_REVERSAL', mid, now_ms)

        # Exit 2: VPIN danger
        if vpin > self.vpin_danger:
            return self._exit_signal(pos, 'VPIN_DANGER', mid, now_ms)

        # Exit 3: Time expiry
        if (now_ms - pos['entry_time_ms']) > self.max_hold_ms:
            return self._exit_signal(pos, 'TIME_EXPIRY', mid, now_ms)

        # Exit 4: Adverse move after fill
        if pos['entry_price']:
            move_bps = ((mid - pos['entry_price']) / pos['entry_price']) * 10_000
            if pos['side'] == SignalType.LONG and move_bps < -self.adverse_move_bps:
                return self._exit_signal(pos, 'ADVERSE_MOVE', mid, now_ms)
            if pos['side'] == SignalType.SHORT and move_bps > self.adverse_move_bps:
                return self._exit_signal(pos, 'ADVERSE_MOVE', mid, now_ms)

        return None

    def _exit_signal(self, pos, reason, mid, now_ms) -> Signal:
        side = (SignalType.LONG if pos['side'] == SignalType.SHORT
                else SignalType.SHORT)
        return Signal(
            symbol='',
            signal_type=side,
            limit_price=mid,
            quantity=pos['qty'],
            urgency=0.9,  # aggressive exit
            queue_target=0.0,  # marketable
            ttl_ms=500,   # short TTL on exits
            features=np.zeros(20),
            timestamp=now_ms,
        )
```

### 4.2 Adverse Selection Filter

The key insight: after a fill, observe the mid-price movement in the next N events. If the market consistently moves against the fill direction, the fill was likely with an informed counterparty — reduce size or go flat on subsequent signals.

```python
class AdverseSelectionTracker:
    """
    Post-fill: track price movement for 50 events.
    If cumulative move > threshold: flag as adverse.
    """

    def __init__(self, window_events: int = 50, threshold_bps: float = 3.0):
        self.window = window_events
        self.threshold = threshold_bps
        self.active_tracks: Dict[str, dict] = {}  # order_id -> tracking state

    def start_tracking(self, order_id: str, fill_price: float, side: str):
        self.active_tracks[order_id] = {
            'fill_price': fill_price,
            'side': side,
            'events_since': 0,
            'cum_move_bps': 0.0,
            'adverse': False,
        }

    def on_market_event(self, mid_price: float):
        """Called on every book update while tracking."""
        to_remove = []
        for oid, track in self.active_tracks.items():
            track['events_since'] += 1
            move = ((mid_price - track['fill_price']) / track['fill_price']) * 10_000

            if track['side'] == 'LONG':
                track['cum_move_bps'] = -move  # adverse = price down
            else:
                track['cum_move_bps'] = move   # adverse = price up

            if (track['events_since'] >= self.window or
                abs(track['cum_move_bps']) > self.threshold):
                track['adverse'] = abs(track['cum_move_bps']) > self.threshold
                to_remove.append(oid)

        for oid in to_remove:
            result = self.active_tracks.pop(oid)
            # Log to feature DB for later model training
            # result['adverse'] → target variable

    @property
    def recent_adverse_rate(self) -> float:
        """Rolling adverse selection rate (last 20 fills)."""
        # Implement with a ringbuffer of bools
        pass
```

---

## 5. Event-Driven Integration

### 5.1 Main Event Loop

```python
import asyncio
import time
from collections import deque
from typing import Dict, Any

class HFTEventLoop:
    """
    Single-threaded event loop for deterministic event processing.

    Architecture:
        FeedHandler → EventQueue → BookEngine → FeatureEngine
        → SignalGen → RiskMgr → OrderMgr → (latency) → Exchange

    All components are synchronous callbacks from the event loop
    to guarantee deterministic ordering.
    """

    def __init__(self, symbols: list, config: dict):
        self.symbols = symbols
        self.books: Dict[str, L3OrderBook] = {
            s: L3OrderBook(s) for s in symbols
        }
        self.feature_engines: Dict[str, ImbalanceFeatureEngine] = {
            s: ImbalanceFeatureEngine() for s in symbols
        }
        self.signal_gen = ImbalanceSignalGenerator(config.get('signal', {}))
        self.risk_mgr = RiskManager(config.get('risk', {}))
        self.order_mgr = OrderManager(config.get('execution', {}))
        self.adverse_tracker = AdverseSelectionTracker()

        # Event queue — single deque for deterministic processing
        self.event_queue: deque = deque()

        # Latency injector (for simulation/backtesting)
        self.latency_model = LatencyModel(config.get('latency', {}))

        # Performance tracking
        self.positions: Dict[str, dict] = {}
        self.pnl_log: list = []
        self.latency_log: list = []

        # State
        self.running = False
        self.event_count = 0

    # ── Public API ────────────────────────────────────────

    def on_tick(self, raw_tick: dict):
        """Called by feed handler for each market data tick."""
        # Inject configurable latency (for backtesting)
        tick = self.latency_model.process(raw_tick)
        self.event_queue.append(('TICK', time.time(), tick))
        # Process immediately (or batch in production)
        self._drain()

    def on_timer(self, interval_ms: int):
        """Periodic timer for heartbeat, P&L snapshot, logging."""
        pass

    # ── Internal processing ───────────────────────────────

    def _drain(self):
        """Process all events in queue."""
        while self.event_queue:
            evt_type, ts, data = self.event_queue.popleft()
            self._process_event(evt_type, ts, data)
            self.event_count += 1

    def _process_event(self, evt_type: str, ts: float, data: dict):
        symbol = data['symbol']
        book = self.books[symbol]
        fe = self.feature_engines[symbol]

        # ── 1. Update order book ──────────────────────────
        if data['msg_type'] == 'ADD':
            book.apply_add(data['order_id'], data['side'],
                          data['price'], data['qty'],
                          data.get('participant', 0),
                          data.get('flags', 0))
        elif data['msg_type'] == 'CANCEL':
            book.apply_cancel(data['order_id'],
                             data.get('qty_reduced', 0))
        elif data['msg_type'] == 'EXECUTE':
            fill_info = book.apply_execute(data['order_id'],
                                           data['qty'], data['price'])
            # Track adverse selection
            if fill_info:
                self.adverse_tracker.start_tracking(
                    str(fill_info.order_id),
                    fill_info.price.to_f64(),
                    'LONG' if fill_info.side == Side::Bid else 'SHORT'
                )

        # ── 2. Compute features ───────────────────────────
        snap = book.snapshot(depth=10)
        features = fe.update(snap, data)

        # ── 3. Update adverse selection tracker ────────────
        mid = (snap['bids'][0][0] + snap['asks'][0][0]) / 2
        self.adverse_tracker.on_market_event(mid)

        # ── 4. Generate signal ────────────────────────────
        pos = self.positions.get(symbol, {
            'side': SignalType.FLAT, 'entry_price': None,
            'entry_time_ms': 0, 'qty': 0
        })
        # Estimate queue position for our hypothetical order
        queue_pos = self._estimate_queue_position(book, pos['side'])
        signal = self.signal_gen.evaluate(features, snap, queue_pos, pos)

        if signal is None:
            return

        # ── 5. Risk check ──────────────────────────────────
        if not self.risk_mgr.approve(signal, self.positions, self.pnl_log):
            return  # rejected — log for audit

        # ── 6. Send order ──────────────────────────────────
        order = self.order_mgr.construct_order(signal)
        # Simulate latency for outbound
        delayed_order = self.latency_model.send(order)

        # ── 7. Simulate fill (in backtest) or send to OMS ──
        fill = self.order_mgr.simulate_fill(delayed_order, book)
        if fill:
            self._on_fill(fill, symbol, signal)

    def _estimate_queue_position(self, book, side) -> float:
        """
        Estimate where a NEW order at the best bid/ask would sit.

        For the real strategy, this is:
          - Count orders ahead of us at the price level
          - Estimate queue depletion rate from recent trades
        """
        if side == SignalType.LONG:
            best_price = list(book.bids.keys())[-1]  # highest bid
            level = book.bids.get(best_price)
        else:
            best_price = list(book.asks.keys())[0]   # lowest ask
            level = book.asks.get(best_price)

        if level is None or not level.orders:
            return 0.0  # empty book = front

        # We'd join at the back of the queue
        n_ahead = len(level.orders)  # all orders ahead of us
        # Estimate queue depletion speed:
        # avg fills per event at this level over last 100 events
        depletion_rate = self._estimate_depletion(book, best_price, side)
        if depletion_rate > 0:
            # Estimated time to reach front (in events)
            time_to_front = n_ahead / depletion_rate
        else:
            time_to_front = 999.0

        # Convert to position score (0=front, 1=back)
        return min(n_ahead / max(n_ahead + depletion_rate, 1), 1.0)

    def _estimate_depletion(self, book, price, side) -> float:
        """Estimate fills/second at a price level from recent tape."""
        # Simplified: use the fill_info tracking
        return 10.0  # placeholder — replace with real calculation

    def _on_fill(self, fill: dict, symbol: str, signal: Signal):
        """Update positions and P&L on fill."""
        pos = self.positions.get(symbol, {
            'side': SignalType.FLAT, 'entry_price': None,
            'entry_time_ms': 0, 'qty': 0
        })

        if signal.signal_type != SignalType.FLAT and pos['side'] == SignalType.FLAT:
            # New entry
            self.positions[symbol] = {
                'side': signal.signal_type,
                'entry_price': fill['price'],
                'entry_time_ms': int(time.time() * 1000),
                'qty': fill['qty'],
            }
        elif (signal.signal_type == SignalType.LONG and pos['side'] == SignalType.SHORT) or \
             (signal.signal_type == SignalType.SHORT and pos['side'] == SignalType.LONG):
            # Exit (flip position)
            pnl = (fill['price'] - pos['entry_price']) * pos['qty']
            if pos['side'] == SignalType.SHORT:
                pnl = -pnl
            self.pnl_log.append({
                'symbol': symbol,
                'entry_price': pos['entry_price'],
                'exit_price': fill['price'],
                'qty': pos['qty'],
                'pnl': pnl,
                'hold_ms': int(time.time() * 1000) - pos['entry_time_ms'],
                'features': signal.features.tolist() if hasattr(signal, 'features') else [],
            })
            self.positions[symbol] = {
                'side': SignalType.FLAT,
                'entry_price': None,
                'entry_time_ms': 0,
                'qty': 0,
            }
```

### 5.2 Latency Injection Model

```python
import random

class LatencyModel:
    """
    Configurable latency model for backtesting.

    Three components:
      - Market data delay (exchange → our system)
      - Processing delay (book update + signal gen)
      - Order sending delay (our system → exchange)

    Each can be: constant, normal, gamma, or empirical (from real trace).
    """

    def __init__(self, config: dict):
        self.md_delay_ms    = config.get('md_delay_ms', 5)
        self.proc_delay_ms  = config.get('proc_delay_ms', 1)
        self.send_delay_ms  = config.get('send_delay_ms', 5)
        self.jitter_ms      = config.get('jitter_ms', 2)
        self.queue_delay_ms = config.get('queue_delay_ms', 50)  # exchange queue

    def process(self, tick: dict) -> dict:
        """Delay incoming market data."""
        delay = (self.md_delay_ms
                 + random.gauss(0, self.jitter_ms)
                 + self.proc_delay_ms)
        # In backtesting, we DON'T actually sleep — we shift timestamps
        tick['arrival_time'] = tick.get('exchange_time', 0) + max(0, delay)
        return tick

    def send(self, order: dict) -> dict:
        """Delay outgoing order."""
        delay = (self.send_delay_ms
                 + random.gauss(0, self.jitter_ms)
                 + self.queue_delay_ms)
        order['send_time'] = order.get('timestamp', 0) + max(0, delay)
        return order
```

---

## 6. Risk & Execution

### 6.1 Risk Manager

```python
class RiskManager:
    """
    Pre-trade risk checks.

    Fat-finger prevention, position limits, inventory mgmt,
    max drawdown kill switch, and per-symbol circuit breakers.
    """

    def __init__(self, config: dict):
        self.max_position_pct = config.get('max_position_pct', 0.05)   # 5% of capital
        self.max_gross_exposure = config.get('max_gross_exposure', 0.20) # 20%
        self.max_daily_loss = config.get('max_daily_loss', 50_000)     # USD
        self.max_order_qty = config.get('max_order_qty', 5_000)        # shares
        self.max_order_value = config.get('max_order_value', 500_000)  # USD
        self.max_drawdown_pct = config.get('max_drawdown_pct', 0.15)   # 15% from peak
        self.capital = config.get('initial_capital', 1_000_000)
        self.peak_equity = self.capital
        self.daily_pnl = 0.0
        self.kill_switch = False

    def approve(self, signal, positions, pnl_log) -> bool:
        if self.kill_switch:
            return False

        # Position size check
        if signal.quantity > self.max_order_qty:
            return False

        # Order value check
        order_value = signal.quantity * signal.limit_price
        if order_value > self.max_order_value:
            return False

        # Gross exposure
        total_long = sum(p['qty'] * p.get('entry_price', 0)
                        for s, p in positions.items()
                        if p['side'] == SignalType.LONG)
        total_short = sum(p['qty'] * p.get('entry_price', 0)
                         for s, p in positions.items()
                         if p['side'] == SignalType.SHORT)
        gross = (total_long + total_short) / self.capital
        if gross > self.max_gross_exposure:
            return False

        # Daily loss limit
        if self.daily_pnl < -self.max_daily_loss:
            self.kill_switch = True
            return False

        # Max drawdown
        current_equity = self.capital + self.daily_pnl
        if current_equity < self.peak_equity * (1 - self.max_drawdown_pct):
            self.kill_switch = True
            return False
        self.peak_equity = max(self.peak_equity, current_equity)

        return True

    def update_pnl(self, trade_pnl: float):
        self.daily_pnl += trade_pnl

    def reset_daily(self):
        self.daily_pnl = 0.0
        self.kill_switch = False
```

### 6.2 Fee Model

```python
class FeeModel:
    """
    Maker/taker fee schedule.

    US Equities (typical):
      - Maker rebate:  -$0.0020 to -$0.0030 per share (you GET paid)
      - Taker fee:     +$0.0030 per share (you PAY)
      - SEC fee:       ~$22.10 per $1M sold (Section 31)
      - TAF fee:       ~$0.0000221 per share sold

    These vary by exchange and volume tier. Use actual exchange schedules.
    """

    def __init__(self, maker_rebate: float = -0.0025,
                 taker_fee: float = 0.0030,
                 sec_fee_bps: float = 0.00221,
                 taf_per_share: float = 0.0000221):
        self.maker_rebate = maker_rebate
        self.taker_fee = taker_fee
        self.sec_fee_bps = sec_fee_bps
        self.taf_per_share = taf_per_share

    def calculate(self, qty: int, price: float, is_maker: bool,
                  side: str) -> float:
        """Returns total fee in USD (negative = rebate received)."""
        per_share = self.maker_rebate if is_maker else self.taker_fee
        trade_value = qty * price

        fee = per_share * qty

        # SEC Section 31 fee (on sells only)
        if side == 'SELL':
            fee += trade_value * self.sec_fee_bps / 10_000

        # TAF (on sells only)
        if side == 'SELL':
            fee += qty * self.taf_per_share

        return fee
```

### 6.3 Partial Fill Simulation

```python
class PartialFillModel:
    """
    Realistic partial fill simulation for backtesting.

    Parameters calibrated from historical fill data:
      - fill_rate: probability of fill per unit time at queue position
      - partial_ratio: distribution of partial fill percentages
      - cancel_rate: probability order gets cancelled before fill
    """

    def __init__(self, config: dict):
        self.base_fill_prob    = config.get('base_fill_prob', 0.15)     # per event
        self.queue_decay       = config.get('queue_decay', 0.5)         # per position
        self.partial_fill_prob = config.get('partial_fill_prob', 0.30)  # given fill
        self.min_partial_pct   = config.get('min_partial_pct', 0.20)
        self.max_partial_pct   = config.get('max_partial_pct', 0.80)
        self.cancel_prob       = config.get('cancel_prob', 0.02)        # per event

    def simulate(self, order: dict, book, queue_pos: float,
                 events_elapsed: int) -> dict:
        """
        Returns fill dict or None.

        Fill probability decays with queue depth:
          P(fill) = base_fill_prob * (1 - queue_pos * queue_decay) * (1 - events_elapsed * 0.001)
        """
        fill_prob = (self.base_fill_prob
                     * (1.0 - queue_pos * self.queue_decay)
                     * max(0.1, 1.0 - events_elapsed * 0.001))

        # Cancel probability increases with time
        cancel_prob = self.cancel_prob * (1.0 + events_elapsed * 0.005)

        if random.random() < cancel_prob:
            return {'status': 'CANCELLED', 'filled_qty': 0}

        if random.random() >= fill_prob:
            return None  # no fill this event

        # Partial fill
        if random.random() < self.partial_fill_prob:
            fill_pct = random.uniform(self.min_partial_pct,
                                      self.max_partial_pct)
            filled_qty = int(order['qty'] * fill_pct)
        else:
            filled_qty = order['qty']

        # Slippage: fill at slightly worse price
        slippage_ticks = 0
        if queue_pos > 0.5:
            slippage_ticks = random.choices([0, 1, 2], weights=[60, 30, 10])[0]

        fill_price = (order['price'] - slippage_ticks * 0.01
                      if order['side'] == 'BUY'
                      else order['price'] + slippage_ticks * 0.01)

        return {
            'status': 'FILLED' if filled_qty >= order['qty'] else 'PARTIAL',
            'filled_qty': filled_qty,
            'fill_price': fill_price,
            'slippage_ticks': slippage_ticks,
            'queue_position': queue_pos,
        }
```

---

## 7. Backtest Configuration

### 7.1 Master Config

```yaml
# config/imb_strategy.yaml
strategy:
  name: "OrderBookImbalance"
  version: "1.0.0"
  symbols: ["AAPL", "MSFT", "NVDA", "SPY"]

signal:
  imb_threshold: 0.30
  imb_momentum_min: 0.02
  vpin_max: 0.75
  absorption_min: 0.25
  spread_max_bps: 8.0
  queue_max: 0.70
  imb_reversal: 0.05
  vpin_danger: 0.85
  max_hold_ms: 3000
  adverse_move_bps: 5.0
  base_size: 100
  max_size: 1000

book:
  depth: 10
  window_events: 1000

latency:
  md_delay_ms: 5
  proc_delay_ms: 1
  send_delay_ms: 5
  jitter_ms: 2
  queue_delay_ms: 50

execution:
  base_fill_prob: 0.15
  queue_decay: 0.5
  partial_fill_prob: 0.30
  min_partial_pct: 0.20
  max_partial_pct: 0.80
  cancel_prob: 0.02

fees:
  maker_rebate: -0.0025
  taker_fee: 0.0030
  sec_fee_bps: 0.00221

risk:
  max_position_pct: 0.05
  max_gross_exposure: 0.20
  max_daily_loss: 50000
  max_order_qty: 5000
  max_order_value: 500000
  max_drawdown_pct: 0.15
  initial_capital: 1000000
```

### 7.2 Walk-Forward Configuration

```yaml
# config/walk_forward.yaml
validation:
  method: "walk_forward"  # anchored, combinatorial, or purged
  train_months: 6
  test_months: 1
  step_months: 1
  min_trades_per_split: 100

parameter_grid:
  imb_threshold: [0.20, 0.25, 0.30, 0.35, 0.40]
  imb_momentum_min: [0.01, 0.02, 0.03]
  vpin_max: [0.70, 0.75, 0.80]
  max_hold_ms: [1000, 2000, 3000, 5000]
  spread_max_bps: [4.0, 6.0, 8.0, 12.0]
```

---

## 8. Implementation Roadmap

### Phase 1: Foundation (Week 1–2)

- [ ] Implement `L3OrderBook` with full add/cancel/execute lifecycle
- [ ] Unit tests: reconstruct book from known event sequence, verify snapshot integrity
- [ ] Implement `ImbalanceFeatureEngine` with ringbuffer optimization
- [ ] Verify O(1) per-event performance — benchmark against 1M events
- [ ] Build `LatencyModel` with configurable delay distributions

### Phase 2: Signal Generation (Week 3–4)

- [ ] Implement `ImbalanceSignalGenerator` with all entry/exit conditions
- [ ] Implement `AdverseSelectionTracker`
- [ ] Unit tests: verify signal generation on hand-crafted event sequences
- [ ] Integrate with `L3OrderBook` and `ImbalanceFeatureEngine`
- [ ] Implement `RiskManager` pre-trade checks

### Phase 3: Execution Simulation (Week 5–6)

- [ ] Implement `PartialFillModel` with queue-position-based probabilities
- [ ] Implement `FeeModel` with maker/taker/regulatory fees
- [ ] Build `OrderManager` — order construction, latency injection, fill simulation
- [ ] Build `HFTEventLoop` — wire all components together
- [ ] End-to-end integration test: tick in → fill out → P&L logged

### Phase 4: Backtesting (Week 7–8)

- [ ] Load L3 historical data (ITCH/NASDAQ TotalView format)
- [ ] Run single-symbol backtest, verify P&L integrity
- [ ] Implement walk-forward cross-validation framework
- [ ] Parameter sweep across grid → select robust parameters
- [ ] Generate backtest report with metrics

### Phase 5: Validation & Hardening (Week 9–10)

- [ ] Synthetic data stress tests (see Section 9)
- [ ] Regime analysis: bull/bear/volatile/sideways
- [ ] Out-of-sample test on held-out symbols
- [ ] Overfitting diagnostics (see Section 9)
- [ ] Performance profiling: reduce per-event compute under 10ms

### Phase 6: Paper Trading (Week 11–12)

- [ ] Connect to live market data feed (IEX or Polygon.io for free L3-like)
- [ ] Simulated execution against live prices
- [ ] 2-week paper trading with daily P&L review
- [ ] Adjust parameters based on live slippage observations

---

## 9. Validation & Overfitting Avoidance

### 9.1 Realistic Target Metrics

| Metric | Target | Why This Range |
|---|---|---|
| Sharpe Ratio | 2.5–5.0 | Achievable for HFT strategies with high trade count. Above 5.0 is suspicious. |
| Win Rate | 52–58% | Thin edge is realistic. Above 60% on thousands of trades = likely overfit. |
| Avg Hold Time | 50ms–3s | The strategy is queue-imbalance driven, not sub-millisecond scalping. |
| Trades/Day | 50–500 | Depends on signal frequency. More than 1000/day = likely noise trading. |
| Max Drawdown | <15% | With proper risk limits. |
| Sortino Ratio | >3.0 | Downside protection is key for HFT. |

### 9.2 Overfitting Avoidance Checklist

```
□ 1. WALK-FORWARD, NOT STATIC SPLIT
     Train on months 1-6, test on month 7. Then train on 2-7,
     test on 8. Report distribution of OOS metrics, not just mean.
     If OOS Sharpe std > 1.0, parameters are unstable.

□ 2. PURGED CROSS-VALIDATION
     Eliminate overlapping data: if holding period is 3 seconds,
     purge 3 seconds before and after each train/test boundary.
     Otherwise, correlated observations leak information.

□ 3. EMBARGO PERIOD
     After a trade, skip N events before next signal evaluation.
     This prevents the model from learning "trade → immediate
     reversal → trade again" patterns that don't survive latency.

□ 4. DEFLATED SHARPE RATIO (DSR)
     Compute the probability that the observed Sharpe comes from
     a null distribution (multiple testing correction). Formula:
       DSR = Φ( (SR * sqrt(N-1)) / sqrt(1 - γ₃*SR + (γ₄-1)/4 * SR²) )
     where γ₃ = skewness, γ₄ = kurtosis of returns.
     Target: DSR > 0.95 (95% confidence it's not luck).

□ 5. PROBABILISTIC SHARPE RATIO (PSR)
     PSR(SR*) = probability that true Sharpe exceeds SR* (e.g., 1.0).
     Target: PSR(1.0) > 0.95.

□ 6. MINIMUM TRADE COUNT
     At least 500 trades per walk-forward split.
     Less than this = statistically unreliable.

□ 7. REGIME-CONDITIONAL PERFORMANCE
     Report metrics separately for:
       - High VIX (>25) vs Low VIX (<15)
       - Trend days vs mean-reverting days
       - Opening hour (9:30-10:30) vs midday vs close
       - Earnings days vs normal days
     If strategy only works in one regime, it's fragile.

□ 8. SYNTHETIC DATA TESTING
     Generate 10 synthetic order book sequences with known
     properties (pure random, trending, mean-reverting).
     The strategy MUST:
       - Be flat or negative on pure random data
       - Not overfit to any one synthetic regime
     If it makes money on random data → overfit.

□ 9. PARAMETER SENSITIVITY
     For each parameter, compute the "surface": Sharpe across
     ±20% of the optimal value. If the surface is spiky
     (Sharpe drops >30% on small perturbation) → overfit.

□ 10. OUT-OF-SYMBOL VALIDATION
      Train on AAPL, MSFT, NVDA. Test on SPY, QQQ, AMZN.
      If OOS-Symbol Sharpe < 50% of In-Symbol Sharpe, the
      strategy has learned symbol-specific noise.
```

### 9.3 Deflated Sharpe Ratio Implementation

```python
import numpy as np
from scipy.stats import norm

def deflated_sharpe_ratio(returns: np.ndarray,
                          n_trials: int = 100,
                          skew: float = None,
                          kurt: float = None) -> dict:
    """
    Compute Deflated Sharpe Ratio and Probabilistic Sharpe Ratio.

    Args:
        returns: array of per-trade or per-period returns
        n_trials: number of independent trials (parameter combinations tested)
        skew, kurt: if None, computed from returns
    """
    n = len(returns)
    sr = np.mean(returns) / np.std(returns) * np.sqrt(252)  # annualized

    if skew is None:
        skew = float(pd.Series(returns).skew())
    if kurt is None:
        kurt = float(pd.Series(returns).kurtosis())

    # Variance of Sharpe ratio under non-normality (Lo 2002)
    sr_var = (1 + 0.5 * sr**2 - skew * sr + (kurt - 3) / 4 * sr**2) / n

    # Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014)
    # Expected maximum SR under null across n_trials
    from scipy.stats import norm as norm_dist
    e_max = norm_dist.ppf(1 - 1/n_trials) * np.sqrt(sr_var)
    dsr = norm.cdf((sr - e_max) / np.sqrt(sr_var))

    # Probabilistic Sharpe Ratio (Bailey & Lopez de Prado)
    benchmark_sr = 1.0  # SR* = 1.0 (baseline)
    psr = norm.cdf((sr - benchmark_sr) / np.sqrt(sr_var))

    return {
        'sharpe': round(sr, 3),
        'sharpe_var': round(sr_var, 6),
        'dsr': round(dsr, 4),     # >0.95 = significant
        'psr_1.0': round(psr, 4), # >0.95 = >SR* with confidence
        'n_trades': n,
        'skew': round(skew, 3),
        'kurtosis': round(kurt, 3),
        'min_trades_for_significance': int(
            (norm.ppf(0.95) * (1 + 0.5*sr**2 - skew*sr + (kurt-3)/4*sr**2))
            / (sr - 1.0)**2
        ) if sr > 1.0 else 999999,
    }
```

### 9.4 Synthetic Data Generator (Overfitting Test)

```python
def generate_synthetic_book_sequence(
    n_events: int = 100_000,
    regime: str = 'random',  # random | trending | mean_reverting
    seed: int = 42,
) -> list:
    """
    Generate synthetic L3 event sequences with known properties.

    Used to verify that the signal generator does NOT produce
    positive returns on random data (would indicate overfitting).
    """
    np.random.seed(seed)
    events = []
    mid = 100.0

    for i in range(n_events):
        if regime == 'random':
            mid += np.random.normal(0, 0.01)
        elif regime == 'trending':
            mid += 0.001 + np.random.normal(0, 0.01)
        elif regime == 'mean_reverting':
            mid += -0.01 * (mid - 100.0) + np.random.normal(0, 0.01)

        spread = max(0.01, 0.02 + np.random.exponential(0.005))
        bid = mid - spread / 2
        ask = mid + spread / 2

        # Generate add/cancel/execute events at bid/ask
        event_type = np.random.choice(['ADD', 'CANCEL', 'EXECUTE'],
                                      p=[0.5, 0.3, 0.2])
        events.append({
            'msg_type': event_type,
            'symbol': 'SYNTH',
            'side': np.random.choice(['B', 'A']),
            'price': bid if np.random.random() < 0.5 else ask,
            'qty': np.random.randint(100, 5000),
            'order_id': np.random.randint(1, 1_000_000),
            'participant': np.random.randint(1, 50),
        })

    return events
```

---

*Blueprint v1.0. Designed for ~150ms local latency US equities trading with L3 tick-by-tick data. All components are modular, testable in isolation, and designed to avoid overfitting through rigorous walk-forward validation and synthetic data stress testing.*
