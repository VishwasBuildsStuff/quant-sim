"""
Statistical Arbitrage (Pairs Mean Reversion) — Backtest
========================================================
Implements the Kalman filter spread model + signal generator from blueprint.
Uses synthetic correlated pair data (since only single-symbol real data exists).

Generates two correlated GBM price streams with a cointegrated spread.
Kalman filter adapts hedge ratio dynamically. Enters on z-score extremes.
"""
import os, sys
import numpy as np
from collections import deque

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

TICK_VALUE = 1.0   # USD per share
COMMISSION = 0.005  # $0.005/share
SLIPPAGE_BPS = 1    # 1 bps per leg


# ── Kalman Filter (from blueprint) ────────────────────────
class KalmanPairState:
    def __init__(self, init_beta=1.0, init_cov=1e-2, q=1e-6, r=1e-4, decay=0.995, warmup=200):
        self.beta = init_beta
        self.covariance = init_cov
        self.q = q
        self.r = r
        self.observation_count = 0
        self.warmup_obs = warmup
        self.spread_buffer = deque(maxlen=1000)

    @property
    def warmed_up(self):
        return self.observation_count >= self.warmup_obs

    def update(self, price_a: float, price_b: float):
        self.observation_count += 1
        beta_pred = self.beta
        cov_pred = self.covariance + self.q
        spread = price_a - beta_pred * price_b
        s = price_b * price_b * cov_pred + self.r
        if s < 1e-12:
            return spread, 0.0, 0.0
        kg = cov_pred * price_b / s
        self.beta = beta_pred + kg * spread
        self.covariance = (1.0 - kg * price_b) * cov_pred

        self.spread_buffer.append(spread)

        # Z-score using trailing window EXCLUDING last 20 obs (prevents adaptive bias)
        if self.warmed_up and len(self.spread_buffer) >= 70:
            recent = list(self.spread_buffer)[-520:-20]  # skip last 20 to avoid self-influence
            if len(recent) >= 50:
                mean_s = np.mean(recent)
                std_s = max(np.std(recent), 1e-8)
                z_score = (spread - mean_s) / std_s
            else:
                z_score = 0.0
        else:
            z_score = 0.0

        confidence = 1.0 / (1.0 + self.covariance / 1e-3)
        return spread, z_score, confidence

    def half_life(self):
        if len(self.spread_buffer) < 30:
            return float('inf')
        s = np.array(self.spread_buffer)
        ds = np.diff(s)
        theta = -np.dot(ds, s[:-1]) / max(np.dot(s[:-1], s[:-1]), 1e-12)
        if theta <= 0:
            return float('inf')
        return np.log(2) / theta


# ── Synthetic Correlated Pair Generator ───────────────────
def generate_correlated_pair(n_ticks=40000, seed=42, corr=0.75, half_life_bars=60):
    """
    Generate two correlated price streams with a mean-reverting spread.

    Price A = RW + 0.3 * OU_noise
    Price B = RW + 0.3 * correlated_OU_noise
    Spread = Price A - Price B is OU process with known half-life.
    """
    np.random.seed(seed)
    dt = 1.0
    theta = np.log(2) / half_life_bars  # mean-reversion speed
    sigma_spread = 0.002  # spread volatility

    # Generate OU spread
    spread = np.zeros(n_ticks)
    for i in range(1, n_ticks):
        dW = np.random.normal(0, 1)
        spread[i] = spread[i-1] - theta * spread[i-1] * dt + sigma_spread * dW

    # Generate common random walk (the "market" component)
    rw = np.cumsum(np.random.normal(0, 0.003, n_ticks)) + 100.0

    # Generate idiosyncratic noises
    idio_a = np.cumsum(np.random.normal(0, 0.001, n_ticks))
    idio_b = np.cumsum(np.random.normal(0, 0.001, n_ticks))

    # Construct prices: spread = P_A - P_B
    # P_A = RW + idio_a + spread * 0.5
    # P_B = RW + idio_b - spread * 0.5
    price_a = rw + idio_a + spread * 0.5
    price_b = rw + idio_b - spread * 0.5

    # Generate LOB-like snapshots
    timestamps = pd.date_range("2026-04-01 09:15:00", periods=n_ticks, freq="5s")
    data = []
    for i in range(n_ticks):
        mid_a = max(price_a[i], 10.0)
        mid_b = max(price_b[i], 10.0)
        spread_a = mid_a * 0.0002
        spread_b = mid_b * 0.0002
        data.append({
            'timestamp': timestamps[i],
            'bid_a': round(mid_a - spread_a/2, 2),
            'ask_a': round(mid_a + spread_a/2, 2),
            'bid_b': round(mid_b - spread_b/2, 2),
            'ask_b': round(mid_b + spread_b/2, 2),
            'mid_a': mid_a,
            'mid_b': mid_b,
            'true_spread': spread[i],
        })
    return data


# ── Signal Generator ──────────────────────────────────────
class PairSignalGenerator:
    def __init__(self, config=None):
        cfg = config or {}
        self.entry_z    = cfg.get('entry_z', 2.0)
        self.exit_z     = cfg.get('exit_z', 0.5)
        self.stop_loss_z = cfg.get('stop_loss_z', 4.0)
        self.max_hold    = cfg.get('max_hold_ticks', 30)
        self.base_qty_a  = cfg.get('base_qty_a', 500)
        self.min_half_life = cfg.get('min_half_life', 500)
        self.cooldown    = cfg.get('cooldown_ticks', 10)

    def evaluate(self, z, confidence, half_life, position, idx):
        if position and position.get('active'):
            return self._exit_check(z, position, idx, confidence, half_life)

        if position and position.get('active'):
            return None

        if position and position.get('last_exit_idx', -999) >= 0:
            if idx - position['last_exit_idx'] < self.cooldown:
                return None

        if not confidence or confidence < 0.3:
            return None
        if half_life > self.min_half_life:
            return None
        if abs(z) < self.entry_z:
            return None

        side = 'SHORT_SPREAD' if z > 0 else 'LONG_SPREAD'
        qty_a = self.base_qty_a
        return {
            'type': side,
            'qty_a': qty_a,
            'z': round(z, 3),
            'confidence': round(confidence, 3),
        }

    def _exit_check(self, z, pos, idx, confidence, half_life):
        # Converged
        if abs(z) < self.exit_z:
            return {'type': 'EXIT', 'reason': 'CONVERGED'}
        # Stop loss
        if abs(z) > self.stop_loss_z:
            return {'type': 'EXIT', 'reason': 'STOP_LOSS'}
        # Time
        if pos.get('hold_ticks', 0) >= self.max_hold:
            return {'type': 'EXIT', 'reason': 'TIMEOUT'}
        # Half-life drift
        if half_life > self.min_half_life * 2:
            return {'type': 'EXIT', 'reason': 'HALF_LIFE_DRIFT'}
        return None


# ── Backtester ────────────────────────────────────────────
class StatArbBacktester:
    def __init__(self, data, config=None):
        self.data = data
        cfg = config or {}
        self.kalman = KalmanPairState(
            q=cfg.get('process_noise', 1e-6),
            r=cfg.get('obs_noise', 1e-4),
            decay=cfg.get('spread_decay', 0.995),
            warmup=cfg.get('warmup_obs', 200),
        )
        self.sg = PairSignalGenerator(config)
        self.trades = []
        self.active = None
        self.counter = 0
        self.running_pnl = 0.0
        self.peak_pnl = 0.0
        self.max_drawdown = 0.0
        self.last_exit_idx = -999
        self.cooldown = cfg.get('cooldown_ticks', 10)

    def run(self, verbose=False):
        config = {'entry_z': self.sg.entry_z, 'exit_z': self.sg.exit_z,
                  'stop_loss_z': self.sg.stop_loss_z}
        print("=" * 80)
        print("  STAT ARB (Kalman Pairs) — Signal Pipeline from Blueprint")
        print("=" * 80)
        print(f"  Data points        : {len(self.data)}")
        print(f"  Pair                : SYNTH_A / SYNTH_B (correlated synthetic)")
        print(f"  Entry Z             : {config['entry_z']}")
        print(f"  Exit Z              : {config['exit_z']}")
        print(f"  Stop Loss Z         : {config['stop_loss_z']}")
        print(f"  Max hold            : {self.sg.max_hold} ticks")
        print(f"  Process noise Q     : {self.kalman.q}")
        print("=" * 80)

        for idx, row in enumerate(self.data):
            mid_a = row['mid_a']
            mid_b = row['mid_b']
            spread, z, confidence = self.kalman.update(mid_a, mid_b)
            half_life = self.kalman.half_life()

            # Build position state for signal generator
            if self.active:
                self.active['hold_ticks'] = idx - self.active.get('entry_idx', idx)
            pos_eval = self.active if self.active else {
                'active': False,
                'last_exit_idx': self.last_exit_idx,
            }

            signal = self.sg.evaluate(z, confidence, half_life, pos_eval, idx)
            if signal is None:
                continue

            if signal['type'] == 'EXIT':
                self._exit(idx, row, signal['reason'])
                continue

            if signal['type'] in ('LONG_SPREAD', 'SHORT_SPREAD') and not self.active:
                self._enter(idx, row, signal)

        if self.active:
            last = self.data[-1]
            self._exit(len(self.data)-1, last, "END_OF_DATA")

        self._print_summary()

    def _enter(self, idx, row, signal):
        self.counter += 1
        qty_a = signal['qty_a']
        beta = self.kalman.beta
        qty_b = int(qty_a * beta)

        if signal['type'] == 'LONG_SPREAD':
            # Buy A, Sell B
            entry_a = row['ask_a']
            entry_b = row['bid_b']
            side_a = 'LONG'
            side_b = 'SHORT'
        else:
            # Sell A, Buy B
            entry_a = row['bid_a']
            entry_b = row['ask_b']
            side_a = 'SHORT'
            side_b = 'LONG'

        self.active = {
            'active': True,
            'id': f"STAT_{self.counter:04d}",
            'entry_idx': idx,
            'type': signal['type'],
            'entry_a': entry_a,
            'entry_b': entry_b,
            'qty_a': qty_a,
            'qty_b': qty_b,
            'side_a': side_a,
            'side_b': side_b,
            'beta': round(beta, 4),
            'entry_z': signal['z'],
            'confidence': signal['confidence'],
            'hold_ticks': 0,
        }

    def _exit(self, idx, row, reason):
        p = self.active
        if p is None:
            return

        exit_a = row['bid_a'] if p['side_a'] == 'LONG' else row['ask_a']
        exit_b = row['ask_b'] if p['side_b'] == 'LONG' else row['bid_b']

        # Leg A P&L
        if p['side_a'] == 'LONG':
            pnl_a_ticks = (exit_a - p['entry_a']) / 0.01
        else:
            pnl_a_ticks = (p['entry_a'] - exit_a) / 0.01
        gross_a = pnl_a_ticks * p['qty_a'] * TICK_VALUE

        # Leg B P&L
        if p['side_b'] == 'LONG':
            pnl_b_ticks = (exit_b - p['entry_b']) / 0.01
        else:
            pnl_b_ticks = (p['entry_b'] - exit_b) / 0.01
        gross_b = pnl_b_ticks * p['qty_b'] * TICK_VALUE

        gross = gross_a + gross_b
        comm = (p['qty_a'] + p['qty_b']) * COMMISSION
        slip = (p['qty_a'] * exit_a + p['qty_b'] * exit_b) * SLIPPAGE_BPS / 10000
        net = gross - comm - slip

        self.running_pnl += net
        self.peak_pnl = max(self.peak_pnl, self.running_pnl)
        self.max_drawdown = max(self.max_drawdown, self.peak_pnl - self.running_pnl)

        self.trades.append({
            'id': p['id'],
            'type': p['type'],
            'entry_z': p['entry_z'],
            'beta': p['beta'],
            'confidence': p['confidence'],
            'gross_pnl': round(gross, 2),
            'net_pnl': round(net, 2),
            'exit_reason': reason,
            'hold_ticks': p.get('hold_ticks', idx - p['entry_idx']),
        })
        self.active = None
        self.last_exit_idx = idx

    def _print_summary(self):
        if not self.trades:
            print("\n  No trades executed (warmup may not have completed).")
            return

        n = len(self.trades)
        winners = [t for t in self.trades if t['net_pnl'] > 0]
        losers  = [t for t in self.trades if t['net_pnl'] <= 0]
        total   = sum(t['net_pnl'] for t in self.trades)
        avg     = total / n if n > 0 else 0

        by_reason = {}
        for t in self.trades:
            r = t['exit_reason']
            by_reason.setdefault(r, {'count': 0, 'pnl': 0})
            by_reason[r]['count'] += 1
            by_reason[r]['pnl'] += t['net_pnl']

        win_rate = len(winners) / n * 100
        returns = np.array([t['net_pnl'] for t in self.trades])
        sharpe = np.mean(returns) / max(np.std(returns), 1e-9) * np.sqrt(252)
        cum = np.cumsum(returns)
        peak = np.maximum.accumulate(cum)
        dd = np.max(peak - cum)

        avg_hold = np.mean([t['hold_ticks'] for t in self.trades])
        avg_z_in = np.mean([abs(t['entry_z']) for t in self.trades])
        avg_beta = np.mean([t['beta'] for t in self.trades])

        print("\n" + "=" * 80)
        print("  STAT ARB BACKTEST SUMMARY")
        print("=" * 80)
        print(f"  Total Trades       : {n}")
        print(f"  Winning Trades     : {len(winners)}")
        print(f"  Losing Trades      : {len(losers)}")
        print(f"  Win Rate           : {win_rate:.1f}%")
        print(f"  Sharpe (approx)    : {sharpe:.2f}")
        print(f"  Avg |Entry Z|      : {avg_z_in:.2f}")
        print(f"  Avg Hedge Ratio    : {avg_beta:.3f}")
        print(f"  Avg Hold Ticks     : {avg_hold:.1f}")
        print(f"  Total Net P&L      : ${total:,.2f}")
        print(f"  Avg P&L / Trade    : ${avg:,.2f}")
        print(f"  Max Drawdown       : ${dd:,.2f}")
        if total > 0 and dd > 0:
            print(f"  P&L / Max DD       : {total/dd:.2f}")
        print("-" * 80)
        print(f"  {'Reason':<18} {'Count':>6} {'Total P&L':>16}")
        print("-" * 80)
        for reason, stats in sorted(by_reason.items()):
            print(f"  {reason:<18} {stats['count']:>6} ${stats['pnl']:>13,.2f}")
        print("=" * 80)


# ── Main ──────────────────────────────────────────────────
import pandas as pd

def main(config=None):
    cfg = config or {}
    print("Generating synthetic correlated pair data (cointegrated, rho=0.75)...")
    data = generate_correlated_pair(n_ticks=40000, seed=42, half_life_bars=60)

    bt = StatArbBacktester(data, config=cfg)
    bt.run(verbose=False)
    return bt


if __name__ == '__main__':
    # Default config
    main()
    print("\n  ── Variant: tighter entry, faster exit ──")
    main({'entry_z': 1.5, 'exit_z': 0.3, 'stop_loss_z': 3.5,
          'max_hold_ticks': 20, 'cooldown_ticks': 5})
    print("\n  ── Variant: wider entry, longer hold ──")
    main({'entry_z': 2.5, 'exit_z': 0.8, 'stop_loss_z': 5.0,
          'max_hold_ticks': 60, 'cooldown_ticks': 15})
