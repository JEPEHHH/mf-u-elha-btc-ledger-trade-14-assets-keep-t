#!/usr/bin/env python3
"""
Replay the practice window through main.py and report the score.
Loads USD candles from dataset/, quotes them to BTC via the rules' exact
arithmetic (btcQuotedCandle), then feeds the BTC-quoted lines to main.py
via a pipe and replays the decisions with the same exact arithmetic as the
grader (ledger.ts LedgerEngine) to produce a score.

Run from the repo root with python3:
    python3 replay_local.py
"""

import gzip
import json
import math
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(ROOT, 'dataset')
NODE = sys.executable  # we run our bot with python3, not node

# ---------------------------------------------------------------------------
# Exact big-int helpers (mirror ledger.ts, using Python int = arbitrary
# precision, but we stay within the rules' integer semantics exactly).
# ---------------------------------------------------------------------------
PBTC_PER_BTC = 10 ** 12
QTY_PER_UNIT = 10 ** 12
FEE_BPS = 30
BPS = 10_000
STEP_MS = 15 * 60_000
START_PBTC = PBTC_PER_BTC
UNIVERSE = ['ETH', 'SOL', 'RAY']


def bigfloor(x: int) -> int:
    return x if x >= 0 else -((-x) // 1)  # no-op for positive, but keep semantics


def value(qty: int, price: int) -> int:
    return (qty * price) // QTY_PER_UNIT


def after_fee(x: int) -> int:
    return (x * (BPS - FEE_BPS)) // BPS


def btc_quoted_candle(asset: str, a: Dict, btc: Dict) -> Dict:
    """
    Mirror ledger.ts btcQuotedCandle exactly.
    a, btc are dicts with int values for t, o, h, l, c.
    """
    if a['t'] != btc['t']:
        raise ValueError(f'candle close mismatch: {asset} {a["t"]} vs btc {btc["t"]}')
    if a['t'] % STEP_MS != 0:
        raise ValueError(f'candle not on 15m boundary: {a["t"]}')
    o = (a['o'] * PBTC_PER_BTC) // btc['o']
    c = (a['c'] * PBTC_PER_BTC) // btc['c']
    if o == 0 or c == 0:
        raise ValueError(f'price under 1 pBTC for {asset} at {a["t"]}')
    h = max(o, c, (a['h'] * PBTC_PER_BTC) // btc['l'])
    l = min(o, c, (a['l'] * PBTC_PER_BTC) // btc['h'])
    v = (a['v'] * PBTC_PER_BTC) // btc['c'] if 'v' in a else 0
    return {'asset': asset, 't': a['t'], 'o': o, 'h': h, 'l': l, 'c': c, 'v': v}


# ---------------------------------------------------------------------------
# Load USD candles from the gzipped ndjson files
# ---------------------------------------------------------------------------

def load_usd_series(path: str) -> List[Dict]:
    rows = []
    with gzip.open(path, 'rt') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            rows.append({
                't': int(obj['t']),
                'o': int(obj['o']),
                'h': int(obj['h']),
                'l': int(obj['l']),
                'c': int(obj['c']),
                'v': int(obj.get('v', 0)) if 'v' in obj else 0,
            })
    return rows


def load_dataset() -> Tuple[str, List[int], Dict[str, List[Dict]], Dict]:
    """
    Returns (dataset_sha256, btc_candles, asset_candles_by_name, manifest).
    """
    manifest_path = os.path.join(DATASET_DIR, 'manifest.json')
    with open(manifest_path) as f:
        manifest = json.load(f)
    dataset_sha256 = manifest['dataset_sha256']

    btc_path = os.path.join(DATASET_DIR, 'candles', 'BTC.ndjson.gz')
    btc = load_usd_series(btc_path)

    assets = {}
    for name in UNIVERSE:
        path = os.path.join(DATASET_DIR, 'candles', f'{name}.ndjson.gz')
        assets[name] = load_usd_series(path)

    return dataset_sha256, btc, assets, manifest


def build_window(btc: List[Dict], assets: Dict[str, List[Dict]], manifest: Dict) -> Dict:
    """
    Mirror dataset.ts btcLedgerDatasetOf / ledgerStepsOf.
    Returns a dict holding universe, window, steps (list of list of
    BTC-quoted candle dicts), lines count.
    """
    window = manifest['window']
    start_ms = window['start_ms']
    end_ms = window['end_ms']
    steps_count = window['steps']

    # by-close maps
    btc_at = {}
    for cd in btc:
        t = cd['t']
        if t <= start_ms or t > end_ms or (t - start_ms) % STEP_MS != 0:
            continue
        btc_at[t] = cd

    asset_at = {}
    for name in UNIVERSE:
        at = {}
        for cd in assets[name]:
            t = cd['t']
            if t <= start_ms or t > end_ms or (t - start_ms) % STEP_MS != 0:
                continue
            at[t] = cd
        asset_at[name] = at

    steps = []
    for k in range(steps_count):
        t = start_ms + (k + 1) * STEP_MS
        b = btc_at.get(t)
        step = []
        if b is not None:
            for name in UNIVERSE:
                a = asset_at[name].get(t)
                if a is not None:
                    step.append(btc_quoted_candle(name, a, b))
        steps.append(step)

    lines = sum(len(s) for s in steps)
    return {
        'universe': UNIVERSE,
        'window': window,
        'steps': steps,
        'lines': lines,
    }


# ---------------------------------------------------------------------------
# Replay decisions through the exact engine (mirror ledger.ts LedgerEngine)
# ---------------------------------------------------------------------------

class ReplayEngine:
    def __init__(self, universe: List[str], steps: List[List[Dict]]):
        self.universe = universe
        self.steps = steps
        self.btc = START_PBTC
        self.qty = {a: 0 for a in universe}
        self.latest = {}
        self.curve = [START_PBTC]
        self.trades = 0
        self.log = []
        self.pending = []  # list of dicts: {asset, side, amount, step}

    def equity(self) -> int:
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def run(self, decisions: List[str]) -> None:
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self._fill(k, step)
            for cd in step:
                self.latest[cd['asset']] = cd['c']
                self._decide_one(k, cd, decisions[k], k == last)
            self.curve.append(self.equity())

        # Orders decided on last step do not fill
        for p in self.pending:
            self.log.append({'step': last, 'asset': p['asset'], 'kind': 'rejected', 'reason': 'after_end'})
        self.pending = []

        # Close remaining positions
        for a in self.universe:
            q = self.qty[a]
            if q == 0:
                continue
            price = self.latest[a]
            gross = value(q, price)
            btc_got = after_fee(gross)
            self.btc += btc_got
            self.qty[a] = 0
            self.log.append({'step': last, 'asset': a, 'kind': 'close', 'price': price, 'qty': q, 'btc': btc_got, 'fee': gross - btc_got})
        self.curve.append(self.btc)

    def _decide_one(self, k: int, cd: Dict, line: str, is_last: bool) -> None:
        d = parse_decision(line)
        if d is None:
            self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'rejected', 'reason': 'malformed'})
            return
        if d['action'] == 'hold':
            self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'hold'})
            return
        if is_last:
            self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'rejected', 'reason': 'after_end'})
            return

        e = self.equity()
        want = (e * d['pct']) // 100

        if d['action'] == 'buy':
            waiting = sum(p['amount'] for p in self.pending if p['side'] == 'buy')
            if want > self.btc - waiting:
                self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'rejected', 'reason': 'insufficient_btc'})
                return
            self.pending.append({'asset': cd['asset'], 'side': 'buy', 'amount': want, 'step': k})
            return

        # sell
        selling = sum(p['amount'] for p in self.pending if p['side'] == 'sell' and p['asset'] == cd['asset'])
        left = self.qty[cd['asset']] - selling
        if left <= 0:
            self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'rejected', 'reason': 'no_position'})
            return
        q = (want * QTY_PER_UNIT) // cd['c']
        if q == 0:
            self.log.append({'step': k, 'asset': cd['asset'], 'kind': 'rejected', 'reason': 'zero_qty'})
            return
        qty_to_sell = q if q < left else left
        self.pending.append({'asset': cd['asset'], 'side': 'sell', 'amount': qty_to_sell, 'step': k})

    def _fill(self, k: int, step: List[Dict]) -> None:
        opens = {cd['asset']: cd['o'] for cd in step}
        for p in self.pending:
            open_price = opens.get(p['asset'])
            if open_price is None:
                self.log.append({'step': k, 'asset': p['asset'], 'kind': 'rejected', 'reason': 'no_candle'})
                continue
            if p['side'] == 'buy':
                q = (after_fee(p['amount']) * QTY_PER_UNIT) // open_price
                if q == 0:
                    self.log.append({'step': k, 'asset': p['asset'], 'kind': 'rejected', 'reason': 'zero_qty'})
                    continue
                self.btc -= p['amount']
                self.qty[p['asset']] += q
                fee = p['amount'] - after_fee(p['amount'])
                self.log.append({'step': k, 'asset': p['asset'], 'kind': 'fill', 'side': 'buy', 'price': open_price, 'qty': q, 'btc': p['amount'], 'fee': fee, 'decided': p['step']})
            else:
                gross = value(p['amount'], open_price)
                btc_got = after_fee(gross)
                self.btc += btc_got
                self.qty[p['asset']] -= p['amount']
                fee = gross - btc_got
                self.log.append({'step': k, 'asset': p['asset'], 'kind': 'fill', 'side': 'sell', 'price': open_price, 'qty': p['amount'], 'btc': btc_got, 'fee': fee, 'decided': p['step']})
            self.trades += 1
        self.pending = []

    def score(self) -> Dict:
        curve = self.curve
        if len(curve) < 2:
            raise ValueError('curve too short')
        peak = curve[0]
        if peak <= 0:
            raise ValueError('peak not positive')
        num = 1
        den = 1
        for e in curve:
            if e < 0:
                raise ValueError('equity negative')
            if e > peak:
                peak = e
            # e/den < num/peak  <=>  e*den < num*peak  -- no float
            if e * den < num * peak:
                num = e
                den = peak
        final = curve[-1]
        score = (final * num) // den
        drawdown_ppm = ((den - num) * 1_000_000) // den
        return {
            'final': final,
            'keep_num': num,
            'keep_den': den,
            'score': score,
            'drawdown_ppm': drawdown_ppm,
            'trades': self.trades,
        }


def parse_decision(line: str) -> Optional[Dict]:
    """
    Mirror ledger.ts parseDecision exactly.
    Returns None if malformed.
    """
    if not line or not line.strip():
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if obj is None or not isinstance(obj, dict) or isinstance(obj, list):
        return None
    keys = sorted(obj.keys())
    if keys == ['action']:
        if obj['action'] == 'hold':
            return {'action': 'hold'}
        return None
    if obj.get('action') not in ('buy', 'sell'):
        return None
    if keys != ['action', 'pct']:
        return None
    pct = obj['pct']
    if not isinstance(pct, (int, float)) or not isinstance(pct, int) and not pct.is_integer():
        return None
    if isinstance(pct, float) and not pct.is_integer():
        return None
    pct_int = int(pct)
    if pct_int < 20 or pct_int > 100:
        return None
    return {'action': obj['action'], 'pct': pct_int}


# ---------------------------------------------------------------------------
# Run the bot: feed it BTC-quoted lines via pipe, collect answers
# ---------------------------------------------------------------------------

def run_bot(steps: List[List[Dict]], bot_path: str) -> List[str]:
    """
    Start main.py as a subprocess, feed it one BTC-quoted candle line at a
    time (in step/universe order), collect its answer, and return the list
    of answer lines in the same order.
    """
    # Build stdin lines
    stdin_lines = []
    for step in steps:
        for cd in step:
            line = json.dumps({
                'asset': cd['asset'],
                't': cd['t'],
                'open': str(cd['o']),
                'high': str(cd['h']),
                'low': str(cd['l']),
                'close': str(cd['c']),
                'volume': str(cd['v']) if cd['v'] else '0',
            })
            stdin_lines.append(line)

    proc = subprocess.run(
        [sys.executable, bot_path],
        input='\n'.join(stdin_lines) + '\n',
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        print(f'BOT EXIT {proc.returncode}', file=sys.stderr)
        print(proc.stderr[:2000], file=sys.stderr)
        sys.exit(1)

    out_lines = proc.stdout.splitlines()
    if len(out_lines) != len(stdin_lines):
        print(f'BOT OUTPUT LINE COUNT MISMATCH: expected {len(stdin_lines)}, got {len(out_lines)}', file=sys.stderr)
        sys.exit(1)

    return out_lines


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print('Loading dataset...', file=sys.stderr)
    dataset_sha256, btc, assets, manifest = load_dataset()
    print(f'dataset_sha256 = {dataset_sha256}', file=sys.stderr)

    window = build_window(btc, assets, manifest)
    print(f'window steps = {window["window"]["steps"]}, lines = {window["lines"]}', file=sys.stderr)

    bot_path = os.path.join(ROOT, 'main.py')
    print('Running bot...', file=sys.stderr)
    decisions = run_bot(window['steps'], bot_path)
    print(f'bot answered {len(decisions)} lines', file=sys.stderr)

    # Count decision types
    from collections import Counter
    cnt = Counter()
    for d in decisions:
        pd = parse_decision(d)
        if pd is None:
            cnt['malformed'] += 1
        elif pd['action'] == 'hold':
            cnt['hold'] += 1
        elif pd['action'] == 'buy':
            cnt['buy'] += 1
        else:
            cnt['sell'] += 1
    print(f'decision counts: {dict(cnt)}', file=sys.stderr)

    # Replay through exact engine
    print('Replaying through exact engine...', file=sys.stderr)
    engine = ReplayEngine(window['universe'], window['steps'])
    engine.run(decisions)
    sc = engine.score()

    print('')
    print('=== SCORE (practice window) ===')
    print(f'final_pbtc        = {sc["final"]}')
    print(f'score_pbtc        = {sc["score"]}')
    print(f'keep_num          = {sc["keep_num"]}')
    print(f'keep_den          = {sc["keep_den"]}')
    print(f'drawdown_ppm      = {sc["drawdown_ppm"]}')
    print(f'trades            = {sc["trades"]}')
    print(f'equity start      = {engine.curve[0]}')
    print(f'equity final      = {engine.curve[-1]}')

    if sc['trades'] == 0:
        print('')
        print('WARNING: zero filled trades — bot would not place (below every entry that traded).')


if __name__ == '__main__':
    main()
