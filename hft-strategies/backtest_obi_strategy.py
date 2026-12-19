"""
Order Book Imbalance & Queue Dynamics — Backtest
=================================================
Implements the signal pipeline from the OBI blueprint:
  L3OrderBook → ImbalanceFeatureEngine → SignalGenerator → Simulation

Runs on existing SBIN_real.parquet (5-sec LOB data).
"""
import os, sys
import numpy as np
import pandas as pd
from collections import deque
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

# ── Config ────────────────────────────────────────────────
TICK_SIZE = 0.05
TICK_VALUE = 15.0
COMMISSION = 0.05
SLIPPAGE_BPS = 5

# ── Imbalance Feature Engine (from blueprint) ─────────────
class ImbalanceFeatureEngine:
    def __init__(self, depth=3, window_events=500):
        self.depth = depth
        self.window = window_events
        self.imbalance_buf   = deque(maxlen=window_events)
        self.vpin_buf        = deque(maxlen=window_events)
        self.trade_size_buf  = deque(maxlen=window_events)
        self.price_delta_buf = deque(maxlen=window_events)
        self.cancel_rate_buf = deque(maxlen=window_events)
        self.absorption_buf  = deque(maxlen=window_events)
        self.n_cancels = 0
        self.n_adds = 0
        self.buy_volume = 0
        self.sell_volume = 0
        self._prev_mid = None
        self.total_events = 0

    def update(self, row) -> np.ndarray:
        self.total_events += 1
        # Bid/ask sizes from LOB columns
        bid_vol = row.get("bid_size_l0", 500) + row.get("bid_size_l1", 300) + row.get("bid_size_l2", 200)
        ask_vol = row.get("ask_size_l0", 500) + row.get("ask_size_l1", 300) + row.get("ask_size_l2", 200)
        imbalance = (bid_vol - ask_vol) / max(bid_vol + ask_vol, 1)
        self.imbalance_buf.append(imbalance)

        mid = (row["bid"] + row["ask"]) / 2

        # Spread in bps
        spread_bps = ((row["ask"] - row["bid"]) / max(mid, 0.01)) * 10000

        # VPIN proxy
        vpin = self._vpin()
        self.vpin_buf.append(vpin)

        # Trade volume tracking
        trade_sz = row.get("trade_size", 0)
        side = row.get("trade_side", "M")
        if trade_sz > 0:
            self.trade_size_buf.append(trade_sz)
            if side == "B":
                self.buy_volume += trade_sz
            elif side == "A":
                self.sell_volume += trade_sz
        trade_imb = ((self.buy_volume - self.sell_volume) /
                     max(self.buy_volume + self.sell_volume, 1))

        # Price delta
        price_delta = 0.0
        if self._prev_mid is not None and self._prev_mid > 0:
            price_delta = (mid - self._prev_mid) / self._prev_mid
        self._prev_mid = mid
        self.price_delta_buf.append(price_delta)

        # Absorption: large trades that DON'T move price
        absorption = 0.5
        if len(self.price_delta_buf) >= 20 and len(self.trade_size_buf) >= 20:
            deltas = list(self.price_delta_buf)[-20:]
            sizes  = list(self.trade_size_buf)[-20:]
            w_delta = sum(abs(d)*s for d,s in zip(deltas, sizes))
            absorption = 1.0 / max(1.0 + w_delta * 100, 0.1)
        self.absorption_buf.append(absorption)

        # Cancel rate (approximated: if trade_size = 0, treat as cancel-like event)
        if trade_sz == 0:
            self.n_cancels += 1
        else:
            self.n_adds += 1
        cancel_ratio = self.n_cancels / max(self.n_adds, 1)

        # Momentum features
        imb_list = list(self.imbalance_buf)
        imb_ma_10 = np.mean(imb_list[-10:]) if len(imb_list) >= 10 else 0
        imb_ma_50 = np.mean(imb_list[-50:]) if len(imb_list) >= 50 else 0
        imb_momentum = imb_ma_10 - imb_ma_50

        # Realized vol
        deltas = list(self.price_delta_buf)[-100:]
        realized_vol = np.std(deltas) * 10000 if len(deltas) > 10 else 0

        # Queue pressure: bid order count vs ask
        q_ratio = bid_vol / max(ask_vol, 1)

        features = np.array([
            imbalance,       # 0
            spread_bps,      # 1
            vpin,            # 2
            trade_imb,       # 3
            price_delta,     # 4
            absorption,      # 5
            cancel_ratio,    # 6
            imb_ma_10,       # 7
            imb_ma_50,       # 8
            imb_momentum,    # 9
            realized_vol,    # 10
            q_ratio,         # 11
        ], dtype=np.float32)
        return np.nan_to_num(features, nan=0.0, posinf=1e6, neginf=-1e6)

    def _vpin(self):
        if len(self.imbalance_buf) < 50:
            return 0.5
        recent = list(self.imbalance_buf)[-50:]
        buy = sum(max(0, x) for x in recent)
        sell = sum(max(0, -x) for x in recent)
        return buy / max(buy + sell, 1e-9)


# ── Signal Generator (from blueprint) ─────────────────────
class ImbalanceSignalGenerator:
    def __init__(self, config=None):
        cfg = config or {}
        self.imb_percentile  = cfg.get('imb_percentile', 0.60)      # P60 → many more entries
        self.imb_abs_min     = cfg.get('imb_abs_min', 0.03)         # lower floor
        self.imb_history     = deque(maxlen=500)
        self.vpin_max        = cfg.get('vpin_max', 0.85)            # relaxed
        self.absorption_min  = cfg.get('absorption_min', 0.10)      # relaxed
        self.spread_max_bps  = cfg.get('spread_max_bps', 25.0)      # wider tolerance
        self.imb_reversal    = cfg.get('imb_reversal', 0.10)        # need stronger reversal
        self.vpin_danger     = cfg.get('vpin_danger', 0.90)
        self.max_hold_ticks  = cfg.get('max_hold_ticks', 30)        # longer hold
        self.adverse_move_bps = cfg.get('adverse_move_bps', 25.0)   # wider stop (spread-adjusted)
        self.take_profit_bps = cfg.get('take_profit_bps', 35.0)     # wider target → R:R ~1.4:1
        self.trailing_stop_bps = cfg.get('trailing_stop_bps', 10.0) # wider trail
        self.base_size       = cfg.get('base_size', 20)
        self.max_size        = cfg.get('max_size', 60)
        self.cooldown_ticks  = cfg.get('cooldown_ticks', 3)
        self.require_momentum = cfg.get('require_momentum', False)  # now optional

    def _get_dynamic_threshold(self):
        if len(self.imb_history) < 50:
            return self.imb_abs_min
        return max(self.imb_abs_min,
                   np.quantile(list(self.imb_history), self.imb_percentile))

    def evaluate(self, features, mid, position):
        imbalance    = features[0]
        spread_bps   = features[1]
        vpin         = features[2]
        absorption   = features[5]
        imb_momentum = features[9]

        self.imb_history.append(abs(imbalance))
        dyn_threshold = self._get_dynamic_threshold()

        # ── EXIT check ────────────────────────────────────
        if position and position.get('active'):
            exit_sig = self._check_exit(features, position, mid)
            if exit_sig:
                return exit_sig

        if position and position.get('active'):
            return None

        # ── Cooldown ──────────────────────────────────────
        if position and position.get('last_exit_idx', -999) >= 0:
            if position.get('bars_since_exit', 0) < self.cooldown_ticks:
                return None

        # ── ENTRY conditions ──────────────────────────────
        if abs(imbalance) < dyn_threshold:
            return None
        if self.require_momentum and imb_momentum < 0:
            return None  # only when explicitly required
        if vpin > self.vpin_max:
            return None
        if absorption < self.absorption_min:
            return None
        if spread_bps > self.spread_max_bps:
            return None

        # Size scaling — reduce size if spread is wide
        spread_penalty = max(0.3, 1.0 - (spread_bps / 40.0))
        strength = min(abs(imbalance) / max(dyn_threshold, 0.001), 2.0) * spread_penalty
        qty = int(self.base_size * strength)
        qty = max(1, min(qty, self.max_size))

        side = 'LONG' if imbalance > 0 else 'SHORT'
        return {
            'type': side,
            'qty': qty,
            'entry_price': mid,
            'imb': round(float(imbalance), 4),
            'vpin': round(float(vpin), 3),
            'strength': round(strength, 2),
            'dyn_threshold': round(dyn_threshold, 4),
        }

    def _check_exit(self, features, pos, mid):
        imbalance = features[0]
        vpin = features[2]
        price_delta = features[4]

        if not pos.get('entry_price'):
            return None

        move_bps = ((mid - pos['entry_price']) / pos['entry_price']) * 10000

        # ── Take-profit (NEW) ─────────────────────────────
        if pos['side'] == 'LONG' and move_bps > self.take_profit_bps:
            return {'type': 'EXIT', 'reason': 'TAKE_PROFIT'}
        if pos['side'] == 'SHORT' and move_bps < -self.take_profit_bps:
            return {'type': 'EXIT', 'reason': 'TAKE_PROFIT'}

        # ── Trailing stop (NEW) ────────────────────────────
        if pos.get('best_price'):
            if pos['side'] == 'LONG':
                trail_from = (pos['best_price'] - pos['entry_price']) / pos['entry_price'] * 10000
                if trail_from > self.take_profit_bps * 0.5:  # activate after 50% of target
                    trail_stop = pos['best_price'] * (1 - self.trailing_stop_bps / 10000)
                    if mid < trail_stop:
                        return {'type': 'EXIT', 'reason': 'TRAILING_STOP'}
            else:
                trail_from = (pos['entry_price'] - pos['best_price']) / pos['entry_price'] * 10000
                if trail_from > self.take_profit_bps * 0.5:
                    trail_stop = pos['best_price'] * (1 + self.trailing_stop_bps / 10000)
                    if mid > trail_stop:
                        return {'type': 'EXIT', 'reason': 'TRAILING_STOP'}

        # Imbalance reversal
        if pos['side'] == 'LONG' and imbalance < -self.imb_reversal:
            return {'type': 'EXIT', 'reason': 'IMB_REVERSAL'}
        if pos['side'] == 'SHORT' and imbalance > self.imb_reversal:
            return {'type': 'EXIT', 'reason': 'IMB_REVERSAL'}

        # VPIN danger
        if vpin > self.vpin_danger:
            return {'type': 'EXIT', 'reason': 'VPIN_DANGER'}

        # Max hold
        if pos.get('hold_ticks', 0) >= self.max_hold_ticks:
            return {'type': 'EXIT', 'reason': 'TIMEOUT'}

        # Adverse move (wider stop)
        if pos['side'] == 'LONG' and move_bps < -self.adverse_move_bps:
            return {'type': 'EXIT', 'reason': 'ADVERSE_MOVE'}
        if pos['side'] == 'SHORT' and move_bps > self.adverse_move_bps:
            return {'type': 'EXIT', 'reason': 'ADVERSE_MOVE'}

        return None


# ── Backtester ────────────────────────────────────────────
class OBIBacktester:
    def __init__(self, data, config=None):
        self.data = data
        self.fe = ImbalanceFeatureEngine()
        self.sg = ImbalanceSignalGenerator(config)
        self.trades = []
        self.active = None
        self.counter = 0
        self.running_pnl = 0.0
        self.peak_pnl = 0.0
        self.max_drawdown = 0.0
        self.last_exit_idx = -999
        self.cooldown_ticks = config.get('cooldown_ticks', 5) if config else 5

    def run(self, verbose=False):
        print("=" * 80)
        print("  OBI (Order Book Imbalance) — Signal Pipeline from Blueprint")
        print("=" * 80)
        print(f"  Data points        : {len(self.data)}")
        print(f"  Entry trigger      : |imbalance| >= dynamic P{int(self.sg.imb_percentile*100)} (min {self.sg.imb_abs_min})")
        print(f"  VPIN max           : {self.sg.vpin_max}")
        print(f"  Absorption min     : {self.sg.absorption_min}")
        print(f"  Spread max         : {self.sg.spread_max_bps} bps")
        print(f"  Max hold           : {self.sg.max_hold_ticks} ticks")
        print(f"  Stop-loss          : {self.sg.adverse_move_bps} bps")
        print(f"  Take-profit        : {self.sg.take_profit_bps} bps")
        print(f"  Trailing stop      : {self.sg.trailing_stop_bps} bps")
        print(f"  Cooldown           : {self.cooldown_ticks} ticks")
        print("=" * 80)

        for idx, row in self.data.iterrows():
            mid = (row["bid"] + row["ask"]) / 2
            features = self.fe.update(row)

            # Compute signal
            pos_state = None
            if self.active is not None:
                self.active['hold_ticks'] = idx - self.active.get('entry_idx', idx)
                # Update best price for trailing stop
                if self.active['side'] == 'LONG':
                    self.active['best_price'] = max(self.active.get('best_price', mid), mid)
                else:
                    self.active['best_price'] = min(self.active.get('best_price', mid), mid)
                pos_state = self.active

            # Check cooldown
            bars_since_exit = idx - self.last_exit_idx if self.active is None else 0
            eval_pos = None
            if self.active is not None:
                eval_pos = self.active
            else:
                eval_pos = {'active': False, 'last_exit_idx': self.last_exit_idx,
                           'bars_since_exit': bars_since_exit}

            signal = self.sg.evaluate(features, mid, eval_pos)

            if signal is None:
                continue

            if signal['type'] == 'EXIT':
                self._exit(idx, row, signal['reason'])
                continue

            if signal['type'] in ('LONG', 'SHORT') and self.active is None:
                self._enter(idx, row, signal)

        # Force close
        if self.active is not None:
            last = self.data.iloc[-1]
            self._exit(len(self.data)-1, last, "END_OF_DATA")

        self._print_summary()

    def _enter(self, idx, row, signal):
        self.counter += 1
        entry_price = signal['entry_price']
        self.active = {
            'active': True,
            'id': f"OBI_{self.counter:04d}",
            'entry_idx': idx,
            'entry_ts': row['timestamp'],
            'side': signal['type'],
            'entry_price': entry_price,
            'qty': signal['qty'],
            'imb': signal['imb'],
            'vpin': signal['vpin'],
            'strength': signal['strength'],
            'hold_ticks': 0,
            'best_price': entry_price,  # for trailing stop
        }

    def _exit(self, idx, row, reason):
        p = self.active
        if p is None:
            return

        # Use mid-price for exit (spread cost already modeled via SLIPPAGE_BPS)
        mid = (row['bid'] + row['ask']) / 2
        entry = p['entry_price']
        qty = p['qty']

        if p['side'] == 'LONG':
            pnl_ticks = (mid - entry) / TICK_SIZE
        else:
            pnl_ticks = (entry - mid) / TICK_SIZE

        gross = pnl_ticks * qty * TICK_VALUE
        comm = qty * COMMISSION
        slip = qty * mid * SLIPPAGE_BPS / 10000
        net = gross - comm - slip

        self.running_pnl += net
        self.peak_pnl = max(self.peak_pnl, self.running_pnl)
        self.max_drawdown = max(self.max_drawdown, self.peak_pnl - self.running_pnl)

        self.trades.append({
            'id': p['id'],
            'side': p['side'],
            'entry_price': round(entry, 4),
            'exit_price': round(mid, 4),
            'qty': qty,
            'imb': p['imb'],
            'vpin': p['vpin'],
            'gross_pnl': round(gross, 0),
            'net_pnl': round(net, 0),
            'exit_reason': reason,
            'hold_ticks': p.get('hold_ticks', idx - p['entry_idx']),
        })
        self.active = None
        self.last_exit_idx = idx

    def _print_summary(self):
        if not self.trades:
            print("\n  No trades executed.")
            return

        n = len(self.trades)
        winners = [t for t in self.trades if t['net_pnl'] > 0]
        losers  = [t for t in self.trades if t['net_pnl'] <= 0]
        longs   = [t for t in self.trades if t['side'] == 'LONG']
        shorts  = [t for t in self.trades if t['side'] == 'SHORT']
        total   = sum(t['net_pnl'] for t in self.trades)
        avg     = total / n if n > 0 else 0

        by_reason = {}
        for t in self.trades:
            r = t['exit_reason']
            by_reason.setdefault(r, {'count': 0, 'pnl': 0})
            by_reason[r]['count'] += 1
            by_reason[r]['pnl'] += t['net_pnl']

        avg_imb = np.mean([abs(t['imb']) for t in self.trades])
        avg_vpin = np.mean([t['vpin'] for t in self.trades])
        win_rate = len(winners) / n * 100

        print("\n" + "=" * 80)
        print("  OBI BACKTEST SUMMARY")
        print("=" * 80)
        print(f"  Total Trades       : {n}")
        print(f"  LONG / SHORT       : {len(longs)} / {len(shorts)}")
        print(f"  Winning Trades     : {len(winners)}")
        print(f"  Losing Trades      : {len(losers)}")
        print(f"  Win Rate           : {win_rate:.1f}%")
        print(f"  Avg |Imbalance|    : {avg_imb:.3f}")
        print(f"  Avg VPIN           : {avg_vpin:.3f}")
        print(f"  Avg Hold Ticks     : {np.mean([t['hold_ticks'] for t in self.trades]):.1f}")
        print(f"  Total Net P&L      : Rs {total:,.0f}")
        print(f"  Avg P&L / Trade    : Rs {avg:,.0f}")
        print(f"  Max Drawdown       : Rs {self.max_drawdown:,.0f}")
        if total > 0 and self.max_drawdown > 0:
            print(f"  P&L / Max DD       : {total/self.max_drawdown:.2f}")
        print("-" * 80)
        print(f"  {'Reason':<18} {'Count':>6} {'Total P&L':>16}")
        print("-" * 80)
        for reason, stats in sorted(by_reason.items()):
            print(f"  {reason:<18} {stats['count']:>6} Rs {stats['pnl']:>13,.0f}")
        print("=" * 80)


# ── Main ──────────────────────────────────────────────────
def main(config_override=None):
    cfg = config_override or {}
    real_data_path = os.path.join(SCRIPT_DIR, 'data', 'SBIN_real.parquet')

    if os.path.exists(real_data_path):
        print(f"Loading REAL SBIN data from {real_data_path}")
        data = pd.read_parquet(real_data_path)
        print(f"  Loaded {len(data):,} real ticks")
    else:
        print("No real data found. Generating synthetic LOB data...")
        from realistic_data_generator import generate_realistic_lob_data
        data = generate_realistic_lob_data(n_ticks=30000, seed=99)

    bt = OBIBacktester(data, config=cfg)
    bt.run(verbose=False)
    return bt


if __name__ == '__main__':
    main()
    print("\n  -- Variant: higher percentile, larger sizes --")
    main({'imb_percentile': 0.80, 'imb_abs_min': 0.05, 'max_hold_ticks': 30,
          'take_profit_bps': 20, 'adverse_move_bps': 15, 'trailing_stop_bps': 8,
          'base_size': 30, 'cooldown_ticks': 8, 'require_momentum': True})
