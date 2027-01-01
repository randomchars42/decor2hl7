"""Render a human-readable catalogue from the canonical input definition only."""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any, Mapping

from ..i18n import Translator, message_ids
from ..lib.handoff import dataset_index, occurs

CATALOGUE = "input-definition.md"


def _cell(value: Any) -> str:
    """Preserve visible owner text without introducing Markdown table markup."""
    return re.sub(r"([\\|`*_\[\]<>])", r"\\\1", " ".join(str(value).splitlines()))


def _code(value: Any) -> str:
    text = " ".join(str(value).splitlines()).replace("|", r"\|")
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{ticks} {text} {ticks}" if "`" in text else f"{ticks}{text}{ticks}"


def _codes(values: list[Any]) -> str:
    return ", ".join(_code(value) for value in values) or "—"


def _table(lines: list[str], header: str, rows: list[list[str]]) -> None:
    lines.extend(["", header, "| " + " | ".join(["---"] * len(rows[0])) + " |"])
    lines.extend("| " + " | ".join(row) + " |" for row in rows)


def render_input_catalogue(definition: Mapping[str, Any], *, output_language: str = "en") -> str:
    """Describe declared groups, values and constraints, without proposing locators."""
    tr = Translator(output_language).text
    ids = message_ids("markdown")
    nodes, repeats = dataset_index(definition)
    spec = definition["specification"]
    lines = [
        tr("markdown.catalogue.title"), "",
        tr("markdown.catalogue.release", key=_code(spec["release"]["key"]), date=_code(spec["release"]["date"])),
        tr("markdown.catalogue.transaction", key=_code(spec["transaction"]["key"]),
           oid=_code(spec["transaction"]["id"]), date=_code(spec["transaction"]["effective_date"])),
        tr("markdown.catalogue.dataset", oid=_code(spec["dataset_id"]) if spec["dataset_id"] is not None else "—"),
        "", tr("markdown.catalogue.guidance"),
        "", tr("markdown.catalogue.fields"),
        "", tr("markdown.catalogue.cardinality_note"),
    ]
    leaves: dict[str, list[list[str]]] = defaultdict(list)

    def cardinality(path: str, node: Mapping[str, Any]) -> str:
        low, high = occurs(node["occurs"], path)
        bounds = f"{low}..{high if high is not None else '*'}"
        if "required_value" in node:
            bounds += "; " + tr("markdown.catalogue.value_required" if node["required_value"]
                                else "markdown.catalogue.value_optional")
        return bounds

    def datatype(value: str) -> str:
        key = f"markdown.catalogue.type_{value}"
        return f"{tr(key)} ({_code(value)})" if key in ids else _code(value)

    for path, node in nodes.items():
        if "children" in node:
            continue
        constraints = [
            tr(f"markdown.catalogue.{key}", value=_code(node[key]))
            for key in ("precision", "min_value") if key in node
        ]
        units = node.get("units", [])
        if node.get("unit"):
            constraints.append(tr("markdown.catalogue.unit", value=_code(node["unit"])))
        if units and units != [node.get("unit")]:
            constraints.append(tr("markdown.catalogue.units", value=_codes(units)))
        leaves[path.rpartition(".")[0]].append([
            _cell(node.get("label", "")), _code(path), datatype(node["type"]), cardinality(path, node),
            "; ".join(constraints) or "—", _code(node["domain"]) if "domain" in node else "—",
        ])

    def field_table(parent: str) -> None:
        if leaves[parent]:
            _table(lines, tr("markdown.catalogue.field_columns"), leaves[parent])

    if leaves[""]:
        lines.extend(["", tr("markdown.catalogue.top_level")])
        field_table("")
    for path, node in nodes.items():
        if "children" not in node:
            continue
        label = _cell(node.get("label", ""))
        lines.extend(["", f"### {label + ' — ' if label else ''}{_code(path)}", "",
                      tr("markdown.catalogue.group_cardinality", cardinality=cardinality(path, node))])
        if repeats[path] and repeats[path][-1] == path:
            lines.extend(["", tr("markdown.catalogue.occurrence_key")])
        field_table(path)

    lines.extend(["", tr("markdown.catalogue.site_values"), "", tr("markdown.catalogue.site_values_note")])
    site_rows = [
        [_code(name), _code(slot["datatype"]) if slot.get("datatype") else "—",
         tr(f"markdown.catalogue.channel_{slot['channel']}"),
         _codes(slot.get("required_binding_constraints", [])),
         ", ".join(f"{_code(key)} = {_code(value)}" for key, value in slot.get("fixed", {}).items()) or "—"]
        for name, slot in definition["site_values"].items()
    ]
    if site_rows:
        _table(lines, tr("markdown.catalogue.site_columns"), site_rows)
    else:
        lines.extend(["", tr("markdown.catalogue.none")])

    lines.extend(["", tr("markdown.catalogue.identifier_roots"), "", tr("markdown.catalogue.identifier_note"), ""])
    lines.extend(f"- {_code(name)}" for name in definition["identifier_roots"])
    if not definition["identifier_roots"]:
        lines.append(tr("markdown.catalogue.none"))

    lines.extend(["", tr("markdown.catalogue.domains"), "", tr("markdown.catalogue.domains_note")])
    if not definition["domains"]:
        lines.extend(["", tr("markdown.catalogue.none")])
    for key, domain in definition["domains"].items():
        lines.extend(["", f"### {_code(key)}", ""])
        if formal := domain.get("formal"):
            lines.append(tr("markdown.catalogue.formal_status", status=_code(formal["status"])))
            if formal.get("status") in {"bound", "unresolved", "referenced"} and not formal.get("complete"):
                lines.append(tr("markdown.catalogue.incomplete"))
            if formal.get("value_sets"):
                lines.append(tr("markdown.catalogue.value_sets", values=_codes([
                    f"{value['id']}@{value['effective_date']}" if value.get("effective_date") else value["id"]
                    for value in formal["value_sets"]
                ])))
        if coded_status := domain.get("coded", {}).get("status"):
            lines.append(tr("markdown.catalogue.coded_status", status=_code(coded_status)))
        if "resolved" in domain:
            lines.append(tr("markdown.catalogue.binding_resolved" if domain["resolved"]
                            else "markdown.catalogue.incomplete"))

        rows = [
            [_code(label), _code(info["code"]) if info.get("code") else "—",
             _code(info["code_system"]) if info.get("code_system") else "—",
             _codes(info.get("synonyms", [])),
             _code(info["ordinal"]) if "ordinal" in info else "—"]
            for label, info in domain.get("accepted", {}).items()
        ]
        rows.extend([_code(label), "—", "—", "—", "—"] for label in domain.get("logical_only", []))
        rows.extend(["—", _code(code), _code(system) if system else "—", "—", "—"]
                    for code, system in domain.get("members", []))
        if rows:
            _table(lines, tr("markdown.catalogue.domain_columns"), rows)
        else:
            lines.append(tr("markdown.catalogue.no_listed_values"))

    return "\n".join(lines) + "\n"
