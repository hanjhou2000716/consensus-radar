import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "update_prices.py"
SPEC = importlib.util.spec_from_file_location("cr_update_prices", SCRIPT)
UPDATER = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(UPDATER)


class PriceUpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cr-price-test-")
        self.data_path = Path(self.temp_dir.name) / "data.json"
        self.initial = {
            "meta": {
                "updatedAt": "2026-12-12T22:00:00+08:00",
                "priceDate": "2026-12-10",
            },
            "cards": [
                {"symbol": "GOOD", "market": "us", "close": 10, "changePct": 0, "closeDate": "2026-12-10"},
                {"symbol": "FAIL", "market": "us", "close": 20, "changePct": 0, "closeDate": "2026-12-10"},
            ],
            "quotes": [
                {"name": "Index A", "price": 100, "changePct": 1, "date": "2026-12-10"},
                {"name": "Index B", "price": 200, "changePct": -1, "date": "2026-12-10"},
            ],
            "episodes": [{"title": "preserve"}],
        }
        self.data_path.write_text(json.dumps(self.initial), encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_update(self, responses):
        def fake_fetch(symbol):
            return responses.get(symbol)

        with (
            patch.object(UPDATER, "DATA", self.data_path),
            patch.object(UPDATER, "INDICES", [("Index A", "A"), ("Index B", "B")]),
            patch.object(UPDATER, "fetch", side_effect=fake_fetch),
            patch.object(UPDATER.time, "sleep", return_value=None),
        ):
            return UPDATER.main()

    def test_partial_success_preserves_failed_prices_and_content(self):
        responses = {
            "GOOD": {"price": 12, "changePct": 2, "date": "2026-12-12"},
            "A": {"price": 102, "changePct": 2, "date": "2026-12-12"},
        }
        self.assertEqual(self.run_update(responses), 0)
        result = json.loads(self.data_path.read_text(encoding="utf-8"))
        self.assertEqual(result["cards"][0]["close"], 12)
        self.assertEqual(result["cards"][1], self.initial["cards"][1])
        self.assertEqual(result["quotes"][0]["price"], 102)
        self.assertEqual(result["quotes"][1], self.initial["quotes"][1])
        self.assertEqual(result["episodes"], self.initial["episodes"])
        self.assertEqual(result["meta"]["updatedAt"], self.initial["meta"]["updatedAt"])
        self.assertIn("pricesUpdatedAt", result["meta"])

    def test_all_failed_sources_leave_data_unchanged(self):
        before = self.data_path.read_bytes()
        self.assertEqual(self.run_update({}), 1)
        self.assertEqual(self.data_path.read_bytes(), before)

    def test_stale_responses_are_rejected(self):
        stale = {
            "GOOD": {"price": 9, "changePct": -1, "date": "2026-12-09"},
            "FAIL": {"price": 19, "changePct": -1, "date": "2026-12-09"},
            "A": {"price": 99, "changePct": -1, "date": "2026-12-09"},
            "B": {"price": 199, "changePct": -1, "date": "2026-12-09"},
        }
        before = self.data_path.read_bytes()
        self.assertEqual(self.run_update(stale), 1)
        self.assertEqual(self.data_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
