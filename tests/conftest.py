import sys
from pathlib import Path

import pytest

# The project is a flat set of modules in the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db_setup  # noqa: E402


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    db_setup.init_db(path)
    return path
