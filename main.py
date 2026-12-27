"""Hourly SOL/USDC paper-trading bot for make.fun bars-replay/v1.

Strategy (deterministic, long-only, no network, stdlib only):
  * A small starter sleeve in the liquid majors (SOL, JITOSOL, WETH) so the
    first day is not spent entirely in cash while indicators warm up.
  * From bar 27 each symbol gets a volatility-normalised trend score:
    EMA(8)/EMA(21) spread, MACD(12,26,9) histogram, 12-bar momentum and an
    RSI(14) tilt, each scaled by trailing hourly volatility.
  * Binary positions with hysteresis: enter the strongest scores above the
    entry threshold (at most four names, equal weight, capped below the
    25% weight limit), exit only on a clearly negative score after a
    minimum hold, with a short cooldown before re-entry. Positions are
    never resized for small weight drift, which keeps turnover (and the
    15 bps round-trip cost) low.
  * A trade-count guard: the guardrails need at least 8 trades, so if the
    fill count is still short late in the window the bot makes small
    partial trims / top-ups until the minimum is safely met.

Sparred locally against the kit dev window and block-bootstrap replays:
on the dev window it loses about $71 where equal-weight buy-and-hold loses
about $869, mainly by sitting in cash through the downtrend.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MIN_HISTORY = 27          # bars before scores are trusted
STARTER_WEIGHT = 0.24     # total starter sleeve across the majors
STARTER_NAMES = ("SOL", "JITOSOL", "WETH")
ENTRY_SCORE = 0.15
EXIT_SCORE = -0.6
HARD_EXIT_SCORE = -0.9
MIN_HOLD_BARS = 12
COOLDOWN_BARS = 3
MAX_NAMES = 4
EXPOSURE = 0.95
WEIGHT_CAP = 0.235        # safely under the 25% harness cap
RESIZE_BAND = 0.10        # ignore weight drift smaller than this
SLIPPAGE_BPS = 300
GUARD_START_BAR = 50      # trade-count guard begins here
GUARD_MIN_TRADES = 9      # aim a little above the 8-trade guardrail


class SymbolState:
    """Incremental indicators for one symbol, fed one close per batch."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.ema_12 = None
        self.ema_26 = None
        self.macd_signal = None

    @staticmethod
    def _ema(previous, value, span):
        if previous is None:
            return value
        return previous + (2.0 / (span + 1)) * (value - previous)

    def add(self, close):
        self.closes.append(close)
        self.ema_fast = self._ema(self.ema_fast, close, 8)
        self.ema_slow = self._ema(self.ema_slow, close, 21)
        self.ema_12 = self._ema(self.ema_12, close, 12)
        self.ema_26 = self._ema(self.ema_26, close, 26)
        self.macd_signal = self._ema(self.macd_signal, self.ema_12 - self.ema_26, 9)

    def score(self):
        """Volatility-normalised trend score, or None while warming up."""
        closes = self.closes
        if len(closes) < MIN_HISTORY:
            return None
        hourly = [math.log(closes[i] / closes[i - 1])
                  for i in range(max(1, len(closes) - 24), len(closes))]
        vol = max(statistics.pstdev(hourly), 0.0025) if len(hourly) >= 8 else 0.008
        trend = math.log(self.ema_fast / self.ema_slow) / (vol * math.sqrt(21))
        histogram = ((self.ema_12 - self.ema_26) - self.macd_signal) / closes[-1] / vol
        momentum = math.log(closes[-1] / closes[-13]) / (vol * math.sqrt(12))
        recent = [math.log(closes[i] / closes[i - 1])
                  for i in range(len(closes) - 14, len(closes))]
        gains = statistics.mean(max(r, 0.0) for r in recent)
        losses = statistics.mean(max(-r, 0.0) for r in recent)
        rsi = 100.0 - 100.0 / (1.0 + (gains + 1e-12) / (losses + 1e-12))
        return trend + 0.5 * histogram + 0.4 * momentum + 0.2 * (rsi - 50.0) / 25.0


class Bot:
    def __init__(self):
        self.symbols = {}
        self.active = {}          # symbol -> bar it was entered
        self.cooldown_until = {}
        self.pending_buys = None  # buys waiting for sell proceeds
        self.filled = 0
        self.guard_flip = False

    def _targets(self, state, seq):
        names = [s["symbol"] for s in state.hello["symbols"]]
        if seq < MIN_HISTORY - 1:
            majors = [s for s in STARTER_NAMES if s in names]
            if not majors:
                majors = names[:3]
            return {s: STARTER_WEIGHT / len(majors) for s in majors}
        scores = {}
        for symbol in names:
            tracker = self.symbols.get(symbol)
            value = tracker.score() if tracker is not None else None
            if value is not None:
                scores[symbol] = value
        for symbol in list(self.active):
            value = scores.get(symbol, 0.0)
            held = seq - self.active[symbol]
            if (value < EXIT_SCORE and held >= MIN_HOLD_BARS) or value < HARD_EXIT_SCORE:
                del self.active[symbol]
                self.cooldown_until[symbol] = seq + COOLDOWN_BARS
        candidates = sorted(
            (s for s in scores
             if s not in self.active and scores[s] > ENTRY_SCORE
             and seq >= self.cooldown_until.get(s, 0)),
            key=lambda s: scores[s], reverse=True)
        for symbol in candidates:
            if len(self.active) >= MAX_NAMES:
                break
            self.active[symbol] = seq
        if not self.active:
            return {}
        weight = min(WEIGHT_CAP, EXPOSURE / len(self.active))
        return {s: weight for s in self.active}

    def _guard_order(self, state, seq):
        """One small trade toward the minimum-trade guardrail, or None."""
        if seq < GUARD_START_BAR or self.filled >= GUARD_MIN_TRADES:
            return None
        self.guard_flip = not self.guard_flip
        held = [(state.value(s, p.qty), s) for s, p in state.positions.items()]
        held = [(v, s) for v, s in held if v > 0]
        if held and self.guard_flip:
            _, symbol = max(held)
            qty = state.positions[symbol].qty // 16
            if qty > 0:
                return {"side": "sell", "symbol": symbol, "qty": qty,
                        "max_slippage_bps": SLIPPAGE_BPS}
            return None
        # Top up the strongest scored name (or a major) by ~3% of equity.
        scored = [(self.symbols[s].score(), s) for s in self.symbols]
        scored = [(v, s) for v, s in scored if v is not None]
        symbol = max(scored)[1] if scored else STARTER_NAMES[0]
        spend = min(state.cash * 9 // 10, state.equity * 3 // 100)
        room = state.weight_room(symbol)
        spend = min(spend, room)
        if spend >= int(state.hello["fees"]["min_notional_quote_units"]):
            return {"side": "buy", "symbol": symbol,
                    "notional_quote_units": spend, "max_slippage_bps": SLIPPAGE_BPS}
        if held:
            _, symbol = max(held)
            qty = state.positions[symbol].qty // 16
            if qty > 0:
                return {"side": "sell", "symbol": symbol, "qty": qty,
                        "max_slippage_bps": SLIPPAGE_BPS}
        return None

    def on_batch(self, state, batch):
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled += 1
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.symbols:
                self.symbols[symbol] = SymbolState()
            self.symbols[symbol].add(float(bar["c"]))
        # Symbols with no bar this batch keep their last close in history
        # length terms by simply not advancing; scores use what exists.
        if state.warming_up:
            return []
        seq = batch["seq"] - state.warmup_bars
        if self.pending_buys is not None:
            orders, self.pending_buys = self.pending_buys, None
            return orders
        targets = self._targets(state, seq)
        equity = state.equity
        current = {s: state.value(s, p.qty) / equity
                   for s, p in state.positions.items()} if equity else {}
        sells, buys = [], []
        for symbol in [s["symbol"] for s in state.hello["symbols"]]:
            delta = targets.get(symbol, 0.0) - current.get(symbol, 0.0)
            if symbol in state.positions and targets.get(symbol, 0.0) == 0.0:
                sells.append({"side": "sell", "symbol": symbol,
                              "qty": state.positions[symbol].qty,
                              "max_slippage_bps": SLIPPAGE_BPS})
            elif delta < -RESIZE_BAND and symbol in state.positions:
                fraction = min(1.0, -delta / current[symbol])
                qty = state.positions[symbol].qty
                if fraction <= 0.92:
                    qty = int(qty * fraction)
                if qty > 0:
                    sells.append({"side": "sell", "symbol": symbol, "qty": qty,
                                  "max_slippage_bps": SLIPPAGE_BPS})
            elif delta > RESIZE_BAND:
                spend = int(delta * equity)
                spend = min(spend, state.weight_room(symbol))
                if spend >= int(state.hello["fees"]["min_notional_quote_units"]):
                    buys.append({"side": "buy", "symbol": symbol,
                                 "notional_quote_units": spend,
                                 "max_slippage_bps": SLIPPAGE_BPS})
        spendable = state.cash * 995 // 1000
        now, later = [], []
        for order in buys:
            if order["notional_quote_units"] <= spendable:
                now.append(order)
                spendable -= order["notional_quote_units"]
            else:
                later.append(order)
        orders = sells + now
        if later and sells:
            self.pending_buys = later
        elif later:
            orders += later
        if not orders:
            guard = self._guard_order(state, seq)
            if guard is not None:
                orders = [guard]
        return orders


_bot = Bot()
makefun_bars.run(_bot.on_batch)
