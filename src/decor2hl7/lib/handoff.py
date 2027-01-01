"""Canonical handoff shapes, checked independently of workflow implementations.

These contracts describe declared data, not a second compilation or execution
engine. Indexes are derived from the hierarchy; legacy layouts are not readers.
"""
from __future__ import annotations

from typing import Any, Mapping
from pathlib import Path
from .io import load_json
from .contracts import DatasetModel, dataset_model

from .transforms import validate_transform

INPUT_DEFINITION = "input-definition.json"
TEMPLATE = "template.json"
SITE = "site.json"
PORTABLE_FILES = (INPUT_DEFINITION, TEMPLATE)
SITE_REQUIREMENT_CHANNELS = frozenset({"values", "fallback_if_active"})
CONNECTIONS = "connections.json"
FIELD_MODES = frozenset({"assign", "presence", "fallback", "fallback_if_active", "if_active"})
STRUCTURE_TYPES = frozenset({"coalesce", "concatenate", "compose_coded", "repeat_by_discriminator"})


def object_at(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{where}: expected object")
    return value


def shape(value: Any, where: str, required: str, optional: str = "") -> Mapping[str, Any]:
    row = object_at(value, where)
    needed, permitted = set(required.split()), set((required + " " + optional).split())
    if needed - row.keys() or row.keys() - permitted:
        raise ValueError(f"{where}: missing {sorted(needed - row.keys())}, unknown {sorted(row.keys() - permitted)}")
    return row


def array(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: expected array")
    return value


def occurs(value: Any, where: str) -> tuple[int, int | None]:
    bounds = array(value, where)
    if len(bounds) != 2:
        raise ValueError(f"{where}: expected [minimum, maximum]")
    low, high = bounds
    if type(low) is not int or low < 0 or (high is not None and (type(high) is not int or high < low)):
        raise ValueError(f"{where}: invalid cardinality")
    return low, high


def reference(value: Any, choices: Mapping[str, Any] | set[str], where: str) -> None:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{where}: unknown reference {value!r}")


def dataset_index(definition: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], dict[str, tuple[str, ...]]]:
    """Index leaves/groups and derive repeat ancestry from one dataset hierarchy."""
    nodes: dict[str, Mapping[str, Any]] = {}
    repeats: dict[str, tuple[str, ...]] = {}
    domains = object_at(definition["domains"], "domains")

    def visit(children: Any, prefix: str, chain: tuple[str, ...]) -> None:
        for name, node in object_at(children, prefix or "dataset").items():
            if not name or "." in name:
                raise ValueError(f"invalid dataset segment {name!r}")
            path = f"{prefix}.{name}" if prefix else name
            row = object_at(node, path)
            if "children" in row:
                shape(row, path, "occurs children", "label required_value")
            else:
                shape(row, path, "occurs type", "label domain precision unit units min_value required_value")
                if "domain" in row:
                    reference(row["domain"], domains, path)
                if not isinstance(row["type"], str) or not row["type"]:
                    raise ValueError(f"{path}: missing datatype")
            _, maximum = occurs(row["occurs"], path)
            nodes[path] = row
            next_chain = (*chain, path) if "children" in row and (maximum is None or maximum > 1) else chain
            repeats[path] = next_chain
            if "children" in row:
                visit(row["children"], path, next_chain)

    visit(definition["dataset"], "", ())
    return nodes, repeats


def occurrence_alignments(definition: Mapping[str, Any], template: Mapping[str, Any]) -> list[tuple[list[int] | None, int] | None]:
    """Derive prepared scalar alignment from explicit for_each and tree scopes.

    No alignment is inferred between independent repetitions. An unmatched
    chain is represented as unresolved; admission remains Stage 1's concern.
    """
    _, chains = dataset_index(definition)
    anchors = {rule["group"]: rule["location"] for rule in template["structures"] if rule["type"] == "for_each"}
    scopes: dict[str, dict[int, str]] = {}

    def visit(node: Mapping[str, Any]) -> None:
        for name, depth in node.get("repeat_sources", []):
            if depth is not None:
                scope = scopes.setdefault(name, {})
                if depth in scope and scope[depth] != node["id"]:
                    raise ValueError(f"{name}: ambiguous repeat scope")
                scope[depth] = node["id"]
        for child in node.get("children", []):
            visit(child)

    visit(template["document"])
    result: list[tuple[list[int] | None, int] | None] = []
    for rule in template["assignments"]:
        if rule["mode"] == "presence":
            result.append(None)
            continue
        scope = scopes.get(rule["slot"], {})
        if set(scope) != set(range(len(scope))):
            raise ValueError(f"{rule['slot']}: incomplete repeat scope")
        chain = chains[template["expressions"][rule["expression"]]["field"]]
        positions: list[int] = []
        for group in chain:
            matches = [index for index, location in scope.items() if location == anchors.get(group)]
            if len(matches) != 1:
                break
            positions.append(matches[0])
        aligned = len(positions) == len(chain) and positions == sorted(set(positions))
        result.append((positions if aligned else None, len(scope)))
    return result


def check_input_definition(value: Any) -> None:
    definition = shape(value, INPUT_DEFINITION, "specification dataset domains site_values identifier_roots")
    spec = shape(definition["specification"], "specification", "release transaction dataset_id")
    for key, fields in (("release", "key date"), ("transaction", "key id effective_date")):
        row = shape(spec[key], key, fields)
        if not all(isinstance(item, str) and item for item in row.values()):
            raise ValueError(f"{key}: incomplete identity")
    for key in ("release", "transaction"):
        if spec[key]["key"] in (".", "..") or any(char in spec[key]["key"] for char in ("/", "\\", ":")):
            raise ValueError(f"{key}: invalid identity key")
    dataset_index(definition)
    roots = array(definition["identifier_roots"], "identifier roots")
    if any(not isinstance(root, str) or not root for root in roots) or len(set(roots)) != len(roots):
        raise ValueError("invalid identifier roots")
    for name, domain in object_at(definition["domains"], "domains").items():
        object_at(domain, name)
    for name, slot in object_at(definition["site_values"], "site_values").items():
        row = object_at(slot, name)
        if row.get("channel") not in SITE_REQUIREMENT_CHANNELS:
            raise ValueError(f"{name}: invalid site value channel")
        for binding in array(row.get("required_binding_constraints", []), name):
            reference(binding, definition["domains"], name)


def check_template(definition: Mapping[str, Any], value: Any) -> None:
    """Check canonical references and operation shapes, not clinical validity."""
    check_input_definition(definition)
    nodes, repeats = dataset_index(definition)
    fields = {name for name, row in nodes.items() if "type" in row}
    template = shape(value, TEMPLATE, "document namespaces slots domains expressions assignments structures defaults null_flavor narratives companions replacement")
    slots = object_at(template["slots"], "slots")
    site_values = object_at(definition["site_values"], "site_values")
    target_domains = object_at(template["domains"], "template domains")
    input_domains = object_at(definition["domains"], "input domains")
    if target_domains.keys() & input_domains.keys():
        raise ValueError("a domain must be defined in only one file")
    domains = {**target_domains, **input_domains}
    for name, slot in slots.items():
        row = object_at(slot, name)
        site_constraints = {}
        if "site" in row:
            reference(row["site"], site_values, name)
            if row["site"] != name or not row.get("writable"):
                raise ValueError(f"{name}: site value needs its declared writable slot")
            site_constraints = site_values[row["site"]]
            if set(row) & set(site_constraints):
                raise ValueError(f"{name}: duplicate site constraint")
        for binding in (*row.get("required_binding_constraints", []), *site_constraints.get("required_binding_constraints", [])):
            reference(binding, domains, name)
        if "locations" in row:
            raise ValueError(f"{name}: slot locations belong to the document tree")

    locations: dict[str, Mapping[str, Any]] = {}
    placed: set[str] = set()
    site_placements: set[str] = set()

    def placement(row: Mapping[str, Any]) -> None:
        identity = row.get("id")
        if not isinstance(identity, str) or not identity or identity in locations:
            raise ValueError(f"invalid or duplicate document location {identity!r}")
        locations[identity] = row
        for name in array(row.get("slots", []), identity):
            reference(name, slots, identity)
            placed.add(name)
            if name in site_values:
                if name in site_placements:
                    raise ValueError(f"{name}: ambiguous site placement")
                site_placements.add(name)
        for name in array(row.get("writes", row.get("slots", [])), identity):
            reference(name, slots, identity)

    def walk(node: Any, parent: str = "") -> None:
        row = shape(node, "node", "id name kind occurs", "slots writes attributes children datatype mandatory conformance transparent_inline fixed_text xsi_type unit properties qname diagnostic fixed_attributes fixed_code representation assertion_context repeat_sources roles")
        identity = row["id"]
        if not isinstance(identity, str) or (not parent and identity != "0") or (
            parent and (identity.rpartition(".")[0] != parent or not identity.rpartition(".")[2].isdigit()
                        or int(identity.rpartition(".")[2]) >= 100000)
        ):
            raise ValueError(f"invalid physical location {identity!r}")
        placement(row)
        occurs(row["occurs"], str(row["id"]))
        if "representation" in row:
            reference(row["representation"], slots, str(row["id"]))
        for index, attr in enumerate(array(row.get("attributes", []), "attributes")):
            placement(shape(attr, "attribute", "id name", "slots writes qname value optional conditional_fixed"))
            if attr["id"] != f"{identity}.{100000 + index}":
                raise ValueError("invalid attribute location")
        for name, depth in array(row.get("repeat_sources", []), "repeat_sources"):
            reference(name, slots, "repeat source")
            if depth is not None and (type(depth) is not int or depth < 0):
                raise ValueError("invalid repeat dimension")
        for role in array(row.get("roles", []), "roles"):
            role_row = shape(role, "role", "role", "slot")
            if "slot" in role_row:
                reference(role_row["slot"], slots, "role")
        children = array(row.get("children", []), "children")
        for child in children:
            walk(child, identity)
        if {child["id"] for child in children} != {f"{identity}.{i}" for i in range(len(children))}:
            raise ValueError(f"{identity}: missing physical child location")

    walk(template["document"])
    if placed != set(slots):
        raise ValueError(f"unplaced slots: {sorted(set(slots) - placed)}")
    expressions = object_at(template["expressions"], "expressions")
    for name, raw in expressions.items():
        expr = shape(raw, name, "field", "transform")
        reference(expr["field"], fields, name)
        if "transform" in expr and (expr["transform"] is None or expr["transform"] == {"type": "identity"}):
            raise ValueError(f"{name}: omit identity transforms")
        errors = validate_transform(expr.get("transform"))
        if errors:
            raise ValueError(f"{name}: {errors}")
    for raw in array(template["assignments"], "assignments"):
        rule = shape(raw, "assignment", "slot expression mode", "guard")
        reference(rule["slot"], slots, "assignment slot")
        reference(rule["expression"], expressions, "assignment expression")
        if rule["mode"] not in FIELD_MODES:
            raise ValueError(f"unknown assignment mode {rule['mode']!r}")
        if (rule["mode"] == "if_active") != ("guard" in rule):
            raise ValueError("if_active requires exactly one guard")
        if "guard" in rule:
            reference(rule["guard"], slots, "guard")

    structures: set[str] = set()
    for raw in array(template["structures"], "structures"):
        rule = shape(raw, "structure", "id type", "slot sources options branches depth group location")
        if not isinstance(rule["id"], str) or rule["id"] in structures:
            raise ValueError("duplicate or invalid structural rule")
        structures.add(rule["id"])
        kind = rule["type"]
        if kind == "for_each":
            shape(rule, "for_each", "id type group location")
            reference(rule["group"], nodes, "for_each group")
            if "children" not in nodes[rule["group"]] or not repeats[rule["group"]] or repeats[rule["group"]][-1] != rule["group"]:
                raise ValueError("for_each requires a repeating dataset group")
            reference(rule["location"], locations, "for_each location")
            continue
        if kind not in STRUCTURE_TYPES:
            raise ValueError(f"unknown structural operation {kind!r}")
        reference(rule.get("slot"), slots, "structure slot")
        if kind == "repeat_by_discriminator":
            shape(rule, kind, "id type slot branches depth options")
            if type(rule["depth"]) is not int or rule["depth"] < 0:
                raise ValueError("invalid discriminator occurrence depth")
            options = shape(rule["options"], kind, "discriminator", "coalesce_existing_discriminator")
            discriminator = shape(options["discriminator"], "discriminator", "target")
            reference(discriminator["target"], slots, "discriminator target")
            branches = array(rule["branches"], "branches")
            if not branches:
                raise ValueError("empty discriminator branches")
            for branch in branches:
                item = shape(branch, "branch", "expression constants")
                reference(item["expression"], expressions, "branch expression")
                for name in object_at(item["constants"], "constants"):
                    reference(name, slots, "discriminator constant")
        else:
            shape(rule, kind, "id type slot sources options")
            option_keys = {"coalesce": "policy transform", "concatenate": "separator transform", "compose_coded": "null_flavor"}
            shape(rule["options"], kind, "", option_keys[kind])
            sources = array(rule["sources"], "structure sources")
            if len(sources) < 2 or (kind == "compose_coded" and len(sources) != 2):
                raise ValueError("invalid structure source count")
            for entry in sources:
                reference(entry, expressions, "structure source")
        errors = validate_transform(rule["options"].get("transform"))
        if errors:
            raise ValueError(f"structure transform: {errors}")

    occurrence_alignments(definition, template)

    if {slot.get("site") for slot in slots.values() if "site" in slot} != set(site_values):
        raise ValueError("site requirements and template slots disagree")
    for name in definition["identifier_roots"]:
        reference(name, slots, "identifier root")
    for name in object_at(template["defaults"], "defaults"):
        reference(name, slots, "default slot")
    narratives = shape(template["narratives"], "narratives", "sections sources links activation")
    sections = object_at(narratives["sections"], "sections")
    for name, section in sections.items():
        reference(name, slots, "narrative section")
        if section.get("title_target"):
            reference(section["title_target"], slots, "section title")
    for item in array(narratives["sources"], "narrative sources"):
        reference(item["expression"], expressions, "narrative source")
        reference(item["section"], sections, "narrative source section")
        reference(item["target_name"], slots, "narrative source target")
        if item.get("coalesce"):
            reference(item["coalesce"], structures, "narrative coalesce")
    for name, activation in object_at(narratives["activation"], "activation").items():
        reference(name, slots, "narrative activation")
        reference(activation[0], sections, "narrative activation section")
    for link in array(narratives["links"], "narrative links"):
        for name in (link["source_name"], link["reference_name"], link["section_name"], *link["owner_targets"]):
            reference(name, slots, "narrative link")
    for owners, companions in array(template["companions"], "companions"):
        for name in (*owners, *(name for name, _ in companions)):
            reference(name, slots, "companion")


def check_site_shape(value: Any, definition: Mapping[str, Any]) -> None:
    """Validate the static, user-authored table interface, not source data."""
    nodes, repeats = dataset_index(definition)
    site = shape(value, SITE, "input values", "timezone transport operation identifiers organization")
    cfg = shape(site["input"], "input", "adapter case_source record_key sources fields", "extraction parsing")
    if cfg["adapter"] not in {"csv", "odbc", "sqlite"}:
        raise ValueError("unknown input adapter")
    if cfg["adapter"] == "csv" and "extraction" in cfg:
        raise ValueError("CSV input has no extraction policy")
    sources = object_at(cfg["sources"], "sources")
    reference(cfg["case_source"], sources, "case source")
    for name, source in sources.items():
        row = shape(source, name, "path", "record_key occurrences primary order_by")
        if not isinstance(row["path"], str) or not row["path"]:
            raise ValueError(f"{name}: missing source path")
        for group, column in object_at(row.get("occurrences", {}), "occurrences").items():
            reference(group, nodes, name)
            if "children" not in nodes[group] or not repeats[group] or repeats[group][-1] != group or not isinstance(column, str) or not column:
                raise ValueError(f"{name}: invalid occurrence key {group}")
    fields = {name for name, row in nodes.items() if "type" in row}
    for name, raw in object_at(cfg["fields"], "field mappings").items():
        reference(name, fields, "field mapping")
        locator = shape(raw, name, "source column", "aliases parse_as transform")
        reference(locator["source"], sources, name)
        if not isinstance(locator["column"], str) or not locator["column"]:
            raise ValueError(f"{name}: missing mapped column")
        if not set(repeats[name]) <= set(sources[locator["source"]].get("occurrences", {})):
            raise ValueError(f"{name}: missing explicit occurrence keys")
        if validate_transform(locator.get("transform")):
            raise ValueError(f"{name}: invalid input transform")
    if set(object_at(site["values"], "site values")) != set(definition["site_values"]):
        raise ValueError("site values must match the declared requirements")


def check_record_shape(value: Any, definition: Mapping[str, Any]) -> None:
    """Check hierarchical record identity/shape without repeating formal validation."""
    record = shape(value, "record", "key data", "problems")
    if not isinstance(record["key"], str) or not record["key"]:
        raise ValueError("missing record key")

    def walk(data: Any, dataset: Any) -> None:
        row = object_at(data, "record data")
        children = object_at(dataset, "dataset")
        for name, item in row.items():
            reference(name, children, "record field")
            node = children[name]
            if "children" not in node:
                if item is None:
                    raise ValueError(f"{name}: omit absent fields")
                continue
            _, maximum = occurs(node["occurs"], name)
            if maximum is None or maximum > 1:
                keys: set[str] = set()
                for occurrence in array(item, name):
                    instance = shape(occurrence, name, "key data")
                    key = instance["key"]
                    if not isinstance(key, str) or not key or key in keys:
                        raise ValueError(f"{name}: duplicate or invalid occurrence key")
                    keys.add(key)
                    walk(instance["data"], node["children"])
            else:
                walk(item, node["children"])

    walk(record["data"], definition["dataset"])


def portable_directory(root: Path, override: str | Path | None = None) -> Path:
    return Path(override).expanduser().resolve() if override is not None else root / "portable"


def read_input_definition(directory: Path) -> dict[str, Any]:
    value = load_json(directory / INPUT_DEFINITION)
    check_input_definition(value)
    return value


def input_model(definition: Mapping[str, Any]) -> DatasetModel:
    """Derive the flat input index used by existing normalization/occurrence code.

    This is in-memory navigation only; no compiled model is exchanged or read.
    The admitted logical labels have already been filtered by Stage 1.
    """
    nodes, repeats = dataset_index(definition)
    spec = definition["specification"]
    fields: dict[str, Any] = {}
    groups: dict[str, Any] = {}
    for path, node in nodes.items():
        low, high = node["occurs"]
        row: dict[str, Any] = {"min": low, "max": high, "parent": path.rpartition(".")[0] or None,
                               "repeat_chain": list(repeats[path]), "required": node.get("required_value", bool(low))}
        if "label" in node:
            row["name"] = node["label"]
        if "children" in node:
            row["repeating"] = bool(repeats[path] and repeats[path][-1] == path)
            groups[path] = row
            continue
        row.update({name: node[name] for name in ("type", "precision", "unit", "units", "min_value") if name in node})
        if "domain" in node:
            domain = definition["domains"][node["domain"]]
            accepted = domain.get("accepted", {})
            row["accepted_values"] = accepted
            row["logical_domain"] = {"options": {**accepted, **{label: {} for label in domain.get("logical_only", [])}}}
            # Completeness was applied when compiling logical_only. No second
            # owner-evidence filter is needed in this derived input index.
            row["formal_terminology"] = {key: value for key, value in domain.get("formal", {}).items() if key == "status"}
            row["coded_domain"] = domain.get("coded", {})
        fields[path] = row
    return dataset_model({"meta": {"dataset_id": spec["dataset_id"], "transaction_id": spec["transaction"]["id"],
                                  "transaction_effective_date": spec["transaction"]["effective_date"]},
                          "groups": groups, "fields": fields})
