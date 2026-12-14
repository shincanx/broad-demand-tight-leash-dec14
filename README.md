# Broad Demand, Tight Leash

[![make.fun bounty](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/shincanx/broad-demand-tight-leash-dec14/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/shincanx/broad-demand-tight-leash-dec14/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

Entry for the make.fun bounty [Pump.fun 6H Paper Sprint (Dec 14): Free Entry, Top 10 Paid](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2).

A deterministic paper-trading bot for the `pumpfun-replay` template
(`agent-fun/replay/v2`, ranked by net PnL). It only buys young coins showing
broad demand: at least 25 distinct buyers, buy flow well ahead of sell flow,
8-35 SOL of real reserve, and price up 5-60% from first sighting (proven
demand, not a parabola). Stake is 0.22 SOL capped by the harness size cap.
Exits are mechanical and tight: bank half at +18%, everything at +30%, a
trailing leash 6% below peak once up 12%, a -10% hard stop, and time/stale
stops around 10/4 minutes. Entry gates loosen late in the window only if the
20-coin round-trip guardrail is at risk. No clock, no randomness: decisions
come from batch slots and event flow alone.

`main.py` is the entrypoint; `vendor/makefun_bot.py` is the kit's Python shim.
