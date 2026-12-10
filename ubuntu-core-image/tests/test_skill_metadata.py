import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE = SKILL_ROOT / "SKILL.md"


class SkillMetadataTests(unittest.TestCase):
    def test_frontmatter_parses(self):
        import yaml
        text = SKILL_FILE.read_text()
        self.assertTrue(text.startswith("---\n"))
        metadata = yaml.safe_load(text.split("---")[1])
        self.assertEqual(metadata["name"], "ubuntu-core-image")
        for phrase in ("Ubuntu Core", "imagecraft", "model assertions", "WHEN:"):
            self.assertIn(phrase, metadata["description"])
        self.assertIn("version", metadata["metadata"])

    def test_skill_stays_under_line_limit(self):
        self.assertLess(len(SKILL_FILE.read_text().splitlines()), 500)


if __name__ == "__main__":
    unittest.main()
