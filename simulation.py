"""Seeded local fault lab. Only the simulator and evaluator see scenario labels."""
from random import Random
from statistics import pstdev

from freshness import classify
from investigator import investigate, local_provider
from monitoring import StreamHealth, validate_tick
from recovery import Coordinator
from signals import abnormal_gap, market_signal, score_market

SCENARIOS = ("freeze", "disconnect", "delay", "malformed", "duplicate", "reorder",
             "intermittent", "failed", "old_ticks", "combined", "agent_down",
             "healthy", "price_jump", "slow_feed")
START, END = 20, 60
CONTROLS = {"healthy", "price_jump"}


def packet(scenario, now, price, session, fixed):
    """Return an observation from the local transport, never a truth label."""
    if now % 2:
        return None
    fault = scenario if now >= START and not fixed else ""
    if fault in {"freeze", "failed"} or (fault == "old_ticks" and not session):
        return None
    if fault == "disconnect":
        return {"closed": True}
    if fault in {"delay", "agent_down", "combined", "slow_feed"} and now % 4 == 0:
        return None
    if fault == "intermittent" and (now - START) % 12 < 8:
        return None
    source = 18 if fault == "old_ticks" else now
    if fault == "reorder":
        source = now - 10
    return dict(symbol="DEMO", price=None if fault == "malformed" else price,
                source_s=1000 + source, subscription=session,
                sequence=18 if fault == "duplicate" else now)


def simulate(scenario="freeze", mode="C", seed=100, provider=local_provider):
    if scenario not in SCENARIOS or mode not in ("A", "B", "C"):
        raise ValueError("Unknown experiment")
    rng = Random(seed)
    health = StreamHealth("DEMO", 6, classify)
    controller = Coordinator(seed)
    price = 100.
    gaps, returns, audit, trace, windows, market_rows = [], [], [], [], [], []
    seen = set()
    bad = duplicates = 0
    jump_at = None
    first_fixed = None
    for now in range(END + 1):
        previous = health.recent[-1] if health.recent else None
        floor = previous["source_s"] - 1000 if previous else -1
        controller.timer(now, floor)
        session = controller.subscription
        restored = (session > 0 and scenario not in {"failed", "old_ticks"}
                    and (scenario not in {"delay", "combined", "agent_down"}
                         or controller.action == "reconnect"))
        if restored and first_fixed is None:
            first_fixed = now
        if now % 2 == 0:
            price *= 1 + rng.gauss(0, .0009)
            if now == START - 2 and scenario in {"price_jump", "combined"}:
                price *= 1.09
        row = packet(scenario, now, price, session, restored)
        slow_link = scenario in {"delay", "agent_down", "combined"} and now >= START and not restored
        ping_ms = rng.randint(700, 1200) if slow_link else rng.randint(20, 80)
        event, symptom, market, ml = "timer", None, None, False
        if row and row.get("closed"):
            event, symptom = "disconnect", "disconnect"
        elif row:
            key = (row["subscription"], row["sequence"])
            if key in seen:
                event = "duplicate"
                duplicates += 1
            else:
                seen.add(key)
                try:
                    tick = validate_tick(row["symbol"], row["price"], row["source_s"], health.symbol)
                except ValueError:
                    health.invalid += 1
                    event = "invalid"
                else:
                    event = health.observe(tick, now)
            valid = event == "tick"
            if not valid:
                bad += 1
                returns.clear()
                if bad >= 2:
                    symptom = "quality"
            else:
                if previous:
                    gap = now - previous["offset_s"]
                    gaps.append(gap)
                    if gap <= 3 and not bad and controller.state in {"MONITORING", "RESOLVED"}:
                        returns.append(row["price"] / previous["price"] - 1)
                        market = market_signal(returns[-12:])
                        if market == "PRICE JUMP" and jump_at is None:
                            jump_at = now
                        if mode != "A" and len(returns) >= 6:
                            windows.append(returns[-5:])
                            market_rows.append(now)
                    else:
                        returns.clear()
                    if mode != "A" and len(gaps) >= 5:
                        ml = abnormal_gap(tuple(gaps[-5:]))
                        if ml and min(gaps[-2:]) >= 4:
                            symptom = "delay"
                bad = 0
            controller.observe(now, row["subscription"], row["source_s"] - 1000, valid)

        snap = health.snapshot(now, event)
        if snap["state"] == "STALE":
            symptom = symptom or "stale"
        if symptom:
            def diagnose():
                def unavailable(_):
                    raise TimeoutError
                tools = {"timing": lambda: {"gaps_s": gaps[-5:]},
                         "transport": lambda: {"ping_ms": ping_ms}}
                return investigate(unavailable if scenario == "agent_down" else provider, tools, audit)

            controller.detect(now, symptom, row["source_s"] - 1000 if event == "tick" else floor,
                              diagnose if mode == "C" else None)
        trace.append(dict(t=now, event=event, state=snap["state"], age=snap["age_s"],
                          price=round(row["price"], 4) if event == "tick" else None,
                          market=market, ml=ml, incident=controller.state,
                          jitter=round(pstdev(gaps[-10:]), 3) if len(gaps) > 1 else None))
    for index, flag in zip(market_rows, score_market(windows)):
        trace[index]["market_ml"] = flag
    events = controller.events
    detected = events[0]["at"] if events else None
    resolved = events[-1]["at"] if controller.state == "RESOLVED" else None
    summary = dict(scenario=scenario, mode=mode, seed=seed, status=controller.state,
                   detected=detected, resolved=resolved, symptom=controller.symptom,
                   actions=controller.attempts, rejected=controller.rejected,
                   invalid=health.invalid, late=health.late, duplicates=duplicates,
                   market_alert=jump_at, calls=len(audit), restored=first_fixed)
    return dict(source="SIMULATION", summary=summary, trace=trace, events=events, audit=audit)
