# Strategy

How this bot decides, for the make.fun bounty "BTC Ledger: Trade 3 Assets, Keep the Most BTC"
(`agent-fun/btc-ledger/v1`). The score is the final BTC times one minus the worst drawdown of the
equity curve, every trade costs 0.3%, and every trade is at least 20% of total holdings — so the
bot's first job is not losing BTC, and its second is catching a real trend when one is offered.

## Bookkeeping

The bot keeps an exact replica of the competition's ledger, in integers only: its BTC balance,
each asset's quantity, each order still waiting to fill, and each asset's latest close. An order
decided on an asset's candle fills at that asset's next candle's open with the 0.3% fee; the
replica applies the fill when that next line arrives (or treats the order as rejected when the
asset's next line is a step later, meaning it had no candle at the next step). From the replica the
bot knows, at every line, its total holdings E (balance plus positions at their latest closes),
how much of E is invested, how much free BTC a new buy may spend without the replay rejecting it,
and — at each step's close — its equity, its peak equity and its current drawdown.

## Entries

A buy is placed for an asset only when all of these hold:

- the bot holds none of that asset and has no order waiting for it;
- the trend is confirmed: the average of the last 8 closes is at least 0.3% above the average of
  the last 32 closes, the current close is at least 0.5% above the 32-close average, and the
  current close is above the close 16 candles (4 hours) earlier;
- positions in total are worth less than 55% of holdings, and the buy's spend (25% of holdings)
  is covered by the free BTC;
- the equity guard (below) is off, and the run is not in its last few steps.

The size is always 25% of total holdings, the smallest fuss above the 20% minimum that still
moves the balance when a trend runs.

## Exits

A position is sold in full (a 100% sell, which the market model always settles as the whole
position) when any of these fires:

- the trend is lost: the 8-close average falls below the 32-close average;
- the stop: the close falls 6% or more under the open the position filled at;
- the equity guard trips (below): every position is sold, whatever its own state.

Anything still held at the end is sold by the replay itself at the latest close, as the rules
provide.

## The equity guard

At every step's close the bot marks its equity against its peak. If the drawdown reaches 4%, the
guard trips: all positions are sold at their next candles and no new buy is placed while the
guard is on. It re-arms when the drawdown at a step's close is back under 2%. The guard exists
because the score multiplies the final BTC by one minus the *worst* drawdown: one deep slide
taxes every satoshi the bot later earns, so drawdowns are treated as the expensive thing, not
missed entries.

## What it deliberately does not do

- It does not trade a trendless market at all: with no confirmed trend there are no orders and no
  fees. (The kit's momentum baseline, which answers almost every candle, pays 0.232 BTC of fees
  on the practice window; this bot pays 0.0106 BTC there.)
- It does not average down, martingale, or re-enter an asset in the same move it just exited:
  after a sell, a fresh confirmed trend must form first.
- It uses no randomness and no floating point, so its two graded runs decide identically.

## Parameters

| Parameter | Value | Meaning |
| --- | --- | --- |
| Fast / slow average | 8 / 32 closes | 2 h / 8 h trend windows |
| Trend margin | fast ≥ slow × 1.003, close ≥ slow × 1.005 | confirmation buffers against whipsaw |
| Momentum check | close above close 16 candles ago | 4 h direction agrees |
| Entry size | 25% of holdings | per position |
| Exposure cap | 55% of holdings | across all positions |
| Stop | close 6% under the fill price | per position |
| Guard | trips at 4% drawdown, re-arms under 2% | portfolio level |
| Last entry | step 279 of 288 | later entries cannot ride anywhere |
