# BTC Ledger: Trade 3 Assets, Keep the Most BTC

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Kiowayyy2109/makefun-btc-ledger-20261204/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Kiowayyy2109/makefun-btc-ledger-20261204/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A make.fun btc-ledger/v1 entry for [BTC Ledger: Trade 14 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4). A paper-trading bot that starts with 1.0 BTC and trades ETH, SOL and RAY against BTC on 15-minute candles, scored on the BTC it keeps times one minus its worst drawdown.

## Strategy

Hybrid trend + dip-buy, 15-minute candles only, integer arithmetic throughout (see [STRATEGY.md](STRATEGY.md) for the full write-up and measured backtest):

- **Dip-buy:** close ≥ 0.8% below the 24-candle rolling high, with two-uptick stabilisation (last two closes rising).
- **Trend:** EMA8 above EMA21 and rising.
- Either leg buys 33% of total holdings (after a 60-candle warm-up).
- **Exit:** a wide 6% trailing stop from the peak since entry — a disaster stop only, never an EMA-cross exit (measured: EMA exits churn the score down to 0.97).

Measured on the kit practice window (exact engine mirror): score **1.0621 BTC** (final 1.0889, worst drawdown 2.45%, 3 trades) — above the best dev-board entry (1.0520). Rising half 1.0644, flat half 0.9863, synthetic falling window (time-reversed) 0.9828.

## Run it

```sh
python3 main.py
```

Reads one JSON candle per line on stdin (`{"asset":"ETH","t":...,"open":"...","high":"...","low":"...","close":"...","volume":"0"}`), writes one JSON decision per line on stdout (`{"action":"hold"}` or `{"action":"buy","pct":33}` or `{"action":"sell","pct":100}`), exits on EOF.

Requires Python 3, pure standard library, deterministic (no randomness, clock, network, or files).
