"""Classify elapsed receipt time, independent of price and exchange clocks."""


def classify(now_s: float, last_valid_s: float | None, threshold_s: float) -> str:
    if last_valid_s is None:
        return "WAITING"
    return "STALE" if now_s - last_valid_s >= threshold_s else "HEALTHY"
