import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE = SKILL_ROOT / "SKILL.md"


class SkillMetadataTests(unittest.TestCase):
    def test_frontmatter_parses(self):
        lines = SKILL_FILE.read_text().splitlines()
        self.assertEqual(lines[0], "---")
        end = lines.index("---", 1)
        metadata = {}
        for line in lines[1:end]:
            if ":" in line:
                key, value = line.split(":", 1)
                metadata[key.strip()] = value.strip()
        self.assertEqual(metadata["name"], "ubuntu-core-image")
        self.assertIn("Ubuntu Core", metadata["description"])
        self.assertIn("imagecraft", metadata["description"])
        self.assertIn("model assertions", metadata["description"])

    def test_skill_stays_under_line_limit(self):
        self.assertLess(len(SKILL_FILE.read_text().splitlines()), 500)


if __name__ == "__main__":
    unittest.main()
