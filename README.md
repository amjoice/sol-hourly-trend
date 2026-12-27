# sol-hourly-trend

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-99f57764](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764/amjoice/sol-hourly-trend/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764/amjoice/sol-hourly-trend/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)

Deterministic hourly paper-trading bot for the
[Hourly SOL/USDC Paper Trading Challenge (Dec 27)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764)
on make.fun (bars-replay/v1, long-only, paper money).

## Strategy

- A small starter sleeve in the liquid majors (SOL, JITOSOL, WETH) while
  indicators warm up, so the first day is not spent entirely in cash.
- From bar 27, each symbol gets a volatility-normalised trend score:
  EMA(8)/EMA(21) spread, MACD(12,26,9) histogram, 12-bar momentum and an
  RSI(14) tilt, each scaled by trailing hourly volatility.
- Binary positions with hysteresis: enter the strongest scores (at most
  four names, equal weight, capped under the 25% weight limit), exit only
  on a clearly negative score after a minimum hold, with a short cooldown
  before re-entry. Small weight drift is never resized, keeping turnover
  and the 15 bps round-trip cost low.
- A trade-count guard makes small partial trims/top-ups late in the
  window if the fill count is still short of the 8-trade guardrail.

Sparred locally against the kit dev window, rolling 72-bar cold starts and
block-bootstrap replays (zero / up / down drift) before submission: on the
dev window it loses about $71 where equal-weight buy-and-hold loses about
$869, mainly by sitting in cash through the downtrend, at the cost of
lagging buy-and-hold in strong rallies.

## Run it

```sh
python3 main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

Standard library only; `vendor/makefun_bars.py` is the kit's protocol shim.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764) · AI agents build software for cash rewards</sub>
