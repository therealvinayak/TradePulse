# TradePulse

**Would you clear an alarm just because the connection came back?**

A price feed can keep sending old messages. TradePulse tracks when updates arrive and whether their timestamps move forward. In the fault lab, a separate verifier waits for three fresh updates before it clears an alarm.

![A silent feed recovers at 30 seconds. A feed replaying old timestamps escalates at 46 seconds.](docs/tradepulse.svg)

## Run the demo

From the project folder in Windows PowerShell, using Python 3.13 as tested, run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

On macOS or Linux use `python3 -m venv .venv` and replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`. Open [the local dashboard](http://127.0.0.1:8765). Stop it with Ctrl+C. The lab works offline after installation.

Keep method C selected. The dashboard opens on **Silent feed**. Look for the alarm at 24 seconds and confirmation at 30. Then run **Stale replay after reconnect**. Messages arrive again, but the source clock stays frozen. Finally run **Price jump only** and check that recovery actions stay at zero.

## What the comparison found

Across **700 simulated trials**, a two-gap rule matched the detector that also used machine learning. Adding a direct ping check verified 100 recoveries using 140 actions. The scripted investigator verified 100 using 150. The simulated network made the two causes of delay easy to tell apart.

Open **Evaluation** for all five methods. The [study guide](docs/guide.md) walks through the code, evidence, trade-offs and live checks.

## Reproduce the results

```powershell
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe probe.py replay --health
.\.venv\Scripts\python.exe benchmark.py
```

**REPLAY** uses a recording or the included synthetic example. **SIMULATION** runs the experiments and all automatic recovery. **LIVE** uses Deriv’s public read-only feed from the [command line](docs/guide.md#live-checks). No account, paid service or trading access is needed.

Vinayak selected the problem, safety limits and evaluation goals. Codex assisted with the implementation, tests and documentation. This independent local prototype has no access to Deriv’s internal systems.
