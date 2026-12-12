from pathlib import Path

import pytest

from tarkov_helper.models import Profile, Progress, Snapshot, load_snapshot

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def snapshot() -> Snapshot:
    return load_snapshot(FIXTURES / "snapshot.json")


@pytest.fixture
def profile() -> Profile:
    return Profile(level=5, roubles=500_000)


@pytest.fixture
def progress() -> Progress:
    return Progress()


@pytest.fixture
def log_root() -> Path:
    return FIXTURES / "logs"
