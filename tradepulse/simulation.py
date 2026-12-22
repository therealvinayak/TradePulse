"""Seeded local fault lab. Only the simulator and evaluator see scenario labels."""

from random import Random
from statistics import pstdev

from tradepulse.investigator import investigate, local_provider
from tradepulse.monitoring import StreamHealth, validate_tick
from tradepulse.recovery import Coordinator
from tradepulse.signals import abnormal_gap, market_signal, score_market

SCENARIOS = (
    "freeze",
    "disconnect",
    "delay",
    "malformed",
    "duplicate",
    "reorder",
    "intermittent",
    "failed",
    "old_ticks",
    "combined",
    "agent_down",
    "healthy",
    "price_jump",
    "slow_feed",
)
START, END = 20, 60
CONTROLS = {"healthy", "price_jump"}
MODES = ("A", "B", "C", "D", "E")


# Keep simulator truth on the generator side of the detector.
SLOW_LINK = {"delay", "agent_down", "combined"}
EPOCH = 1000  # Mock source clock. Virtual arrival time starts at zero.


def packet(scenario, now, price, session, fixed):
    """Return an observation from the local transport, never a truth label."""
    if now % 2:
        return None
    fault = scenario if now >= START and not fixed else ""
    if fault in {"freeze", "failed"} or (fault == "old_ticks" and not session):
        return None
    if fault == "disconnect":
        return {"closed": True}
    if fault in SLOW_LINK | {"slow_feed"} and now % 4 == 0:
        return None
    if fault == "intermittent" and (now - START) % 12 < 8:
        return None
    source = 18 if fault == "old_ticks" else now
    if fault == "reorder":
        source = now - 10
    return dict(
        symbol="DEMO",
        price=None if fault == "malformed" else price,
        source_s=EPOCH + source,
        subscription=session,
        sequence=18 if fault == "duplicate" else now,
    )


def observe(row, now, health, seen):
    """Sequence numbers identify duplicates only in our synthetic transport."""
    if row is None:
        return "timer"
    if row.get("closed"):
        return "disconnect"
    key = (row["subscription"], row["sequence"])
    if key in seen:
        return "duplicate"
    seen.add(key)
    try:
        tick = validate_tick(row["symbol"], row["price"], row["source_s"], health.symbol)
    except ValueError:
        health.invalid += 1
        return "invalid"
    return health.observe(tick, now)


def delay_signal(gaps, mode):
    """B and D differ only in whether the forest must agree with the gap rule."""
    if mode == "A" or len(gaps) < 5:
        return False, False
    use_forest = mode in ("B", "C")
    flagged = use_forest and abnormal_gap(tuple(gaps[-5:]))
    slow = min(gaps[-2:]) >= 4
    return slow and (flagged or not use_forest), flagged


def unavailable(_):
    raise TimeoutError


def simulate(scenario="freeze", mode="C", seed=100, provider=local_provider):
    """Run one virtual minute. At most one incident can open in this trial."""
    if scenario not in SCENARIOS or mode not in MODES:
        raise ValueError("Unknown experiment")
    if scenario == "agent_down":
        provider = unavailable

    rng = Random(seed)
    health = StreamHealth("DEMO", 6)
    controller = Coordinator(seed)
    gaps, returns = [], []
    trace, audit, windows = [], [], {}
    seen = set()
    bad = duplicates = 0
    jump_at = first_fixed = None
    price = 100.0

    for now in range(END + 1):
        previous = health.recent[-1] if health.recent else None
        floor = previous["source_s"] - EPOCH if previous else -1
        controller.timer(now, floor)

        # Generate the next observation. The same seed drives each method.
        session = controller.subscription
        restored = (
            session > 0
            and scenario not in {"failed", "old_ticks"}
            and (scenario not in SLOW_LINK or controller.action == "reconnect")
        )
        if restored and first_fixed is None:
            first_fixed = now
        if now % 2 == 0:
            price *= 1 + rng.gauss(0, 0.0009)
            if now == START - 2 and scenario in {"price_jump", "combined"}:
                price *= 1.09
        row = packet(scenario, now, price, session, restored)
        slow_link = scenario in SLOW_LINK and now >= START and not restored
        ping_ms = rng.randint(700, 1200) if slow_link else rng.randint(20, 80)

        event = observe(row, now, health, seen)
        symptom = market = None
        ml = False
        if event == "disconnect":
            symptom = "disconnect"
        elif event == "tick":
            floor = row["source_s"] - EPOCH
            if previous:
                gap = now - previous["offset_s"]
                gaps.append(gap)
                delayed, ml = delay_signal(gaps, mode)
                if delayed:
                    symptom = "delay"

                # Never compute returns across suspect observations or a repair.
                if gap <= 3 and not bad and controller.state in {"MONITORING", "RESOLVED"}:
                    returns.append(row["price"] / previous["price"] - 1)
                    market = market_signal(returns[-12:])
                    if market == "PRICE JUMP" and jump_at is None:
                        jump_at = now
                    if mode in ("B", "C") and len(returns) >= 6:
                        windows[now] = returns[-5:]
                else:
                    returns.clear()
            bad = 0
            controller.observe(now, session, floor, True)
        elif event != "timer":
            bad += 1
            duplicates += int(event == "duplicate")
            returns.clear()
            controller.observe(now, session, floor, False)
            if bad >= 2:
                symptom = "quality"

        snap = health.snapshot(now, event)
        if snap["state"] == "STALE" and not symptom:
            symptom = "stale"
        if symptom and controller.state == "MONITORING":
            proposal = None
            if symptom == "delay" and mode == "C":
                tools = {
                    "timing": lambda: {"gaps_s": gaps[-5:]},
                    "transport": lambda latency=ping_ms: {"ping_ms": latency},
                }
                proposal = investigate(provider, tools, audit)
            elif symptom == "delay" and mode == "E":
                proposal = "reconnect" if ping_ms > 500 else "resubscribe"
            controller.detect(now, symptom, floor, proposal=proposal, investigated=mode == "C")

        trace.append(
            dict(
                t=now,
                event=event,
                state=snap["state"],
                age=snap["age_s"],
                progress_age=snap["progress_age_s"],
                stale_reason=snap["stale_reason"],
                price=round(row["price"], 4) if event == "tick" else None,
                market=market,
                ml=ml,
                incident=controller.state,
                jitter=round(pstdev(gaps[-10:]), 3) if len(gaps) > 1 else None,
            )
        )

    # Market scores annotate the chart only. They have no path to the executor.
    for index, flag in zip(windows, score_market(list(windows.values())), strict=True):
        trace[index]["market_ml"] = flag
    events = controller.events
    detected = events[0]["at"] if events else None
    resolved = events[-1]["at"] if controller.state == "RESOLVED" else None
    summary = dict(
        scenario=scenario,
        mode=mode,
        seed=seed,
        status=controller.state,
        detected=detected,
        resolved=resolved,
        symptom=controller.symptom,
        actions=controller.attempts,
        rejected=controller.rejected,
        invalid=health.invalid,
        late=health.late,
        duplicates=duplicates,
        market_alert=jump_at,
        calls=len(audit),
        restored=first_fixed,
    )
    return dict(source="SIMULATION", summary=summary, trace=trace, events=events, audit=audit)
