import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def pytest_configure(config):
    config.addinivalue_line("markers", "network: needs internet (skipped unless -m network)")
    config.addinivalue_line("markers", "vm: needs the team VM (skipped unless -m vm)")


def pytest_collection_modifyitems(config, items):
    selected = config.getoption("-m") or ""
    for item in items:
        for mark in ("network", "vm"):
            if mark in item.keywords and mark not in selected:
                item.add_marker(pytest.mark.skip(reason=f"{mark} test; run with -m {mark}"))


@pytest.fixture
def fixtures_dir() -> Path:
    return ROOT / "tests" / "fixtures"
