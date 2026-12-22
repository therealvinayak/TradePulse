import json
import unittest

from tradepulse.monitoring import SAMPLE, StreamHealth, classify, replay_health


def row(offset, source=100, price=42):
    return dict(symbol="TEST", source_s=source, offset_s=offset, price=price)


class MonitoringTests(unittest.TestCase):
    def test_frozen_source_clock_does_not_look_healthy(self):
        health = StreamHealth("TEST", 6, capacity=2)
        for t in (0, 2, 4, 6):
            self.assertEqual(health.observe(row(t), t), "tick")
            snapshot = health.snapshot(t, "tick")
            if t < 6:
                self.assertEqual(snapshot["state"], "HEALTHY")
        self.assertEqual(snapshot["state"], "STALE")
        self.assertEqual(snapshot["stale_reason"], "source_time_stalled")
        self.assertEqual((snapshot["age_s"], snapshot["progress_age_s"]), (0, 6))
        health.observe(row(8, source=101), 8)
        self.assertEqual(health.snapshot(8, "tick")["state"], "HEALTHY")
        self.assertEqual(health.snapshot(14, "timer")["stale_reason"], "no_valid_ticks")
        self.assertEqual(health.snapshot(15, "disconnect")["state"], "DISCONNECTED")

    def test_timer_observes_silence_before_next_tick(self):
        with SAMPLE.open() as source:
            events = list(replay_health(map(json.loads, source), 6))
        timers = [e for e in events if e["event"] == "timer"]
        self.assertEqual([e["offset_s"] for e in timers], list(range(15)))
        self.assertIsNone(timers[0]["age_s"])
        self.assertEqual(timers[10]["age_s"], 6)
        self.assertEqual(timers[10]["accepted"], 3)
        self.assertEqual(timers[10]["state"], "STALE")
        self.assertEqual(timers[9]["state"], "HEALTHY")
        self.assertEqual(timers[14]["age_s"], 10)
        self.assertEqual(events[-1]["age_s"], 0)

    def test_invalid_and_late_do_not_refresh(self):
        trace = [
            row(0),
            row(1, price=True),
            row(2, source=99),
            dict(row(3), symbol="OTHER"),
            row(4, price=900),
        ]
        events = list(replay_health(trace, 6))
        before, after = events[-2:]
        self.assertEqual((before["age_s"], before["invalid"], before["late"]), (4, 2, 1))
        self.assertEqual(after["accepted"], 2)
        self.assertEqual(after["state"], "HEALTHY")

    def test_bounded_window_and_equal_source_times(self):
        health = StreamHealth("TEST", 6, capacity=2)
        for now in (0, 1, 5):
            health.observe(row(now), now)
        self.assertEqual(len(health.recent), 2)
        self.assertEqual(health.accepted, 3)
        self.assertEqual(health.snapshot(6, "timer")["mean_gap_s"], 4)

    def test_reject_unusable_timelines(self):
        for rows in [
            [],
            [None],
            [{}],
            [row(-1)],
            [row(1), row(0)],
            [row(float("nan"))],
            [row(1000000000)],
            [row(True)],
        ]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                list(replay_health(rows, 6))


class FreshnessTests(unittest.TestCase):
    def test_classify(self):
        for now, last, threshold, expected in [
            (20, None, 6, "WAITING"),
            (1, 0, 6, "HEALTHY"),
            (6, 0, 6, "STALE"),
            (9.9, 4, 6, "HEALTHY"),
            (10, 4, 6, "STALE"),
            (13, 4, 6, "STALE"),
            (14, 14, 6, "HEALTHY"),
            (5.5, 4, 1.5, "STALE"),
        ]:
            with self.subTest(now=now, last=last, threshold=threshold):
                self.assertEqual(classify(now, last, threshold), expected)
