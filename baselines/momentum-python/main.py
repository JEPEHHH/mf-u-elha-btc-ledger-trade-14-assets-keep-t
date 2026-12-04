# Baseline: candle momentum, in Python 3.13 with the standard library only: the twin of ../momentum/main.ts, answering
# every line the same. On each asset's line it follows that candle's direction: it buys 20% of total holdings when the
# candle closed up (close > open) and it holds none of that asset, sells 100% when the candle closed down
# (close < open) and it holds some, and otherwise holds. No fitted parameter, no history past one candle.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way, nothing else on either stream:
#   - In: one closed 15-minute candle per line, quoted in BTC, keys in this order and no spaces:
#       {"asset":"ETH","t":<close, ms since the epoch>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
#     Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit; volume is always "0". Each 15-minute
#     step sends one line per asset in the order ETH, SOL, RAY (an asset with no recorded candle gets no line, and at a
#     step where BTC has no candle no asset gets one).
#   - Out: exactly one decision per input line, for that line's asset, written and flushed before the next line is
#     read:
#       {"action":"hold"}  |  {"action":"buy","pct":N}  |  {"action":"sell","pct":N}   (N a whole number 20 to 100)
#     Any other answer counts as a hold. No hello comes first and nothing comes after the last line: stdin ends.
#   - Read lines until end of input, then exit. A second line for one candle, a line over 64 KiB, writing after the
#     last line, exiting before the last line is answered or over 1 MiB of stderr fails the run.
#
# What it keeps of the rules, only as far as its one question (does it hold this asset?) needs:
#   - An order decided on an asset's line fills at the open of that asset's next candle, the next step's (t + 15
#     minutes). So when the asset's next line closes at exactly t + 15 minutes the order filled: a buy leaves it
#     holding, a sell of 100% (floor(E x 100 / 100) worth, at least the whole position) leaves it holding none. When the
#     next line is later (the asset had no candle at the next step) the order was rejected (no_candle) and nothing
#     changed. An order on the last step never fills, and nothing more is read then.
#   - It does not track the BTC balance: a buy the replay rejects (insufficient_btc, or zero_qty at the fill) still
#     reads to it as held, so its next down candle sends a sell 100 that the replay rejects (no_position), a logged
#     rejection and no trade. Both are rare: it holds at most three positions, each bought with 20% of holdings.
#   - Prices are compared as Python integers: the strings are exact, no float touches them.
#
# Laid out like an entrant's repository: the grader runs `python3 -P -s /bot/main.py` with this directory mounted at
# /bot.

import json
import sys

STEP_MS = 15 * 60_000
BUY_PCT = 20
SELL_PCT = 100
HOLD = {"action": "hold"}

# Each asset's view: [held, pending], pending None or (side, t of the line it was decided on).
views = {}


def decide(line):
    """The decision for one candle line: buy BUY_PCT on an up candle when the asset is not held, sell SELL_PCT on a
    down candle when it is, else hold. A line it cannot read (never sent by the replay: not JSON, nested past the
    parser's depth, a price that is not a U64 decimal of at most 20 digits) is answered hold, so it stays in lockstep
    whatever comes."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t, open_, close = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit() and isinstance(close, str) and close.isascii() and close.isdigit()):
        return HOLD
    # A U64 has at most 20 digits; a longer string would pass int()'s digit limit only to compare nonsense.
    if len(open_) > 20 or len(close) > 20:
        return HOLD
    view = views.setdefault(asset, [False, None])
    # The order decided on this asset's previous line filled at this candle's open only when this is the very next step.
    pending = view[1]
    if pending is not None and t == pending[1] + STEP_MS:
        view[0] = pending[0] == "buy"
    view[1] = None
    o, k = int(open_), int(close)
    if k > o and not view[0]:
        view[1] = ("buy", t)
        return {"action": "buy", "pct": BUY_PCT}
    if k < o and view[0]:
        view[1] = ("sell", t)
        return {"action": "sell", "pct": SELL_PCT}
    return HOLD


def main():
    """Answer every line on stdin (split on "\n" alone; an empty one too, with a hold) with one decision line on stdout,
    flushed at once, until end of input."""
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
