import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import uc_image

MODEL = FIXTURES / "signed-assertion.model"


def run(args, env=None, cwd=None):
    return subprocess.run([sys.executable, *args], text=True, capture_output=True, env=env, cwd=cwd)


if __name__ == "__main__":
    unittest.main()
