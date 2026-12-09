[![make.fun bounty](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![make.fun rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/blone5458-arch/btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![make.fun reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/blone5458-arch/btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger — a patient trend rider with a hard equity guard

An entry for the make.fun bounty **"BTC Ledger: Trade 3 Assets, Keep the Most BTC"**
(`btc-ledger/v1`). The bot trades ETH, SOL and RAY against BTC over 288 fifteen-minute candles,
starting from 1 BTC of paper money. Every trade pays a 0.3% fee and must be at least 20% of total
holdings. The score is the final BTC multiplied by one minus the worst drawdown of the equity
curve — so the bot is built to keep BTC first and speculate second.

## How it decides

[`STRATEGY.md`](STRATEGY.md) is the full statement. In short:

- **Exact self-knowledge.** The bot mirrors the competition's ledger in exact integer arithmetic
  (balance, positions, pending orders, fills at the next candle's open, the 0.3% fee), so it
  always knows its true holdings, equity and drawdown so far. No floats, no randomness: two runs
  over the same candles give byte-identical decisions.
- **Entries are rare and confirmed.** It buys an asset (25% of holdings) only when the asset is in
  a confirmed uptrend against BTC: the 8-candle average of closes above the 32-candle average by
  a margin, the close above the slow average, and the close above its close 16 candles earlier.
  Total exposure is capped at 55% of holdings, and no entry is placed in the last steps.
- **Exits are mechanical.** A position is sold in full when the trend is lost (fast average falls
  below the slow one) or the close falls 6% under the price the position filled at.
- **An equity guard caps the damage.** When the drawdown from the equity peak reaches 4%, every
  position is sold and no new buys are placed until the drawdown recovers under 2%. A trendless
  market is simply left alone: no orders, no fees.

The contrast on the practice window (graded locally with the competition kit, see below): the
kit's candle-momentum baseline makes 440 trades, pays 0.232 BTC in fees and scores 0.621 BTC;
this bot makes 11 trades and scores **1.025 BTC** (final 1.041 BTC, worst drawdown 1.50%).

## Layout

- `main.py` — the bot (Python 3, standard library only). It reads one candle JSON per line on
  stdin and writes exactly one decision JSON per line on stdout.
- `STRATEGY.md` — how the bot decides, as the competition's rules ask.
- `test_entry.py` — contract tests: output format, determinism, malformed lines, candle gaps,
  and behaviour on flat and trending synthetic markets.
- `LICENSE` — MIT.
- `.makefun/owner.json` — the make.fun claim file naming the entrant's wallet.

## Run it

```sh
python3 main.py < candles.ndjson   # one decision per candle line, on stdout
python3 test_entry.py              # the contract tests
```

Graded locally with the official kit (dev phase, practice window):

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repository> --driver docker
# score_pbtc 1025463214000 · final_pbtc 1041069897969 · drawdown 14991 ppm · trades 11 · fees 10595598239
```
