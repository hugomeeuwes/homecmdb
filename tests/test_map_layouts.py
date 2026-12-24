"""Run the JavaScript tests of the network map, when Node.js is available."""

import shutil
import subprocess
from pathlib import Path

import pytest

TEST_FILES = sorted((Path(__file__).parent / "js").glob("*.test.mjs"))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_map_layouts() -> None:
    """Every item gets its own place, also after changing the view."""
    assert TEST_FILES
    result = subprocess.run(
        ["node", "--test", *map(str, TEST_FILES)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
