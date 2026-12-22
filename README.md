# TradePulse

**Can a market data client tell whether a reconnect actually fixed a silent feed?**

TradePulse monitors a public WebSocket feed and tests recovery decisions in an isolated fault lab. An independent verifier waits for three fresh, advancing ticks on the replacement subscription. A price jump alone never triggers recovery.

[Reviewer guide](REVIEW.md) · [Run the demo](#run-the-demo) · [Reproduce the evaluation](#reproduce-the-evaluation)

| Mode | Source | Behaviour |
| --- | --- | --- |
| **LIVE** | Deriv public market data | Read-only discovery, monitoring and bounded capture |
| **REPLAY** | A local JSONL file | Original arrival gaps on a virtual clock |
| **SIMULATION** | Seeded synthetic feed | Local fault injection, recovery, verification and benchmarking |

No account access, orders, paid services or credentials are needed. Live monitoring reports disconnects and stops. All recovery actions are confined to the simulator.

## Run the demo

Use Python 3.13 as tested. From a fresh checkout on Windows PowerShell, run these commands.

```powershell
git clone https://github.com/therealvinayak/TradePulse.git
cd TradePulse
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

On macOS or Linux use `python3 -m venv .venv`, then `.venv/bin/python -m pip install -r requirements.txt` and `.venv/bin/python app.py`.

Open **[http://127.0.0.1:8765](http://127.0.0.1:8765)**. The dashboard runs on your machine. After installation, the lab works offline. Stop it with Ctrl+C.

1. **Silent feed** opens automatically. Watch tick age reach six seconds and inspect the gap between detection and resolution.
2. Choose **Stale replay after reconnect** and press **Run scenario**. The feed is sending messages again, but verification fails twice and escalates.
3. Choose **Price jump only**. The market alert should appear with zero recovery actions.
4. Open **Evaluation** for a matched comparison, then **History** to inspect a previous result.

## Reproduce the evaluation

In another terminal, use the same virtual environment. The following examples use its Python interpreter.

```powershell
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe benchmark.py
.\.venv\Scripts\python.exe probe.py replay --health
```

The benchmark writes `data/benchmark.json` and `data/runs.csv`. The included synthetic replay has ticks at 0, 2, 4 and 14 seconds. The timer reports STALE at 10 seconds without waiting for the fourth tick.

## Optional live check

Use the virtual environment's Python for these commands. Check that the instrument appears in discovery before subscribing.

```powershell
.\.venv\Scripts\python.exe probe.py symbols
.\.venv\Scripts\python.exe probe.py watch --symbol R_100 --count 5
.\.venv\Scripts\python.exe probe.py live --symbol R_100 --count 10
```

Omit `--count` from `watch` for continuous output. Change `--threshold 6` to adjust the illustrative inactivity limit. `live` saves 1–10,000 ticks in an ignored file under `data/`. Replay it with `python probe.py replay --health --file data/CAPTURE_NAME.jsonl` from an activated environment. An interrupted capture can leave a partial file.

If connection fails, check `Resolve-DnsName api.derivws.com` separately from TLS and WebSocket errors. Never disable certificate checks. No automatic switch to replay occurs.

## Scope

This is a local engineering demonstration. The dashboard uses FastAPI, SQLite and a single HTML page with native SVG. The default investigator is a deterministic tool-calling test double. The optional Groq adapter has mock-transport tests only. Models use synthetic training sessions. See [method, measured results and limits](REVIEW.md) before drawing conclusions about live operation.
