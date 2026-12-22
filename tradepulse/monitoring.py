"""Single-stream observations. All elapsed times are seconds from session start."""

import math
from collections import deque
from collections.abc import Iterable, Iterator
from pathlib import Path

SAMPLE = Path(__file__).with_name("sample.jsonl")


def classify(now_s: float, last_valid_s: float | None, threshold_s: float) -> str:
    if last_valid_s is None:
        return "WAITING"
    return "STALE" if now_s - last_valid_s >= threshold_s else "HEALTHY"


def finite(value) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def validate_tick(symbol, price, source_s, expected: str) -> dict:
    if not isinstance(symbol, str) or not symbol or symbol != expected:
        raise ValueError("Missing or unexpected instrument")
    if not finite(price):
        raise ValueError("Invalid price")
    if type(source_s) is not int or source_s <= 0:
        raise ValueError("Invalid source timestamp")
    return {"symbol": symbol, "price": price, "source_s": source_s}


class StreamHealth:
    def __init__(self, symbol: str, threshold_s: float, capacity: int = 60):
        if not finite(threshold_s) or threshold_s <= 0 or capacity < 2:
            raise ValueError("Expected a positive threshold and at least two slots")
        self.symbol = symbol
        self.threshold_s = threshold_s
        self.recent = deque(maxlen=capacity)
        self.last_progress_s = None
        self.accepted = self.invalid = self.late = 0

    def observe(self, tick: dict, now_s: float) -> str:
        """Only pass validated ticks. Older source times cannot refresh the stream."""
        if self.recent and tick["source_s"] < self.recent[-1]["source_s"]:
            self.late += 1
            return "late"
        # Use receipt time for both clocks. Exchange and local epochs can disagree.
        if not self.recent or tick["source_s"] > self.recent[-1]["source_s"]:
            self.last_progress_s = now_s
        self.recent.append(dict(tick, offset_s=now_s))
        self.accepted += 1
        return "tick"

    def snapshot(self, now_s: float, event: str) -> dict:
        last = self.recent[-1]["offset_s"] if self.recent else None
        age = None if last is None else now_s - last
        progress_age = None if self.last_progress_s is None else now_s - self.last_progress_s
        reason = None
        if event == "disconnect":
            state = "DISCONNECTED"
        else:
            state = classify(now_s, self.last_progress_s, self.threshold_s)
            if state == "STALE":
                reason = "no_valid_ticks" if age >= self.threshold_s else "source_time_stalled"
        mean_gap = None
        if len(self.recent) > 1:
            mean_gap = (last - self.recent[0]["offset_s"]) / (len(self.recent) - 1)
        return dict(
            symbol=self.symbol,
            event=event,
            offset_s=now_s,
            state=state,
            age_s=age,
            progress_age_s=progress_age,
            stale_reason=reason,
            mean_gap_s=mean_gap,
            accepted=self.accepted,
            invalid=self.invalid,
            late=self.late,
        )


def replay_health(rows: Iterable[dict], threshold_s: float) -> Iterator[dict]:
    """Advance a virtual one-second timer before each arrival, including ties."""
    health = None
    previous = timer = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected a replay object")
        now = row.get("offset_s")
        if not finite(now) or now < previous or now - previous > 86400:
            raise ValueError("Expected ordered offsets with gaps of at most one day")
        previous = now
        if health is None:
            symbol = row.get("symbol")
            if not isinstance(symbol, str) or not symbol:
                raise ValueError("First row must identify the replay instrument")
            health = StreamHealth(symbol, threshold_s)
        while timer <= now:
            yield health.snapshot(timer, "timer")
            timer += 1
        try:
            tick = validate_tick(
                row.get("symbol"), row.get("price"), row.get("source_s"), health.symbol
            )
        except ValueError:
            health.invalid += 1
            event = "invalid"
        else:
            event = health.observe(tick, now)
        yield health.snapshot(now, event)
    if health is None:
        raise ValueError("Empty replay")
