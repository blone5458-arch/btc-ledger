# BTC Ledger entry: a patient trend rider with a hard equity guard (Python 3, standard library only).
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way, nothing else on either stream:
#   - In: one closed 15-minute candle per line, quoted in BTC:
#       {"asset":"ETH","t":<close, ms since the epoch>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
#     Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit; volume is always "0". Each step
#     sends one line per asset in the order ETH, SOL, RAY (an asset with no candle gets no line; at a step where
#     BTC has no candle no asset gets one).
#   - Out: exactly one decision per input line, for that line's asset, flushed before the next line is read:
#       {"action":"hold"}  |  {"action":"buy","pct":N}  |  {"action":"sell","pct":N}   (N a whole number 20..100)
#     Any other answer counts as a hold. Nothing is written before the first line or after the last.
#
# The market model the bot mirrors exactly (integer arithmetic only, no float anywhere):
#   - It starts with 1 BTC = 10^12 pBTC. Total holdings E = BTC balance + every position at its latest close.
#   - A buy of N spends floor(E * N / 100) pBTC, rejected at decision when that is more than the BTC balance less
#     the spends of buys still waiting to fill; it fills at the open of the asset's next candle with a 0.3% fee:
#     qty = floor(floor(spend * 9970 / 10000) * 10^12 / open), and the balance falls by the spend at the fill.
#   - A sell of N sells floor(floor(E * N / 100) * 10^12 / latest close), or the whole position when that is as
#     much or more; it fills at the next candle's open, proceeds = floor(floor(qty * open / 10^12) * 9970 / 10000).
#   - An order whose asset has no candle at the next step, or decided on the last step, never fills. At the end
#     every position is sold at its latest close with the same fee: that balance is the final BTC, F.
#   - The score is F * (1 - D), D the worst drawdown of the equity curve (holdings at each step's closes).
#
# The bot keeps an exact replica of that ledger (balance, quantities, pending orders resolved lazily at each
# asset's next line, which is arithmetically identical to the replay's fill-at-step-start because fills of
# different assets never interact), so it always knows its true positions, its equity and its drawdown so far.
# STRATEGY.md says how it decides; in short: it buys an asset only in a confirmed uptrend against BTC, sells on
# trend loss or a per-position stop, and an equity guard flattens everything and blocks new buys when the
# drawdown from the equity peak reaches GUARD_TRIP.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_NUM = 9970  # a fill keeps 9970 / 10000 of the amount: the 0.3% fee

FAST = 8            # fast SMA of closes, in candles (2 hours)
SLOW = 32           # slow SMA of closes, in candles (8 hours)
HISTORY = 96        # closes kept per asset
MOM_LAG = 16        # entry also wants the close above its close this many candles ago (4 hours)
BUY_PCT = 25        # size of one entry, percent of total holdings
MAX_INVESTED = 55   # no new entry while positions are worth more than this percent of holdings
STOP_PCT = 6        # per-position stop: sell when the close falls this percent under the fill price
GUARD_TRIP = 400    # equity guard trips at this drawdown from the peak, in hundredths of a percent (4.00%)
GUARD_REARM = 200   # ... and re-arms when the drawdown is back under this (2.00%)
LAST_ENTRY_STEP = 279  # no new entries this close to the 288-step end: they could not ride anywhere

HOLD = {"action": "hold"}


def after_fee(x):
    return x * FEE_NUM // 10_000


def value(qty, price):
    return qty * price // PBTC


class Asset:
    __slots__ = ("closes", "qty", "pending", "entry_price")

    def __init__(self):
        self.closes = []        # recent closes, oldest first, ints (pBTC)
        self.qty = 0            # position, 10^-12 units
        self.pending = None     # None or (side, amount, decided_t): a buy's spend or a sell's quantity
        self.entry_price = 0    # open the current position filled at (the stop's reference)


class Bot:
    def __init__(self):
        self.assets = {}
        self.btc = PBTC
        self.step_t = None      # close time of the step being answered
        self.steps_seen = 0     # distinct steps seen (the first line of a step counts it)
        self.peak = PBTC        # highest equity at a step close so far
        self.guard = False      # the equity guard: while set, flatten and place no buys

    # ----- the mirrored ledger -------------------------------------------------

    def equity(self):
        e = self.btc
        for a in self.assets.values():
            if a.qty > 0 and a.closes:
                e += value(a.qty, a.closes[-1])
        return e

    def invested_pct(self, e):
        inv = 0
        for a in self.assets.values():
            if a.qty > 0 and a.closes:
                inv += value(a.qty, a.closes[-1])
        return inv * 100 // e if e > 0 else 0

    def free_btc(self):
        """The balance less every waiting buy's spend: the most a new buy may spend, conservatively (a waiting
        sell's proceeds are not counted, as the replay does not count them either)."""
        free = self.btc
        for a in self.assets.values():
            if a.pending is not None and a.pending[0] == "buy":
                free -= a.pending[1]
        return free

    def resolve_pending(self, a, t, open_):
        """The order decided on this asset's previous line fills at this candle's open when this is the very next
        step; a later line means the asset had no candle at the next step and the order was rejected."""
        p = a.pending
        if p is None:
            return
        a.pending = None
        if t != p[2] + STEP_MS:
            return
        side, amount = p[0], p[1]
        if side == "buy":
            q = after_fee(amount) * PBTC // open_
            if q == 0:
                return  # rejected at the fill (zero_qty): no BTC taken
            self.btc -= amount
            a.qty += q
            a.entry_price = open_
        else:
            gross = value(amount, open_)
            self.btc += after_fee(gross)
            a.qty -= amount
            if a.qty <= 0:
                a.qty = 0
                a.entry_price = 0

    def finish_step(self):
        """A step's closes are all in: mark the equity, move the peak, work the guard."""
        e = self.equity()
        if e > self.peak:
            self.peak = e
        dd = (self.peak - e) * 10_000 // self.peak if self.peak > 0 else 0
        if self.guard:
            if dd <= GUARD_REARM:
                self.guard = False
        elif dd >= GUARD_TRIP:
            self.guard = True

    # ----- the strategy ----------------------------------------------------------

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_, close = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        if o == 0 or k == 0:
            return HOLD

        a = self.assets.setdefault(asset, Asset())
        if self.step_t is None or t != self.step_t:
            if self.step_t is not None:
                self.finish_step()
            self.step_t = t
            self.steps_seen += 1
        self.resolve_pending(a, t, o)
        a.closes.append(k)
        if len(a.closes) > HISTORY:
            del a.closes[: len(a.closes) - HISTORY]

        # A waiting order for this asset (decided on this very line is impossible: pending was just resolved, so
        # any pending here would be one decided earlier this step — there is at most one line an asset a step).
        if a.pending is not None:
            return HOLD

        if a.qty > 0:
            # The guard flattens everything; the stop and the trend loss close a position on their own.
            if self.guard:
                return self.sell_all(a, t)
            if a.entry_price and k * 100 <= a.entry_price * (100 - STOP_PCT):
                return self.sell_all(a, t)
            sma = self.smas(a)
            if sma is not None and sma[0] < sma[1]:
                return self.sell_all(a, t)
            return HOLD

        # No position in this asset: an entry needs the guard off, room under the exposure cap, cash the replay
        # will accept, and a confirmed uptrend.
        if self.guard or self.steps_seen > LAST_ENTRY_STEP:
            return HOLD
        sma = self.smas(a)
        if sma is None:
            return HOLD
        fast, slow = sma
        if not (fast * 10_000 >= slow * 10_030 and k * 1000 >= slow * 1005):
            return HOLD
        if len(a.closes) > MOM_LAG and a.closes[-1] <= a.closes[-1 - MOM_LAG]:
            return HOLD
        e = self.equity()
        if e == 0 or self.invested_pct(e) >= MAX_INVESTED:
            return HOLD
        want = e * BUY_PCT // 100
        if want == 0 or want > self.free_btc():
            return HOLD
        a.pending = ("buy", want, t)
        return {"action": "buy", "pct": BUY_PCT}

    @staticmethod
    def smas(a):
        if len(a.closes) < SLOW:
            return None
        fast = sum(a.closes[-FAST:]) // FAST
        slow = sum(a.closes[-SLOW:]) // SLOW
        return fast, slow

    def sell_all(self, a, t):
        """Sell 100%: sized by the replay as the whole position whenever that is as much or more, so this always
        closes the position at the next candle's open. The mirrored quantity follows the replay's own sizing."""
        e = self.equity()
        want = e  # pct = 100
        q = want * PBTC // a.closes[-1]
        a.pending = ("sell", q if q < a.qty else a.qty, t)
        return {"action": "sell", "pct": 100}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
