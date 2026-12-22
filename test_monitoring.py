import json
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from monitoring import StreamHealth, replay_health


def row(offset, source=100, price=42):
    return dict(symbol="TEST", source_s=source, offset_s=offset, price=price)


class MonitoringTests(unittest.TestCase):
    def test_timer_observes_silence_before_next_tick(self):
        classify = Mock(return_value="TEST_STATE")
        with Path(__file__).with_name("sample.jsonl").open() as source:
            events = list(replay_health(map(json.loads, source), 6, classify))
        timers = [e for e in events if e["event"] == "timer"]
        self.assertEqual([e["offset_s"] for e in timers], list(range(15)))
        self.assertIsNone(timers[0]["age_s"])
        self.assertEqual(timers[10]["age_s"], 6)
        self.assertEqual(timers[10]["accepted"], 3)
        self.assertEqual(timers[10]["state"], "TEST_STATE")
        classify.assert_has_calls([call(10, 4, 6), call(11, 4, 6)])
        self.assertEqual(timers[14]["age_s"], 10)
        self.assertEqual(events[-1]["age_s"], 0)

    def test_invalid_and_late_do_not_refresh(self):
        trace = [row(0), row(1, price=True), row(2, source=99),
                 dict(row(3), symbol="OTHER"), row(4, price=900)]
        events = list(replay_health(trace, 6, None))
        before, after = events[-2:]
        self.assertEqual((before["age_s"], before["invalid"], before["late"]), (4, 2, 1))
        self.assertEqual(after["accepted"], 2)
        self.assertIsNone(after["state"])

    def test_bounded_window_and_equal_source_times(self):
        health = StreamHealth("TEST", 6, None, capacity=2)
        for now in (0, 1, 5):
            health.observe(row(now), now)
        self.assertEqual(len(health.recent), 2)
        self.assertEqual(health.accepted, 3)
        self.assertEqual(health.snapshot(6, "timer")["mean_gap_s"], 4)

    def test_reject_unusable_timelines(self):
        for rows in [[], [None], [{}], [row(-1)], [row(1), row(0)],
                     [row(float("nan"))], [row(1000000000)], [row(True)]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                list(replay_health(rows, 6, None))
