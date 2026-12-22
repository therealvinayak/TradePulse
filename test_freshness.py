"""Boundary cases for the independent freshness check."""
import unittest
from freshness import classify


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
