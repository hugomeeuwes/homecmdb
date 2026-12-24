"""Run the JavaScript tests of the map layouts, when Node.js is available."""

import shutil
import subprocess
from pathlib import Path

import pytest

TEST_FILE = Path(__file__).parent / "js" / "map_layouts.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_map_layouts() -> None:
    """The layouts place every item, without overlap."""
    result = subprocess.run(
        ["node", "--test", str(TEST_FILE)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
