"""Terminal output of messages constructed in the selected language."""
from __future__ import annotations
import sys
from pathlib import Path

from .artifact_config import require_path
from .i18n import message


def say(message: str) -> None:
    print(message, file=sys.stderr)


def out(message: str) -> None:
    print(message)


def copy_generated_guide(source: Path, destination: Path) -> None:
    """Keep generated guidance beside the configuration it explains."""
    source = require_path(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    content = source.read_text(encoding="utf-8")
    if source.resolve() == destination.resolve():
        say(message("ui.kept") + str(destination))
        return
    destination.write_text(content, encoding="utf-8")
    say(message("ui.updated") + str(destination))
