import unittest
from pathlib import Path

import yaml

SKILL_FILE = Path(__file__).resolve().parents[1] / "SKILL.md"


class SkillMetadataTests(unittest.TestCase):
    def test_frontmatter_parses(self):
        metadata = yaml.safe_load(SKILL_FILE.read_text().split("---")[1])
        self.assertEqual(metadata["name"], "gadget-snap")
        self.assertIn("WHEN:", metadata["description"])
        self.assertIn("version", metadata["metadata"])


if __name__ == "__main__":
    unittest.main()
