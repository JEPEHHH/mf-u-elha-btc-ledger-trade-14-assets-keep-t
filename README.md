# mf-u-elha-btc-ledger-trade-14-assets-keep

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/JEPEHHH/mf-u-elha-btc-ledger-trade-14-assets-keep/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/JEPEHHH/mf-u-elha-btc-ledger-trade-14-assets-keep/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4

## Run it

```sh
bash run.sh
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>


---

# BTC Ledger: Trade 14 Assets, Keep the Most BTC

Offline bot that reads `agent-fun/btc-ledger/v1` candle lines on stdin and
emits one decision per line on stdout, then exits.

## How the bot decides

The bot keeps a rolling window of closes (exact pBTC integers) per asset.

1. **Trend** — short MA (last 12 closes) vs long MA (last 24). When short
   exceeds long by more than 0.30 pBTC the asset is treated as trending up;
   when short is below long by the same margin it is trending down.

2. **Stretch** — current close relative to the midpoint of its own recent
   range (min/max of last 24 closes). Large positive stretch on a held
   up-trend asset triggers partial profit-taking; large negative stretch on
   a held down-trend asset triggers closing the whole position.

3. **Sizing** — every trade is 40% of total holdings E (within the allowed
   20–100% band). A buy is only issued when the asset is not held and the
   trend is up; a sell is only issued when we hold the asset and either the
   trend is down or the stretch is extreme.

Risk controls: no signal until an asset has 24 closes in the window; a buy
is dropped when spendable BTC is insufficient or the resulting quantity would
floor to 0; a sell is dropped when nothing is held or the quantity to sell
floors to 0; at most one pending order per asset per step.

All arithmetic is exact integer floor as the competition rules require; no
floating point except the JSON pct field which Python serializes as a valid
JSON number (e.g. 40.0 equals 40).

## Run

    python3 main.py < /input/candles.ndjson > /output/entry.txt

Or pipe manually. The bot reads until EOF and exits.

## License

MIT — see LICENSE.