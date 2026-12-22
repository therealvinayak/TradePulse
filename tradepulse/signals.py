"""Small reproducible synthetic baselines. No live calibration is implied."""

from functools import lru_cache
from random import Random
from statistics import median, pstdev

from sklearn.ensemble import IsolationForest


def training_sessions():
    for seed in range(12):
        rng = Random(seed)
        yield [rng.gauss(2, 0.18) for _ in range(64)], [rng.gauss(0, 0.001) for _ in range(64)]


def features(window):
    return [window[-1], sum(window) / len(window), pstdev(window)]


@lru_cache(maxsize=1)
def models():
    feeds, markets = [], []
    for gaps, returns in training_sessions():
        for end in range(5, len(gaps) + 1):
            feeds.append(features(gaps[end - 5 : end]))
            markets.append(features(returns[end - 5 : end]))
    return tuple(
        IsolationForest(n_estimators=32, contamination=0.015, random_state=17, n_jobs=1).fit(
            samples
        )
        for samples in (feeds, markets)
    )


@lru_cache(maxsize=512)
def abnormal_gap(gaps):
    return bool(models()[0].predict([features(gaps)])[0] == -1)


def market_signal(returns):
    if len(returns) < 6:
        return "WARMUP"
    history = returns[:-1]
    middle = median(history)
    mad = median(abs(x - middle) for x in history)
    if abs(returns[-1] - middle) > max(0.01, 6 * 1.4826 * mad):
        return "PRICE JUMP"
    return "NORMAL"


def score_market(windows):
    if not windows:
        return []
    return [bool(x == -1) for x in models()[1].predict([features(w) for w in windows])]
