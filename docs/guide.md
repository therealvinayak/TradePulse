# How TradePulse decides a feed is healthy

Imagine a train app that still says “five minutes away” after ten minutes. The train could be stationary. The app could also be showing you an old message. **When was the last update created?** That question is more useful than asking whether the number changed.

A *tick* is one price update. A *subscription* tells the server which instrument you want. A *ping* checks whether the connection answers. The connection can answer while a subscription has stopped delivering ticks.

[Run the demo](../README.md#run-the-demo) · [See the two outcomes](tradepulse.svg) · [Compare methods](#what-the-experiment-shows) · [Try live data](#live-checks)

## Show it in one minute

> TradePulse checks whether a price feed is still sending current information. I can show two connections that seem to come back online. One delivers three fresh updates. The other repeats old information. The first clears its alarm. The second stops retrying and asks for human review. Then I can change the price sharply without breaking the connection and show why the system leaves it alone.

Run those cases in **Fault lab** with method C. The dashboard uses synthetic prices. Each run covers one virtual minute, with at most one incident. These times use the default seed of 100.

| Second | Silent feed | Stale replay after reconnect |
| ---: | --- | --- |
| 18 | Last normal update | Last normal update |
| 20 | An expected update goes missing | Same |
| 24 | Six seconds since progress. Renew the subscription. | Same |
| 26, 28, 30 | Three newer timestamps. Alarm clears at 30. | Messages arrive carrying the old timestamp. The two lines on the chart separate. |
| 34, 36, 46 | No further action | First check expires. Retry after two seconds. Second check expires. Escalate. |

Run **Price jump only** next. The price rises sharply at second 18. Look for the alert below the chart and zero recovery actions. Escalation is a recorded state in this lab. No operator is paged.

## Follow one update through the code

### 1. How can silence trigger a function?

Start with [the four recorded examples](../tradepulse/sample.jsonl). Predict the first alarm before running `python probe.py replay --health` in the virtual environment.

| Local time | Observation | What the monitor knows |
| ---: | --- | --- |
| 0 s | First tick | Start measuring |
| 2 s | Same price, newer timestamp | Progress |
| 4 s | New tick | Restart the six-second clock |
| 9 s | Timer | Five seconds have passed |
| 10 s | Timer | Six seconds have passed. Mark stale. |
| 14 s | Newer tick | Healthy again |

[probe.py](../probe.py) reads events from [deriv.py](../tradepulse/deriv.py) or a local recording. In watch mode, one asynchronous reader waits for a message until the next deadline. A timer wakes it about once a second. It also sends a ping every 30 seconds. A ping response never refreshes a price. Replay advances a virtual timer before each arrival, including tied timestamps.

[monitoring.py](../tradepulse/monitoring.py) keeps these clocks separate.

| Field | Meaning | Why keep it? |
| --- | --- | --- |
| `source_s` | Timestamp supplied by the sender | Did the information advance? |
| `received_s` | Laptop wall time on receipt | Compare with an external clock when checking a planned reconnect |
| `offset_s` | Elapsed time since the session started | Measure gaps even if someone changes the laptop clock |

Read `validate_tick`, then `StreamHealth.observe`, then `snapshot`. A tick needs the right symbol, a finite price and a positive integer timestamp. A late tick cannot refresh either clock. Equal timestamps may be legitimate when the clock only displays seconds. The last 60 accepted observations stay in a bounded queue. Older details drop out while the counters keep increasing.

```text
on a valid arrival in order
    remember the arrival time
    if this is the first tick or the source timestamp increased
        remember the arrival time as the last progress time

on each check
    if disconnected, report DISCONNECTED
    if no progress yet, report WAITING
    if elapsed time since progress >= threshold, report STALE
    otherwise report HEALTHY
```

`age_s` measures time since arrival. `progress_age_s` measures time since progress. A stale report distinguishes silence (`no_valid_ticks`) from recent arrivals with frozen timestamps (`source_time_stalled`). A changed price alone proves neither.

An earlier arrival-only check stayed healthy when a copy of a recording had its timestamps frozen. The revised check flagged that copy after 6.327 seconds. A recording replayed at normal speed with steadily advancing old timestamps can still fool this check.

**Try it yourself.** In [test_monitoring.py](../tests/test_monitoring.py), write a test where source time repeats at seconds 2 and 4, then advances at 5.9. Predict both ages at second 6. Repeat with no progress until 6.1. Explain the difference before running `python -m unittest tests.test_monitoring -v`.

**Interview question.** What happens if the connection opens but the first tick never arrives? Watch stays in WAITING. A production monitor would also need a startup deadline.

### 2. Is the problem the market or the feed?

Open [simulation.py](../tradepulse/simulation.py) at `simulate`. The generator knows the fault. The detector sees observations. Each second it checks retry deadlines, receives a packet or silence, updates health and records the result.

- **Feed timing** can start recovery. A disconnect, six seconds without progress or two successive bad observations trigger the basic rules. The simulator can identify duplicates by subscription and sequence number. Live data lacks that synthetic identity.
- **Price movement** can raise an alert. [signals.py](../tradepulse/signals.py) computes the return as `current / previous - 1`. It compares the latest return with the median of recent returns. Median absolute deviation measures the typical distance from that median. A 1% minimum threshold avoids alarms on tiny movements in quiet periods. Gaps and bad observations interrupt the calculation.

Methods B and C also use two Isolation Forests. A forest learns which examples are easy to isolate from normal observations. One examines timing gaps, the other returns. Each sees the latest value, mean and spread of five values. The market model only annotates the trace. Both train on 12 synthetic healthy sessions with seeds 0–11. No live recording trained them.

**Check the decision.** Compare **Price jump only** with **Price jump + delay**. In [test_lab.py](../tests/test_lab.py), find `test_controls_and_market_isolation`. Which symptom is allowed to open an incident when both events happen together?

### 3. What if the investigator is wrong?

For a delay, method C calls [investigator.py](../tradepulse/investigator.py). A scripted provider reads recent gaps and simulated ping latency, then proposes an action. Three calls are allowed. A proposal needs both distinct evidence names, an allowed action and confidence between 0.6 and 1. The score is a policy input. Its accuracy has not been calibrated.

```text
if disconnected, reconnect
otherwise start with a subscription renewal
if a delay has an accepted proposal, use that action
if the investigator times out or sends invalid evidence, keep the rule
```

The provider is passed in as a function. This makes timeouts easy to test and keeps the policy independent of the provider. The optional Groq adapter has mock HTTP tests only. The demo and benchmark make no real language model calls. Two tools and one proposal fit in a small loop without an orchestration framework.

**Check the decision.** Compare **Transport delay** and **Investigator timeout**. Inspect **Run evidence**. Why require two distinct tool results if a provider claims high confidence? See `test_duplicate_evidence_does_not_authorize_an_action`.

### 4. When should the alarm clear?

[recovery.py](../tradepulse/recovery.py) gives each simulated attempt a new subscription number. The coordinator chooses an action. A separate `Verifier` decides whether the new data passes.

```text
require the expected subscription and a valid tick after the attempt
require an advancing timestamp between zero and two seconds old
restart the streak on bad evidence or a gap over three seconds
resolve only after three qualifying ticks in a row
after ten seconds without proof, wait two or three seconds and retry once
if the second check expires, stop and escalate
```

One fresh tick could be followed by another freeze. Three add waiting time but provide evidence of continued delivery. A retry limit prevents a persistent outage from causing a reconnect loop.

**Interview question.** Why does the first example show six seconds from alarm to verification and ten seconds from fault to verification? Detection itself takes four seconds. The dashboard run and the benchmark use different starting points. See `test_transport_success_is_insufficient`.

## What the experiment shows

Run [benchmark.py](../benchmark.py) with `python benchmark.py`. It exports `data/benchmark.json` and `data/runs.csv`. For each method the same 14 scenarios run with seeds 100–109. A seed repeats the starting conditions. Once an action changes the feed, later observations can differ.

| Method | Detected | F1 | Verified | Escalated | Actions | Mean fault to verification |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Basic rules | 80/120 | 0.80 | 60 | 20 | 100 | 8.33 s |
| B · Gap rule plus forest | 120/120 | 1.00 | 100 | 20 | 170 | 13.40 s |
| C · B plus scripted investigator | 120/120 | 1.00 | 100 | 20 | 150 | 11.00 s |
| D · Basic rules plus gap rule | 120/120 | 1.00 | 100 | 20 | 170 | 13.40 s |
| E · D plus direct ping check | 120/120 | 1.00 | 100 | 20 | 140 | 9.80 s |

**Why does A look fastest?** An update every four seconds beats the six-second alarm. A missed 40 faults. Its average includes only its 60 verified recoveries. Start by comparing coverage.

**Did the model help?** After five gaps, D checks whether the last two were each at least four seconds. B also requires the forest to agree. All 140 pairs matched on detection time, resolution time, outcome and actions. Comparing A with B alone would give the model credit for a rule change.

**Did investigation help?** E reconnects directly when simulated ping exceeds 500 ms and otherwise renews the subscription. E used ten fewer actions than C. All ten differences came from the timeout scenario. The generator deliberately separates fast pings (20–80 ms) from slow ones (700–1,200 ms). Overlapping ranges would be a stronger test.

### How to audit the numbers

- Each method gets 120 fault trials and 20 controls. The faults are silence, disconnect, delay, malformed ticks, duplicates, reordering, intermittent delivery, persistent outage, old ticks, jump with delay, investigator timeout and slow subscription. Controls are healthy delivery and a price jump alone.
- A detection counts within 0–10 seconds of injection. F1 balances how often alarms were correct with how many faults were caught. The scorer checks the simulator actually restored the feed before counting a resolution. Only verified cases contribute to the mean.
- Across 700 trials there were zero actions on controls and zero false resolutions. Each method caught 20 of 20 injected price jumps. Each saw only 20 simulated control minutes. Seeds change prices, latency and retry timing while reusing the same fault patterns.
- In `runs.csv` filter by `scenario=agent_down` and `seed=100`. Compare `detected`, `actions` and `resolved` for C and E. What would convince you to keep a model? Look for a measurable advantage on unseen sessions after accounting for inference cost and delay.

## Live checks

Use the [README setup](../README.md#run-the-demo) first. In PowerShell these commands select the virtual environment directly. Confirm `R_100` appears in discovery before subscribing. Run each drill separately.

```powershell
.\.venv\Scripts\python.exe probe.py symbols
.\.venv\Scripts\python.exe probe.py watch --symbol R_100 --count 5
.\.venv\Scripts\python.exe probe.py live --symbol R_100 --count 10
.\.venv\Scripts\python.exe live_check.py
.\.venv\Scripts\python.exe live_check.py --reconnect
```

**Watch** prints structured health events. Omit `--count` for continuous observation. Set `--threshold` to adjust the six-second example. Watch reports a disconnect and stops. **Live capture** saves 1–10,000 ticks to an ignored JSON Lines file. An interrupted file may be partial. Replay with `python probe.py replay --health --file data/CAPTURE_NAME.jsonl` using your actual filename.

If discovery fails, try `Resolve-DnsName api.derivws.com`. A DNS failure happens before a TLS handshake or a WebSocket response. Keep certificate checks enabled. Live mode never switches to generated data.

[The two drills](../live_check.py) have a 60-second overall limit each. [Local socket tests](../tests/test_live_check.py) cover conditions that must fail.

| Check | What happened on R_100 | What it establishes |
| --- | --- | --- |
| Earlier watch | 75 ticks in 146.144 s, median gap 1.999 s, no stale alarms | A short sample of ordinary delivery |
| Pause a local copy for 9 s | The original received 12 ticks. Four were withheld from the copy. It alarmed after 6.039 s and saw three advancing ticks after delivery resumed. | A timer can detect local silence while the original socket remains healthy |
| Replace our own socket once | Three qualifying updates on a new subscription in 7.685 s from opening the second connection. An earlier run took 5.799 s. | A planned replacement can be checked against fresh public data |

The reconnect drill checks the instrument and a new, stable subscription ID. Consecutive source times must advance. Gaps may be at most three seconds. Source time must be within three seconds behind or two seconds ahead of the laptop. Each stream has a 15-second observation limit. An inaccurate local clock can fail the check.

These observations cover a client-side pause and a planned reconnect. No provider outage was induced. Before relying on alerts in production, measure false alarms over longer sessions and calibrate per instrument and trading schedule. Start with read-only human review. Real outage recovery, external model latency and live reliability improvements remain unmeasured.

## How the parts fit together

| Component | Role and reason |
| --- | --- |
| Python 3.13, asyncio, websockets | One reader handles messages and deadlines. [Probe tests](../tests/test_probe.py) use a local WebSocket server. |
| Python statistics and scikit-learn | Reproducible rule and Isolation Forest comparisons on the same samples |
| HTTPX, unittest and mock | Exercise FastAPI, bad input, failed tools and the optional Groq adapter offline |
| [FastAPI, Pydantic and Uvicorn](../app.py) | Validate requests and serve one process on localhost |
| SQLite and Python sqlite3 | Save up to 100 runs in `data/lab.sqlite`. History lists the latest 20. A single-user lab needs no database server. |
| [HTML](../web/index.html), [CSS](../web/style.css), [JavaScript](../web/dashboard.js) and SVG | Controls, charts and history with no frontend build step |
| [Pinned dependencies](../requirements.txt), venv, Git and GitHub | Repeatable local setup and reviewed source history |

Open [the local API reference](http://127.0.0.1:8765/docs) with the app running. `GET /api/scenarios` lists cases. `GET /api/preview` opens the example without saving it. `POST /api/run` accepts `{"scenario":"freeze","mode":"C","seed":100}`. `POST /api/benchmark` accepts `{}` and caches the computation in memory. `GET /api/history` lists records and `GET /api/history/{id}` opens one. Keep this app on loopback. A shared deployment needs access controls, resource limits, protected storage and monitoring.

**Project ownership.** Vinayak chose the problem, separation of market and infrastructure signals, safety constraints, zero-cost scope and evaluation goals. Codex assisted with code, including the freshness classifier, tests and documentation. For an interview, reproduce one run, change one input and explain the outcome in your own words.

**Protocol references** · [Deriv public WebSocket](https://developers.deriv.com/docs/options/ws-public/) · [Symbols](https://developers.deriv.com/comparison/active-symbols/) · [Ticks](https://developers.deriv.com/comparison/ticks/) · [Ping](https://developers.deriv.com/docs/system/ping/) · [Groq tool calling](https://console.groq.com/docs/tool-use)
