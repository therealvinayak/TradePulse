"""Matched, deterministic synthetic evaluation. Run with python benchmark.py."""

import csv
import json
from pathlib import Path

from tradepulse.simulation import CONTROLS, END, MODES, SCENARIOS, START, simulate


def ratio(a, b):
    return round(a / b, 4) if b else None


def summarize(rows):
    faults = [r for r in rows if r["scenario"] not in CONTROLS]
    controls = [r for r in rows if r["scenario"] in CONTROLS]
    matches = [
        r for r in faults if r["detected"] is not None and START <= r["detected"] <= START + 10
    ]
    tp = len(matches)
    fp = sum(r["detected"] is not None for r in rows) - tp
    fn = len(faults) - tp
    verified = [
        r
        for r in matches
        if r["resolved"] is not None
        and r["restored"] is not None
        and r["restored"] <= r["resolved"]
    ]
    jump_cases = {"price_jump", "combined"}
    market = [r for r in rows if r["scenario"] in jump_cases]
    return dict(
        mode=rows[0]["mode"],
        runs=len(rows),
        detected=tp,
        faults=len(faults),
        precision=ratio(tp, tp + fp),
        recall=ratio(tp, tp + fn),
        f1=ratio(2 * tp, 2 * tp + fp + fn),
        false_alarms_per_control_hour=ratio(
            sum(r["detected"] is not None for r in controls) * 3600, len(controls) * END
        ),
        mean_detection_s=ratio(sum(r["detected"] - START for r in matches), tp),
        verified=len(verified),
        unresolved=len(faults) - len(verified),
        mean_recovery_s=ratio(sum(r["resolved"] - START for r in verified), len(verified)),
        escalations=sum(r["status"] == "ESCALATED" for r in rows),
        false_resolutions=sum(r["resolved"] is not None for r in rows) - len(verified),
        control_actions=sum(r["actions"] for r in controls),
        actions=sum(r["actions"] for r in rows),
        rejected=sum(r["rejected"] for r in rows),
        tool_calls=sum(r["calls"] for r in rows),
        market_hits=sum(r["market_alert"] == START - 2 for r in market),
        market_cases=len(market),
        market_false_alerts=sum(
            r["market_alert"] is not None for r in rows if r["scenario"] not in jump_cases
        ),
    )


def evaluate(repeats=10):
    results, report = [], []
    for mode in MODES:
        group = [
            simulate(scenario, mode, seed)["summary"]
            for seed in range(100, 100 + repeats)
            for scenario in SCENARIOS
        ]
        results.extend(group)
        report.append(summarize(group))
    return dict(
        source="SIMULATION",
        provider="offline test double",
        repeats=repeats,
        metrics=report,
        runs=results,
    )


def export(result, directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "benchmark.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (directory / "runs.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=result["runs"][0])
        writer.writeheader()
        writer.writerows(result["runs"])


if __name__ == "__main__":
    result = evaluate()
    export(result, Path("data"))
    print(json.dumps(result["metrics"], indent=2))
