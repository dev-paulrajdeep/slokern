"""DEMO DATA for serving-study decisions."""
import sys
from pathlib import Path
import unittest

import pytest

pytest.importorskip("aiohttp")
pytest.importorskip("transformers")

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from local_capacity import quantify


class CapacityTests(unittest.TestCase):
    def test_cancelled_request_invalidates_timing(self):
        rows = [dict(ttft=25, itl=10, tokens=128, lag=1)]*100
        result = quantify(rows + [dict(error="CancelledError")], 50, 500, 100)
        self.assertEqual(result["verdict"], "INCONCLUSIVE")
        self.assertEqual(result["errors"], 1)

    def test_limits(self):
        row = dict(ttft=500, itl=50, tokens=128, lag=1)
        rows = [row]*100
        self.assertEqual(quantify(rows, 50, 500, 100)["verdict"], "FEASIBLE")
        self.assertEqual(quantify(rows[:99], 50, 500, 100)["verdict"], "INCONCLUSIVE")
        self.assertEqual(quantify(rows, 50, 499, 100)["verdict"], "INFEASIBLE")
        self.assertEqual(quantify(rows + [dict(error="timeout", lag=1)]*2, 50, 500, 100)["verdict"], "INFEASIBLE")
        self.assertEqual(quantify([], 10, 500, 100)["verdict"], "INCONCLUSIVE")

    def test_scheduler_pairs_survive_json_roundtrip(self):
        import json
        from local_capacity import DEFAULT, normalize
        rows = {"baseline": {"limits": DEFAULT}, "candidate": {"limits": (8, 512)}}
        actual = normalize(json.loads(json.dumps(rows)))
        self.assertEqual(actual, rows)
        self.assertEqual(set(r["limits"] for r in actual.values()), {DEFAULT, (8, 512)})
