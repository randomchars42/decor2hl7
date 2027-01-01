"""Output paths derived only from explicit handoff identity."""
from pathlib import Path
from typing import Any, Mapping


def transaction_out_dir(root: Path, release: Mapping[str, Any], transaction: Mapping[str, Any]) -> Path:
    return root / "out" / str(release["key"]) / str(transaction["key"])
