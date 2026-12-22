# TradePulse | Reviewer guide

**Question** — When does a market data client have enough evidence to declare recovery?

A WebSocket can answer pings while a subscription is frozen. After reconnecting, a client might receive buffered prices from before the outage. TradePulse separates connection state, feed freshness and market movement, and exercises a recovery policy against these cases.

## Three-minute walkthrough

Follow the [setup](README.md#run-the-demo). The dashboard shows completed 60-second simulations on a virtual clock.

| Case | What to inspect | Expected evidence with configuration C |
| --- | --- | --- |
| Silent feed | Age chart and incident timeline | Last tick at 18s, fault at 20s, detection at 24s, verification at 30s |
| Stale replay after reconnect | Timeline and final outcome | Repeated old source times fail verification. Two attempts lead to escalation |
| Price jump only | Alert below the chart | Price moves at 18s. No reconnect or resubscribe |
| Transport delay | Run evidence | Timing and transport tool reads, then a proposed reconnect |
| Investigator timeout | Fallback and retry | Rules continue when the investigator is unavailable |

The **Evaluation** tab reruns the comparison on its first request and caches the summary in memory. **History** reopens saved results from SQLite. The CLI produces complete per-run exports.

## How it works

```mermaid
flowchart LR
  A[Public socket or replay] --> B[Validation and arrival window]
  S[Local simulator] --> B
  B --> C[Freshness timer]
  B --> M[Market signals in lab]
  M --> N[Alert only]
  C --> O[Read-only observations]
  C --> D[Lab incident coordinator]
  D --> E[Optional investigation]
  D --> P[Action policy]
  E --> P
  P --> F[Simulated subscription or reconnect]
  F --> G[Independent verification]
  G --> H[Resolve, retry or escalate]
```

- **Arrival time.** A timer runs during silence. The live client keeps the source epoch, local wall time and elapsed monotonic receipt time separate. The last 60 accepted observations bound the rolling window. Live and replay reject older source epochs. Equal prices and timestamps are insufficient proof of duplication. The lab can confirm duplicates using its own subscription and sequence pair.
- **Detection.** A uses disconnects, six seconds of silence or two successive bad observations. B adds a feed Isolation Forest and requires two consecutive gaps of at least four seconds for the delay path. A separate robust return detector uses median absolute deviation with a 1% floor. Another forest flags unusual return windows. Suspect observations interrupt return calculations. Market flags cannot invoke recovery.
- **Investigation.** C adds bounded tool calls on delayed streams. A local test double inspects gaps and synthetic ping latency. It can propose a reconnect or resubscribe. Unknown tools, invalid proposals, low confidence or timeout fall back to rules. The Groq adapter requires explicit injection and is never called by the demo.
- **Verification.** The simulator assigns a new subscription generation on each attempt. Only three consecutive valid ticks from the expected generation with advancing source times and acceptable age can resolve the incident. Ten seconds without verification triggers a bounded cooldown and one retry. A second failure opens the circuit. One incident is modelled per trial.

## Measured evaluation

Run `python benchmark.py` inside the virtual environment. The measured run used **14 scenarios × 10 seeds × 3 configurations = 420 synthetic trials**. Each group had 120 infrastructure faults and 20 controls. The same scenario and seed define the initial traffic and fault schedule. Recovery actions can change subsequent observations.

| Configuration | Detected | F1 | Verified | Escalated | Mean time to verify from fault | Actions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Rules | 80/120 | 0.80 | 60 | 20 | 8.33 s | 100 |
| B · Rules + ML | 120/120 | 1.00 | 100 | 20 | 13.40 s | 170 |
| C · B + local investigator | 120/120 | 1.00 | 100 | 20 | 11.00 s | 150 |

**Interpretation.** A missed the slower streams, so its lower average covers an easier subset. C verified the same number as B with 20 fewer simulated actions. The local investigator uses scripted evidence. These results do not establish a benefit from an LLM or an advantage over a tuned gap rule. An ablation with the same two-gap rule and no forest would help isolate the model's contribution.

- A detection matches within 0–10 seconds after injection. Recovery time includes only correctly verified recoveries. Each run has at most one incident. All configurations had zero control actions and zero false resolutions in this suite.
- The price-jump and combined fixtures yielded 20 of 20 robust price alerts per configuration. Controls cover just 20 simulated minutes per group. The 10 seeds vary prices, ping latency and cooldown, with repeated fault patterns.
- Forests fit five-observation features from 12 separate synthetic healthy sessions, seeds 0–11. Evaluation uses seeds 100–109. No real captures were used for training. Model and network latency, token use, real-world false alarm rates and live recovery performance remain unmeasured.

## Where to look

| Files | Responsibility |
| --- | --- |
| [probe.py](probe.py), [deriv.py](deriv.py) | Public client, recording and replay |
| [monitoring.py](monitoring.py), [freshness.py](freshness.py) | Validation, bounded metrics and elapsed-time classification |
| [signals.py](signals.py), [simulation.py](simulation.py) | Separate detection signals and seeded faults |
| [investigator.py](investigator.py), [recovery.py](recovery.py) | Tool boundary, recovery policy and verifier |
| [benchmark.py](benchmark.py), [test_lab.py](test_lab.py) | Scoring, exports, adversarial cases and API tests |
| [app.py](app.py), [index.html](index.html) | Local API, SQLite journal and dependency-free frontend |

The API accepts `POST /api/run` with `{"scenario":"freeze","mode":"C","seed":100}` and `POST /api/benchmark` with `{}`. Use `GET /api/scenarios`, `GET /api/history` and `GET /api/history/{id}` to inspect results. The journal retains 100 runs and lists the latest 20. It stores simulation traces and benchmark summaries locally.

## Boundaries and attribution

The app binds to loopback. Keep it local. A shared deployment would need authentication, resource limits, protected storage and operational monitoring. Live thresholds require instrument and trading-session calibration. The simulator has privileged fault labels for scoring. The investigator receives observations only.

Vinayak selected the project direction, safety constraints and evaluation goals. Implementation, tests and documentation were developed with Codex assistance, including the freshness classifier. This independent project has no access to Deriv internal systems.

External contracts — [Deriv public socket](https://developers.deriv.com/docs/options/ws-public/), [symbol discovery](https://developers.deriv.com/comparison/active-symbols/), [ticks](https://developers.deriv.com/comparison/ticks/), [ping](https://developers.deriv.com/docs/system/ping/), [Groq tool calling](https://console.groq.com/docs/tool-use).
