# STRATEGY.md — BTC Ledger bot

## The game

Start with 1.0 BTC of paper money. On every 15-minute candle line (ETH, SOL,
RAY quoted in BTC, in that order) answer buy / sell / hold with a whole-number
percent of total holdings (20–100). Every trade pays a 0.3% fee and fills at
the next candle's open. Score = final BTC × (1 − worst drawdown). An entry
needs at least one filled trade. The final window (2026-12-11T12:15Z →
2026-12-14T12:00Z, 288 steps) is recorded after entries close, so the bot must
be robust to a rising, flat, or falling window — it cannot know which one it
will get.

## How the bot decides

Per asset it keeps, in exact integer arithmetic (no floats anywhere):

- EMA(8), EMA(21), EMA(50) of the closes (scaled by 1,000,000).
- The 24-candle rolling high of the closes.
- A mirror of the replay ledger: BTC balance, quantities held, pending orders
  (a buy's spend is reserved until it fills), so sizing uses the same total
  holdings the engine uses. A pending order is treated as filled at the next
  candle's open when that candle closes exactly 15 minutes later, else
  rejected.

Entry — only when flat in the asset and after 60 warm-up candles, buy 33% of
total holdings when either leg fires:

1. **Dip-buy (main engine).** The close is at least 0.8% below the 24-candle
   rolling high AND the last two closes both rose (two-uptick stabilisation).
2. **Trend (supporting leg).** EMA8 is above EMA21 and EMA8 is rising.

Exit — one rule only, a wide disaster trailing stop: sell 100% when the close
falls 6% below the peak since entry. After a sell, the asset may not re-enter
for 8 steps. No new buys in the last 3 steps (an order decided on the last
step never fills).

Deliberately NOT used: an EMA-cross exit. Measured backtests show it churns
(37 trades on the practice window, score 0.97 vs 1.06). A tight trailing stop
(1.5–3%) also hurts: it exits on 15-minute noise and the re-entry misses the
run. The 6% stop never fired on the practice window; it exists only to cap a
genuine regime break in the final window.

## Measured optimisation pass (practice window, kit dataset, exact engine)

Simulator: a line-by-line mirror of the house ledger (integer arithmetic,
fills at next open, 0.3% fee, equity curve and score exactly as specified).
Windows: FULL = whole practice window (288 steps, 2026-12-01→04); H1 = first
half (flat/choppy); H2 = second half (rising); REV = practice prices
time-reversed with increasing timestamps (synthetic falling window).

| strategy | FULL score | FULL final | FULL DD | H1 | H2 | REV |
|---|---|---|---|---|---|---|
| hold (never trade) | 1.0000 | 1.0000 | 0.00% | — | — | — |
| kit momentum baseline | 0.6209 | 0.7880 | 21.20% | — | — | — |
| buy-and-hold 33% × 3 | 1.0544 | 1.0809 | 2.45% | 0.9750 | 1.0534 | 0.8216 |
| **this bot (locked)** | **1.0621** | **1.0889** | **2.45%** | **0.9863** | **1.0644** | **0.9828** |
| dip-only (0.8%) | 1.0650 | 1.0919 | 2.47% | 0.9968 | 1.0489 | 0.9828 |
| trend-only | 1.0621 | 1.0889 | 2.45% | 0.9863 | 1.0644 | 0.9828 |
| + EMA50 regime filter | 1.0607 | 1.0874 | 2.46% | 0.9845 | 1.0640 | 0.9720 |
| + EMA-cross exit | 0.9689 | 1.0248 | 5.46% | 0.9518 | 1.0440 | 0.9317 |
| buy 20% instead of 33% | 1.0372 | 1.0530 | 1.49% | 0.9906 | 1.0388 | 0.9829 |

Scores are BTC (final BTC × (1 − worst drawdown)). The locked bot trades 3
times on every window (one buy per asset, no exits) and beats the current
best dev-board entry (1.0520 BTC) on the practice window. The EMA50 regime
filter was tested on and off in all four windows and loses everywhere, so it
is not gating entries (EMA8 > EMA21 rising already is the trend filter); the
measurement is kept here so the choice is auditable. Both entry legs are live
in the shipped code and each is strong on its own (dip-only 1.0650, trend-only
1.0621 on FULL); in the practice windows the trend leg fires first, the dip
leg is the re-entry path after any exit.

## Determinism and limits

- Integer arithmetic only, no randomness, no clock, no network, no files.
- Pure Python 3 standard library; reads stdin lines until EOF, answers each
  line before the next is read, exits on EOF.
- Runs as `python3 -P -s /bot/main.py`; well under the 300 s wall budget
  (864 lines, O(1) work per line).
- Malformed input lines are answered with a hold, so the bot stays in
  lockstep whatever comes.
