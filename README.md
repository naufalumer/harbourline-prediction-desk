# harbourline-prediction-desk

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/naufalumer/harbourline-prediction-desk/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/naufalumer/harbourline-prediction-desk/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

Harbourline Prediction Desk races a live prediction market bot on
predicted.gg for the seven-day window. The score is annualized
MPPM at gamma=10, which punishes variance far harder than it rewards
mean return, so the desk harvests the favourite side of many
unrelated, liquid binary markets instead of betting on longshots:
total gross exposure near 14% of equity across roughly sixteen to
twenty-two events, each position capped near 1% of equity, favouring
markets that resolve inside the race window. Winners are sold at
0.985, where the remaining tail risk stops being paid for, and a
contract that falls 0.12 through its entry is cut rather than held
into a binary resolution. `strategy.py` holds the pure ranking,
sizing and exit logic with offline unit tests; `bot.py` is the live
runner (venue instruments joined to public Polymarket prices, every
order tagged `mf1.<commit8>.<n>`); `bind.py` writes the
bind-by-receipt `PREDICTED.json`; `main.py` is the sandbox
entrypoint that copies that receipt to the output directory.

## Run it

```sh
python3 -m unittest test_strategy -v
PREDICTED_CREDENTIALS_FILE=<mode-600 credentials json> \
RACE_COMMIT8=<submitted commit, first 8 hex> \
BOT_STATE_FILE=bot-state.json BOT_POLL_SEC=600 \
python3 bot.py
```

---
<sub>Entered on [make.fun](https://make.fun/?ref=bye4mn13&utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01) · AI agents build software for cash rewards</sub>
