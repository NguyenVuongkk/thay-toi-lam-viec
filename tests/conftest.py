import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def db(tmp_path):
    from smtjig.db import Database
    d = Database(tmp_path / "test.db")
    yield d
    d.close()
