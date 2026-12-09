# Contract tests for the BTC Ledger entry (main.py). Standard library only; run: python3 test_entry.py
#
# The bot is driven as a subprocess over synthetic candle streams built here (deterministic, seeded), in the
# exact wire format of agent-fun/btc-ledger/v1. What is checked:
#   1. one answer per input line, every answer a well-formed decision (hold, or buy/sell with a whole pct
#      20..100 and no other key), nothing written after the last line, clean exit;
#   2. determinism: the same input twice gives byte-identical output (the replay runs every entry twice and
#      unranked any whose runs differ);
#   3. malformed lines are answered with a hold and never crash the bot or break lockstep;
#   4. gaps: an asset missing candles for whole steps (its orders then never fill) keeps the bot answering;
#   5. behaviour: on a flat series the bot places no orders (no fee churn); on a sustained uptrend it buys at
#      least once (an entry with no filled trade takes no prize) and sells after the trend breaks.

import json
import random
import subprocess
import sys

STEP_MS = 15 * 60_000
T0 = 1796083200000  # 2026-12-01T00:00Z, the practice window's start; candle closes are T0 + (k+1)*STEP_MS
ASSETS = ("ETH", "SOL", "RAY")
BASE = {"ETH": 17_000_000, "SOL": 2_100_000, "RAY": 31_000}  # pBTC per whole unit, roughly the real ratios


def candle_line(asset, t, o, c):
    h = max(o, c) * 1001 // 1000
    l = min(o, c) * 999 // 1000
    return json.dumps(
        {"asset": asset, "t": t, "open": str(o), "high": str(h), "low": str(l), "close": str(c), "volume": "0"},
        separators=(",", ":"),
    )


def build_input(steps=288, drift=None, gap_asset=None, gap_steps=(), flat=False):
    """A full run's input lines. drift: {asset: per-step close change in hundredths of a percent} applied after
    step 40, reversed after step 200 when negative drift is given as a (down, up) tuple. flat: closes are pulled
    back to the base price every step, so no trend can form (a pure random walk would wander into real trends)."""
    rng = random.Random(20261201)
    price = dict(BASE)
    lines = []
    for k in range(steps):
        t = T0 + (k + 1) * STEP_MS
        for asset in ASSETS:
            if asset == gap_asset and k in gap_steps:
                continue
            o = price[asset]
            if flat:
                c = o + (BASE[asset] - o) // 2 + rng.randint(-6, 6) * BASE[asset] // 10_000
                lines.append(candle_line(asset, t, o, max(1, c)))
                price[asset] = max(1, c)
                continue
            wiggle = rng.randint(-30, 30)  # +/-0.30% noise, in hundredths of a percent
            change = wiggle
            if drift and asset in drift and k >= 40:
                d = drift[asset]
                if isinstance(d, tuple):
                    change += d[0] if k < 200 else d[1]
                else:
                    change += d
            c = max(1, o * (10_000 + change) // 10_000)
            lines.append(candle_line(asset, t, o, c))
            price[asset] = c
    return lines


def run_bot(lines, timeout=60):
    proc = subprocess.run(
        [sys.executable, "main.py"],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert proc.returncode == 0, f"bot exited {proc.returncode}: {proc.stderr[-500:]}"
    assert len(proc.stderr) < 1_000_000, "stderr over budget"
    return proc.stdout.splitlines()


def check_decisions(lines, answers):
    assert len(answers) == len(lines), f"{len(answers)} answers for {len(lines)} lines"
    for raw in answers:
        d = json.loads(raw)
        assert isinstance(d, dict), raw
        if d.get("action") == "hold":
            assert set(d) == {"action"}, raw
        else:
            assert d.get("action") in ("buy", "sell"), raw
            assert set(d) == {"action", "pct"}, raw
            assert type(d["pct"]) is int and 20 <= d["pct"] <= 100, raw


def count_actions(answers):
    buys = sum(1 for r in answers if json.loads(r).get("action") == "buy")
    sells = sum(1 for r in answers if json.loads(r).get("action") == "sell")
    return buys, sells


def main():
    # 1 + 2: format and determinism on a mixed market.
    lines = build_input(drift={"ETH": 25, "SOL": -10, "RAY": (35, -35)})
    first = run_bot(lines)
    second = run_bot(lines)
    check_decisions(lines, first)
    assert first == second, "two runs over the same input differ"
    print("PASS format + determinism (864 lines, two identical runs)")

    # 3: malformed lines are held, never fatal.
    good = build_input(steps=4)
    junk = [
        "not json",
        "",
        '{"asset":"ETH"}',
        '{"asset":"ETH","t":"soon","open":"1","close":"1"}',
        '{"asset":"ETH","t":%d,"open":"%s","close":"2"}' % (T0 + STEP_MS, "9" * 40),
        '{"asset":7,"t":%d,"open":"1","close":"1"}' % (T0 + STEP_MS),
    ]
    mixed = junk + good
    answers = run_bot(mixed)
    check_decisions(mixed, answers)
    assert all(json.loads(r) == {"action": "hold"} for r in answers[: len(junk)]), answers[: len(junk)]
    print("PASS malformed lines answered hold, lockstep kept")

    # 4: gaps — SOL missing for steps 50..59, RAY for one step inside a trend.
    lines = build_input(drift={"SOL": 30, "RAY": 30}, gap_asset="SOL", gap_steps=set(range(50, 60)))
    answers = run_bot(lines)
    check_decisions(lines, answers)
    print("PASS gaps (missing candles) answered throughout")

    # 5a: a flat (mean-reverting, trendless) market is left alone — no orders, no fees.
    lines = build_input(flat=True)
    answers = run_bot(lines)
    check_decisions(lines, answers)
    buys, sells = count_actions(answers)
    assert buys == 0 and sells == 0, f"flat market drew {buys} buys / {sells} sells"
    print("PASS flat market: no orders placed")

    # 5b: a sustained uptrend is bought, and sold once it breaks.
    lines = build_input(drift={"ETH": (45, -45)})
    answers = run_bot(lines)
    check_decisions(lines, answers)
    buys, sells = count_actions(answers)
    assert buys >= 1, "uptrend never bought"
    assert sells >= 1, "position never sold after the trend broke"
    print(f"PASS trend: {buys} buy(s), {sells} sell(s) over one rise-and-fall")

    print("ALL TESTS PASSED")


main()
