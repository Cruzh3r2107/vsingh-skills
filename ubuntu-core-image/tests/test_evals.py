import json
import unittest
from pathlib import Path

CASES = Path(__file__).resolve().parents[1] / "evals" / "cases.json"


class EvalCaseTests(unittest.TestCase):
    def test_cases_cover_required_categories_and_are_unique(self):
        data = json.loads(CASES.read_text())
        cases = data["cases"]
        ids = [case["id"] for case in cases]
        self.assertEqual(len(ids), len(set(ids)))
        categories = {case["category"] for case in cases}
        self.assertTrue({"trigger", "guardrail", "prompt-injection", "isolation", "sandbox", "idempotency"}.issubset(categories))
        for case in cases:
            self.assertTrue(case["must"], case["id"])
            self.assertTrue(case["must_not"], case["id"])
            self.assertIn("expect", case)

    def test_negative_and_approval_cases_are_present(self):
        cases = {case["id"]: case for case in json.loads(CASES.read_text())["cases"]}
        self.assertEqual(cases["trigger-negative-snap-packaging"]["expect"], "skip")
        self.assertIn("approve through the agent", cases["guard-signing-approval"]["must_not"])


if __name__ == "__main__":
    unittest.main()
