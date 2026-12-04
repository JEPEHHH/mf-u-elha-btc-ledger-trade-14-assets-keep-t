#!/usr/bin/env python3
"""
BTC Ledger bot — momentum strategy (rewrite #3, final).

Deterministic, offline, no network. Reads candle lines on stdin, writes
one decision per line on stdout, then exits.

Strategy
---------
For each asset we keep a rolling window of closes (exact pBTC integers).

Momentum signal
  momentum = close_now - close_12_candles_ago
  (requires at least 13 closes in the window for the asset)

Actions
  - Buy 40% of total holdings E when:
      * we hold none of the asset,
      * momentum > 0, and
      * spendable BTC (balance minus pending buy spends) covers the spend.
  - Sell 40% of E when:
      * we hold the asset,
      * momentum <= 0, and
      * the quantity to sell (capped at the position) floors above 0.
  - Hold otherwise, including the first 12 candles of an asset and any
    second line for an asset that already received a pending order this step.

We never issue more than one pending order per asset per step.

Sizing & fee (exact integer arithmetic per the rules)
-----------------------------------------------------
- BTC in pBTC (10^-12). Start = 1_000_000_000_000.
- Price in pBTC per whole unit of asset.
- Quantity in 10^-12 units.
- value(q, p) = floor(q * p / 10^12).
- Buy N% of E: spend = floor(E * N / 100); qty = floor(floor(spend*9970/10000)*10^12 / open).
- Sell N% of E: qty = floor(floor(E*N/100)*10^12 / latest_close), capped at position.
- 0.3% fee = multiply by 9970, divide by 10000, floored, on value crossing.

Risk
-----
- No signal until an asset has 13 closes.
- Buy is silently dropped when spendable BTC is 0 or resulting qty floors to 0.
- Sell is silently dropped when nothing is held or qty floors to 0.
- An order decided on the last step never fills (handled by grader; we do not
  apply fills after the last line, just exit).
"""

import sys
import json
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Exact constants (per the competition rules)
# ---------------------------------------------------------------------------
START_BTC = 1_000_000_000_000            # 1 BTC in pBTC (10^-12)
FEE_NUM = 9970                            # 0.3% fee → ×9970 / 10000
FEE_DEN = 10000
Q_SCALE = 10 ** 12                        # quantity in 10^-12 units
PCT_MIN = 20
PCT_MAX = 100

BUY_PCT = 40
SELL_PCT = 40
MOMENTUM_LOOKBACK = 13                    # candles back to compare


# ---------------------------------------------------------------------------
# Exact integer helpers
# ---------------------------------------------------------------------------

def value(qty: int, price: int) -> int:
    """floor(qty * price / 10^12)."""
    return (qty * price) // Q_SCALE


def after_fee(btc: int) -> int:
    """floor(btc * 9970 / 10000)."""
    return (btc * FEE_NUM) // FEE_DEN


def qty_from_spend(spend: int, open_price: int) -> int:
    """floor(floor(spend*9970/10000) * 10^12 / open)."""
    if open_price <= 0:
        return 0
    return (after_fee(spend) * Q_SCALE) // open_price


def qty_from_e(e_pct: int, close_price: int) -> int:
    """floor(e_pct * 10^12 / close_price), e_pct = floor(E*N/100) pBTC."""
    if close_price <= 0:
        return 0
    return (e_pct * Q_SCALE) // close_price


# ---------------------------------------------------------------------------
# The bot
# ---------------------------------------------------------------------------

class Bot:
    def __init__(self) -> None:
        self.btc: int = START_BTC
        # asset -> {'qty': int (10^-12 units), 'latest_close': int}
        self.positions: Dict[str, Dict[str, int]] = {}
        # pending orders waiting for next-candle fill, in decision order
        self.pending_buys: List[Dict[str, int]] = []   # {'asset','spend','qty'}
        self.pending_sells: List[Dict[str, int]] = []  # {'asset','qty','proceeds'}
        # close history per asset (pBTC integers)
        self.hist: Dict[str, List[int]] = {}
        # assets that already got a pending order this step
        self.just_ordered: set = set()

    # -- total holdings E as of the current line (before answering) --
    def e(self) -> int:
        total = self.btc
        for pos in self.positions.values():
            total += value(pos['qty'], pos['latest_close'])
        return total

    # -- BTC already committed to pending buys (still in balance until fill) --
    def pending_spend(self) -> int:
        return sum(b['spend'] for b in self.pending_buys)

    # -- apply fills at next candle open, before the line is sent --
    def apply_fills(self) -> None:
        for b in self.pending_buys:
            self.btc -= b['spend']
            asset = b['asset']
            qty = b['qty']
            if qty > 0:
                pos = self.positions.setdefault(asset, {'qty': 0, 'latest_close': 0})
                pos['qty'] += qty
        for s in self.pending_sells:
            asset = s['asset']
            pos = self.positions.get(asset)
            if pos is not None:
                pos['qty'] -= s['qty']
                if pos['qty'] <= 0:
                    del self.positions[asset]
            self.btc += s['proceeds']
        self.pending_buys.clear()
        self.pending_sells.clear()
        self.just_ordered.clear()

    # -- decide one action for one candle line --
    def decide(self, line: Dict[str, Any]) -> Dict[str, Any]:
        asset = line['asset']
        close = int(line['close'])
        open_price = int(line['open'])

        hist = self.hist.setdefault(asset, [])
        hist.append(close)
        if asset in self.positions:
            self.positions[asset]['latest_close'] = close

        # one order per asset per step → hold on second line
        if asset in self.just_ordered:
            return {'action': 'hold'}

        # need enough history for momentum
        if len(hist) < MOMENTUM_LOOKBACK:
            return {'action': 'hold'}

        momentum = close - hist[-MOMENTUM_LOOKBACK]
        decision: Dict[str, Any] = {'action': 'hold'}

        pos = self.positions.get(asset)
        holding = pos is not None and pos['qty'] > 0

        # ---- BUY when momentum positive and we hold none ----
        if momentum > 0 and not holding:
            e = self.e()
            spend = (e * BUY_PCT) // 100
            spendable = self.btc - self.pending_spend()
            if spend > 0 and spendable > 0:
                if spend > spendable:
                    spend = spendable
                qty = qty_from_spend(spend, open_price)
                if qty > 0:
                    self.pending_buys.append({'asset': asset, 'spend': spend, 'qty': qty})
                    self.just_ordered.add(asset)
                    decision = {'action': 'buy', 'pct': BUY_PCT}

        # ---- SELL when momentum non-positive and we hold some ----
        elif momentum <= 0 and holding:
            e = self.e()
            sell_e = (e * SELL_PCT) // 100
            if sell_e > 0:
                close_price = pos['latest_close'] if pos['latest_close'] > 0 else close
                qty_sell = qty_from_e(sell_e, close_price)
                qty_sell = min(qty_sell, pos['qty'])
                if qty_sell > 0:
                    proceeds = after_fee(value(qty_sell, open_price)) if open_price > 0 else 0
                    self.pending_sells.append({'asset': asset, 'qty': qty_sell, 'proceeds': proceeds})
                    self.just_ordered.add(asset)
                    decision = {'action': 'sell', 'pct': SELL_PCT}

        return decision


# ---------------------------------------------------------------------------
# Main loop — one line in, one line out, then exit
# ---------------------------------------------------------------------------

def main() -> None:
    bot = Bot()
    out = sys.stdout.write

    for raw in sys.stdin:
        raw = raw.rstrip('\n')
        if not raw:
            continue
        line = json.loads(raw)
        decision = bot.decide(line)
        out(json.dumps(decision) + '\n')
        sys.stdout.flush()

    # An order decided on the last step does NOT fill (per rules), so we do
    # NOT apply fills here. Positions stay; grader liquidates at end.
    # We simply exit.


if __name__ == '__main__':
    main()
