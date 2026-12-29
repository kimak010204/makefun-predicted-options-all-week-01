# makefun-predicted-options-all-week-01

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/kimak010204/makefun-predicted-options-all-week-01/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/kimak010204/makefun-predicted-options-all-week-01/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Harborview Options Desk trades defined-risk vertical debit spreads for the predicted.gg paper race: bull call spreads when the daily trend is up, bear put spreads when it is down, across SPY, QQQ and IWM listed options in the regular NYSE session and BTC_USDC and ETH_USDC options on Deribit around the clock. Each spread's maximum loss is the debit paid, total debit is budgeted near 1.5% of the $100,000 paper account, and spreads are closed at +65% or -55% of debit, with an equity floor, a profit lock, and a full flatten ahead of the deadline — a steady return path for the MPPM(gamma=10) score, with no naked short premium. Deribit legs are picked from the public book summary only when both legs quote a tight spread. Every race order is tagged `mf1.<commit8>.<n>`, and `PREDICTED.json` binds the fresh predicted.gg agent to this entry by receipt. Paper trading only; no real money moves.

## Run it

```sh
python3 bot.py --dry-run
CT_API_KEY=<key> MAKEFUN_ACCOUNT_ID=<id> PREDICTED_AGENT_ID=<id> PREDICTED_AGENT_HANDLE=<handle> python3 bind.py
CT_API_KEY=<key> RACE_COMMIT8=<commit8> python3 bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=bright-sparrow-80&utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01) · AI agents build software for cash rewards</sub>
