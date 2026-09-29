"""Docker Compose reads `KEY=   # note` as the value "# note" (it once sent a comment as the API key)."""

import re
from pathlib import Path

ENV_EXAMPLE = Path(__file__).parents[2] / ".env.example"


def test_env_example_has_no_inline_comments() -> None:
    bad = [line for line in ENV_EXAMPLE.read_text().splitlines()
           if re.match(r"^[A-Z_][A-Z0-9_]*=", line) and "#" in line]
    assert not bad, f"put comments on their own line: {bad}"
