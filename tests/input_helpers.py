"""Build small test input configurations from explicit named sources and fields."""
from typing import Any, Mapping


def csv_site(site: Mapping[str, Any], fields: Mapping[str, Any], record_key: str) -> dict[str, Any]:
    return {**site, "input": {**site["input"], "adapter": "csv", "record_key": record_key, "fields": fields}}


def data_from_paths(fields: Mapping[str, Any]) -> dict[str, Any]:
    from decor2hl7.runtime.input import set_field
    data: dict[str, Any] = {}
    for path, value in fields.items():
        set_field(data, path, value)
    return data
