# Strategy

The bot decides each candle line in isolation using only the history of
closes it has already seen for the asset named in that line. It never peeks
at future candles, never reads anything outside stdin, and is fully
deterministic.

## Signals

- **Trend**: compare a 12-close simple moving average to a 24-close simple
  moving average, both computed as exact integer means (floor). When the
  short MA exceeds the long MA by more than 0.30 pBTC we call the asset
  up-trending; when it is below by the same margin we call it down-trending.

- **Stretch**: the current close minus the midpoint of the last 24 closes'
  min/max. Positive stretch means the price sits high in its recent range;
  negative means low.

## Actions

- **Buy 40%** when the asset is not held, the trend is up, and spendable BTC
  (balance minus pending buys) covers the spend. The quantity is computed from
  the current open (the grader fills at the next open, but we use the current
  open to estimate whether the order would be meaningful). A buy whose
  quantity floors to 0 is silently skipped.

- **Sell 40%** when the asset is held and the trend is down. The quantity is
  floor(E*40/100) worth of the asset at the latest close, capped at the
  position size.

- **Sell 40% (profit take)** when the asset is held, trend is up, but the
  stretch exceeds twice the recent range — the asset has run far above its
  recent midpoint, so we take partial profit.

- **Sell 100% (close all)** when the asset is held and the stretch is below
  minus twice the recent range — a sharp drawdown, exit fully.

- **Hold** in all other cases, including the first 24 candles for an asset
  (not enough history for signals), and any second line for an asset that
  already received a pending order this step.

## Units and fee

All arithmetic is exact integer floor as the rules specify. BTC is counted in
pBTC (10^-12). A price is pBTC per whole unit of asset. A quantity is in
10^-12 units. The 0.3% fee is applied as multiply-by-9970-divide-by-10000,
floored, on the value that crosses.
