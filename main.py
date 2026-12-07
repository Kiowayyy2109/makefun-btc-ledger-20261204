# BTC Ledger bot (btc-ledger/v1): hybrid trend + dip-buy on 15-minute candles.
#
# Strategy (measured optimisation pass documented in STRATEGY.md):
#   - Assets ETH, SOL, RAY quoted in BTC. Per asset, in exact integer
#     arithmetic: EMA(8), EMA(21), EMA(50) of the closes (scaled by 1e6), the
#     24-candle rolling high, and a mirror of the replay ledger (BTC balance,
#     quantities, reserved spend of unfilled buys) so sizing uses the same
#     total-holdings figure the engine uses.
#   - ENTER (flat in the asset, after 60 warm-up candles, buy 33% of total
#     holdings) when either leg fires:
#       * dip-buy: close at least 0.8% below the 24-candle rolling high AND
#         the last two closes both rose (two-uptick stabilisation);
#       * trend: EMA8 above EMA21 and EMA8 rising.
#   - EXIT: only a wide disaster trailing stop — sell 100% when the close
#     falls 6% below the peak since entry. No EMA-cross exit (measured: it
#     churns). After a sell the asset may not re-enter for 8 steps.
#   - No new buys in the last 3 steps of a 288-step window (an order decided
#     on the last step never fills).
#
# Determinism: integer arithmetic only, no randomness, no clock, no network,
# no files; pure Python 3 standard library. Protocol: one JSON candle per
# line in, exactly one JSON decision per line out, flushed immediately;
# malformed lines are answered with a hold so the bot stays in lockstep.

import json
import sys
from collections import deque

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
SCALE = 1_000_000

# Locked parameters (measured on the practice window, see STRATEGY.md):
MIN_BARS = 60            # warm-up candles before any entry
ROLL_WIN = 24            # rolling-high window (15-minute closes)
DIP_MILLI = 8            # dip threshold: 0.8% below the rolling high
TRAIL_PCT = 6            # trailing stop: 6% below the peak since entry
BUY_PCT = 33             # percent of total holdings per buy
MIN_PCT = 20             # engine minimum order size (percent)
COOLDOWN = 8             # steps after a sell before re-entry
STOP_NEW_BUY_STEP = 285  # no new buys from this step on (288 steps: 0..287)
ASSETS = ("ETH", "SOL", "RAY")

HOLD = {"action": "hold"}


def after_fee(x):
    """Net amount after the 0.3% trade fee, integer floor."""
    return (x * 9970) // 10000


def value(qty, price):
    """BTC value of qty units at price (both PBTC-scaled integers)."""
    return (qty * price) // PBTC


def ema_update(prev, close, n):
    """EMA with alpha 2/(n+1) on SCALE-scaled integers; seeds at the close."""
    if prev is None:
        return close * SCALE
    return (2 * close * SCALE + (n - 1) * prev) // (n + 1)


def _dip_depth_ok(st, c):
    """True when the close sits at least DIP_MILLI per mille below the
    24-candle rolling high: the dip leg of the entry signal. A missing
    rolling high (no candle seen yet) is never a dip."""
    if st.roll_high is None:
        return False
    return (st.roll_high - c) * 1000 >= st.roll_high * DIP_MILLI


def _rising_pair(closes):
    """True when the last two closes both rose: the two-uptick
    stabilisation that confirms a dip has stopped falling before the
    bot buys into it. Needs three closes to compare two steps."""
    return (len(closes) >= 3 and closes[-1] > closes[-2]
            and closes[-2] > closes[-3])


class AssetState:
    __slots__ = ("closes", "ema8", "ema21", "ema50", "prev_ema8", "roll_high",
                 "hi_deque", "held", "pending", "peak", "cooldown_until")

    def __init__(self):
        self.closes = []
        self.ema8 = None
        self.ema21 = None
        self.ema50 = None
        self.prev_ema8 = None
        self.roll_high = None
        self.hi_deque = deque()  # (index, close) pairs, decreasing by close
        self.held = False
        self.pending = None  # (side, t_decided, amount): spend for buy, qty for sell
        self.peak = None
        self.cooldown_until = -1


class Bot:
    def __init__(self):
        self.btc = PBTC
        self.qty = {a: 0 for a in ASSETS}
        self.latest = {}
        self.reserved = 0  # spend of buy orders still waiting to fill
        self.assets = {a: AssetState() for a in ASSETS}
        self.cur_t = 0

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0 and a in self.latest:
                e += value(q, self.latest[a])
        return e

    def _settle_buy(self, st, asset, cd, amount, filled):
        """Settle a pending buy: its spend is always released from the
        reserve; only a fill at the next candle's open converts it into a
        position (qty bought at the open, peak set to the fill close)."""
        self.reserved -= amount
        if not filled:
            return
        q = (after_fee(amount) * PBTC) // cd["o"]
        if q > 0:
            self.btc -= amount
            self.qty[asset] += q
            st.held = True
            st.peak = cd["c"]

    def _settle_sell(self, st, asset, cd, amount, filled):
        """Settle a pending sell: only a fill credits the BTC proceeds (net
        of fee) and clears the position; a rejected sell leaves the holding
        exactly as it was."""
        if not filled:
            return
        self.btc += after_fee(value(amount, cd["o"]))
        self.qty[asset] = 0
        st.held = False
        st.peak = None

    def _apply_pending(self, asset, cd):
        """Settle the asset's pending order at this candle.

        The order fills at this candle's open when this candle is the very
        next step after the decision (t == t_decided + STEP_MS); on any other
        timestamp the engine rejected it (a skipped candle), so a buy simply
        releases its reserved spend and a sell leaves the position untouched.
        """
        st = self.assets[asset]
        if st.pending is None:
            return
        side, t0, amount = st.pending
        st.pending = None
        filled = cd["t"] == t0 + STEP_MS
        if side == "buy":
            self._settle_buy(st, asset, cd, amount, filled)
        else:
            self._settle_sell(st, asset, cd, amount, filled)

    def _update_indicators(self, st, c):
        """Advance one asset's indicators by one close: the three EMAs and
        the rolling high over the last ROLL_WIN closes (incl. current), the
        latter kept in a monotonic deque so each line costs O(1) amortised
        instead of rescanning the whole window."""
        st.closes.append(c)
        st.ema8 = ema_update(st.ema8, c, 8)
        st.ema21 = ema_update(st.ema21, c, 21)
        st.ema50 = ema_update(st.ema50, c, 50)
        i = len(st.closes) - 1
        dq = st.hi_deque
        while dq and dq[0][0] <= i - ROLL_WIN:
            dq.popleft()
        while dq and dq[-1][1] <= c:
            dq.pop()
        dq.append((i, c))
        st.roll_high = dq[0][1]

    def decide(self, step, cd):
        asset = cd["asset"]
        st = self.assets[asset]
        self.cur_t = cd["t"]
        st.prev_ema8 = st.ema8
        self._apply_pending(asset, cd)
        self.latest[asset] = cd["c"]
        c = cd["c"]
        self._update_indicators(st, c)
        if st.held and st.peak is not None and c > st.peak:
            st.peak = c
        if st.held:
            if self._exit_signal(st, c):
                return self._sell(st, asset, step)
            return HOLD
        if step >= STOP_NEW_BUY_STEP:
            return HOLD
        if step < st.cooldown_until:
            return HOLD
        if self._dip_signal(st, c) or self._trend_signal(st, c):
            return self._buy(st, asset, step)
        return HOLD

    def _exit_signal(self, st, c):
        """Wide disaster trailing stop only: sell 100% when the close falls
        TRAIL_PCT below the peak since entry. The peak is the highest close
        seen while held, so a slow grind down trips it exactly once the
        drawdown from the peak crosses the threshold."""
        if st.peak is None:
            return False
        return c * 100 < st.peak * (100 - TRAIL_PCT)

    def _dip_signal(self, st, c):
        if len(st.closes) < MIN_BARS:
            return False
        return _dip_depth_ok(st, c) and _rising_pair(st.closes)

    def _trend_signal(self, st, c):
        if len(st.closes) < MIN_BARS:
            return False
        if st.ema8 <= st.ema21:
            return False
        return st.prev_ema8 is None or st.ema8 > st.prev_ema8

    def _buy_size(self, equity):
        """Percent of total holdings to spend on one buy: the locked 33%,
        capped by what the unreserved BTC balance can actually cover, so a
        second asset's buy never over-commits while the first is still
        pending. Returns 0 when nothing can be spent."""
        avail = self.btc - self.reserved
        if avail <= 0 or equity <= 0:
            return 0
        return min(BUY_PCT, (avail * 100) // equity)

    def _buy(self, st, asset, step):
        equity = self.equity()
        pct = self._buy_size(equity)
        if pct < MIN_PCT:
            return HOLD
        spend = (equity * pct) // 100
        st.pending = ("buy", self.cur_t, spend)
        self.reserved += spend
        return {"action": "buy", "pct": pct}

    def _sell(self, st, asset, step):
        equity = self.equity()
        q = (equity * PBTC) // self.latest[asset]
        q = min(q, self.qty[asset])
        st.pending = ("sell", self.cur_t, q)
        st.cooldown_until = step + COOLDOWN
        st.held = False
        return {"action": "sell", "pct": 100}


def _is_price_string(v):
    """A protocol price is a non-empty ASCII digit string of sane length,
    and not all zeros: a zero price is not a tradeable candle, so a line
    carrying one is malformed and answered with a hold."""
    return (isinstance(v, str) and v.isascii() and v.isdigit()
            and 0 < len(v) <= 20 and v.strip("0") != "")


def parse_line(line):
    """Return HOLD for a malformed line, or None when the line is a
    well-formed candle for a tracked asset (the caller then decides)."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    if not isinstance(asset, str) or asset not in ASSETS:
        return HOLD
    if type(t) is not int or t < 0:
        return HOLD
    if not _is_price_string(c.get("open")) or not _is_price_string(c.get("close")):
        return HOLD
    return None


def _handle_line(bot, state, line):
    """Process one input line and return the decision dict to emit.

    `state` carries the step counter and the last timestamp seen, so the
    step advances exactly once per distinct timestamp across the whole
    stream (the engine interleaves the three assets per step). Malformed
    lines and out-of-order candles are answered with a hold and never
    touch the bot, which keeps the bot's ledger mirror in lockstep with
    the engine whatever arrives.
    """
    if parse_line(line) is not None:
        return HOLD
    c = json.loads(line)
    t = c["t"]
    if state["last_t"] is not None and t < state["last_t"]:
        # Out-of-order candle: the step counter assumes non-decreasing
        # timestamps, so hold instead of letting the step go backwards.
        return HOLD
    if state["last_t"] is None or t != state["last_t"]:
        state["step"] += 1
        state["last_t"] = t
    cd = {"asset": c["asset"], "t": t, "o": int(c["open"]),
          "c": int(c["close"])}
    return bot.decide(state["step"], cd)


def main():
    bot = Bot()
    state = {"step": -1, "last_t": None}
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        decision = _handle_line(bot, state, line)
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


main()
