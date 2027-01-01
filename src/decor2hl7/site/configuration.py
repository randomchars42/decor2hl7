"""Validate the input definition and authored site configuration, without source access."""
from pathlib import Path

from ..lib.handoff import read_input_definition, input_index
from ..lib.io import load_json
from ..lib.site_config import check_site_shape, check_query_files


def check_site(input_definition: Path, site_config: Path) -> None:
    definition = read_input_definition(input_definition)
    site = load_json(site_config)
    check_site_shape(site, definition, input_index(definition)["fields"])
    check_query_files(site, site_config.parent)
