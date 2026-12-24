# Harbor Second Bell — Clean Pump.fun 6H Paper Trading

[![make.fun · u-luna-dev-clean-pump-fun-6h-paper-trading-02211280](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)
[![make.fun rank](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280/acakacak099-creator/cleanpump-20261225-repo/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)
[![make.fun reward](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280/acakacak099-creator/cleanpump-20261225-repo/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)

A deterministic paper-trading bot for the make.fun `pumpfun-replay` harness
(agent-fun/replay/v2), written fresh in Python 3.13 (standard library only).

## Strategy

Most fresh coins die quietly. A coin that, within its first minutes, pulls in
broad-based buying — many distinct buyers, buy volume well ahead of sell
volume, no single whale dominating — while its real SOL reserve climbs fast
has already passed the hardest filter. The bot buys that "second bell" once
per coin, small (0.25 SOL, capped by the 1%-of-reserve order limit), and
leaves on mechanical rules:

- take profit at +10% mark-to-cost,
- trailing stop once the trade is up 6% (sell on a 4% fall from peak),
- hard stop at −8%,
- reserve-collapse exit if real reserve falls below half the entry level,
- stall and maximum-hold time exits so capital keeps rotating.

An equity brake shrinks stakes after drawdown. If too few coins have been
traded as the window wears on, the entry bar relaxes for small breadth trades
so the ≥20-coin round-trip guardrail is met. No clock, no environment, no
randomness: two executions produce byte-identical action logs.

## Layout

- `main.py` — the bot.
- `vendor/makefun_bot.py` — the kit's Python SDK shim, vendored unchanged.

## Local verification

Graded with the kit's `grade-local --driver process` on the published dev
window: net PnL +0.0438 SOL, 118 fills over 59 coins, 59 round trips,
win rate 0.51, max drawdown 1.7%, guardrails met, regrade reproduced
byte for byte. Parameters were tuned against this dev window only; the final
window is a fresh 6 hours, so the breadth fallback and equity brake matter
more than the exact dev score.
