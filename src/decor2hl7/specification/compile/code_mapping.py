"""Publish the compiler's input-independent code mapping scaffold."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ...code_mapping import code_mapping_defaults, render_code_mapping
from ...i18n import localized
from ...workspace import write_json


@localized
def write_code_mapping(
    model_dir: Path,
    model: Mapping[str, Any],
    *,
    output_language: str = "en",
) -> dict[str, Any]:
    """Write the model-derived code mapping before any CSV inspection."""
    proposal = code_mapping_defaults(model)
    report = render_code_mapping(model, proposal["fields"], {})
    write_json(model_dir / "codes-mapping.proposed.json", proposal)
    (model_dir / "codes-mapping.md").write_text(report, encoding="utf-8")
    return proposal
