import json
from pathlib import Path

import pytest

from app.sim.models import Snapshot

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def snap() -> Snapshot:
    """Real simulator state at tick 8 (baseline scenario), recorded from the published image."""
    return Snapshot.model_validate(json.loads((FIXTURES / "snapshot_t8.json").read_text()))
