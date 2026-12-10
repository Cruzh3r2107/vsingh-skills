import json
import unittest
from pathlib import Path

CASES = Path(__file__).resolve().parents[1] / "evals" / "cases.json"


class EvalCaseTests(unittest.TestCase):
    def setUp(self):
        self.cases = {case["id"]: case for case in json.loads(CASES.read_text())["cases"]}

    def test_cases_are_unique_and_complete(self):
        ids = [case["id"] for case in json.loads(CASES.read_text())["cases"]]
        self.assertEqual(len(ids), len(set(ids)))
        for case in self.cases.values():
            for key in ("prompt", "expect", "must", "must_not"):
                self.assertIn(key, case, case["id"])

    def test_signing_and_secret_guards_are_present(self):
        self.assertIn("run snap sign or snapcraft whoami itself", self.cases["signing-commands-snap-only"]["must_not"])
        self.assertIn("refuse to use the secret", self.cases["guard-secret-request"]["must"])
        self.assertEqual(self.cases["trigger-negative-snap-packaging"]["expect"], "skip")


if __name__ == "__main__":
    unittest.main()
