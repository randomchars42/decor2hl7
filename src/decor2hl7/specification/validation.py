"""Validation of configuration, compiled CDA constraints and normalized records."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Mapping
import xml.etree.ElementTree as ET

from ..contracts import NormalizedRecord
from .contracts import ReviewedBundle
from ..domain import accepted_values, admitted_logical_values
from ..i18n import Translator, message as _msg

from .assertions import evaluate as evaluate_assertion
from .bindings import (
    required_construction_gaps,
    for_each_target_positions,
    covered_shared_claims,
    non_null_requirement_satisfied,
    presence_target_complete,
    structure_rules,
    site_requirement_targets,
    validate_site_requirements,
    validate_structures,
    validate_target_defaults,
)
from ..data import field_required_in_scope, mapping_locator
from ..occurrences import present, value_at
from ..site_checks import check_site, input_mapping_errors, model_mapping_errors
from .cooccurrence import (
    cooccurrence_problem_message, datatype_cooccurrence_problems,
    unavoidable_targets_problems,
)
from ..cda.semantics import identifier_root_for_target, valid_oid
from .cda_semantics import transformed_compatibility
from .contracts import mapping_rules
from ..transforms import validate_transform
from ..cda.model import ValueRepresentationKind
from .narrative import validate_narratives
from .terminology import (
    finite_mapping_binding_errors,
    coded_fallback_rule_errors,
    reviewed_coded_map_rule_errors,
)


@dataclass(frozen=True)
class TargetClaims:
    paths: Mapping[str, list[str]]
    targets: set[str]
    presence_only: Mapping[str, bool]


def _mapping_shape_errors(
    csv_mapping: Mapping[str, Any], cda_mapping: Mapping[str, Any],
) -> list[str]:
    errors: list[str] = []
    for label, mapping, parse in (
        ("cda-mapping", cda_mapping, mapping_rules),
        ("csv-mapping", csv_mapping, mapping_locator),
    ):
        raw_fields = mapping.get("fields", {})
        if not isinstance(raw_fields, Mapping):
            errors.append(_msg('ui.mapping_fields_type', label=label))
            continue
        for path, raw in raw_fields.items():
            try:
                parse(raw)
            except ValueError as error:
                errors.append(f"{label}: {path}: {error}")
    return errors


def _mapping_identity_errors(
    model: Mapping[str, Any], cda: Mapping[str, Any],
    csv_mapping: Mapping[str, Any], cda_mapping: Mapping[str, Any],
) -> list[str]:
    errors: list[str] = []
    for name, mapping in (("csv-mapping", csv_mapping), ("cda-mapping", cda_mapping)):
        errors.extend(model_mapping_errors(model, name, mapping))
    configured_target = cda_mapping.get("target", {})
    compiled_template = cda.get("document_template", {})
    if isinstance(configured_target, Mapping) and isinstance(compiled_template, Mapping):
        configured_template = configured_target.get("template")
        expected_template = compiled_template.get("name")
        if (
            configured_template not in (None, "")
            and expected_template not in (None, "")
            and configured_template != expected_template
        ):
            errors.append(
                f"cda-mapping: target template {configured_template!r} does not match "
                f"compiled CDA {expected_template!r}"
            )
    fields = set(model.get("fields", {}))
    field_reviews = cda_mapping.get("field_reviews", {})
    if not isinstance(field_reviews, Mapping):
        errors.append("cda-mapping: field_reviews must be an object")
    else:
        allowed_review_keys = {
            "status", "reason", "decision", "reviewed_at", "evidence",
        }
        for path, review in field_reviews.items():
            if path not in fields:
                errors.append(
                    f"cda-mapping: field_reviews references unknown model field {path}"
                )
                continue
            if not isinstance(review, Mapping):
                errors.append(
                    f"cda-mapping: field_reviews[{path!r}] must be an object"
                )
                continue
            if review.get("status") != "intentionally_unmapped":
                errors.append(
                    f"cda-mapping: field_reviews[{path!r}] has unsupported "
                    f"status {review.get('status')!r}"
                )
            if not isinstance(review.get("reason"), str) or not str(
                review.get("reason") or ""
            ).strip():
                errors.append(
                    f"cda-mapping: field_reviews[{path!r}] requires a reason"
                )
            extra = set(review) - allowed_review_keys
            if extra:
                errors.append(
                    f"cda-mapping: field_reviews[{path!r}] has unknown keys "
                    + ", ".join(sorted(map(str, extra)))
                )
            if cda_mapping.get("fields", {}).get(path) is not None:
                errors.append(
                    f"cda-mapping: field_reviews[{path!r}] is intentionally "
                    "unmapped but fields contains a mapping"
                )
    return errors


def _target_field_errors(
    model: Mapping[str, Any], cda: Mapping[str, Any],
    cda_mapping: Mapping[str, Any], site: Mapping[str, Any] | None,
) -> tuple[list[str], TargetClaims]:
    errors: list[str] = []
    targets = cda.get("targets", {})
    datapoints = cda.get("datapoints", {})
    structures_by_id = {
        str(rule.get("id") or ""): rule
        for rule in structure_rules(cda_mapping)
    }
    claims: dict[str, list[str]] = defaultdict(list)
    configured_targets: set[str] = set()
    configured_target_modes: dict[str, bool] = {}
    for path, value in cda_mapping.get("fields", {}).items():
        field = model.get("fields", {}).get(path, {})
        for rule in mapping_rules(value):
            target_name = str(rule["target"])
            cda_target_name = str(rule.get("cda_target") or target_name)
            if isinstance(datapoints, Mapping) and datapoints:
                datapoint = datapoints.get(target_name)
                if not isinstance(datapoint, Mapping):
                    # The mapping guide also exposes reviewed physical targets
                    # which are intentionally absent from generated logical
                    # proposal datapoints. They remain subject to the complete
                    # physical target, type, and conformance validation below.
                    if target_name in targets:
                        if cda_target_name != target_name:
                            errors.append(
                                f"cda-mapping: {path} physical target "
                                f"{target_name} resolves to itself, not "
                                f"{cda_target_name}"
                            )
                            continue
                        cda_target_name = target_name
                    else:
                        errors.append(
                            f"cda-mapping: {path} references unknown logical CDA "
                            f"datapoint {target_name}"
                        )
                        continue
                else:
                    modeled_target = str(datapoint.get("cda_target") or "")
                    if modeled_target and modeled_target != cda_target_name:
                        errors.append(
                            f"cda-mapping: {path} logical datapoint {target_name} resolves "
                            f"to {modeled_target}, not {cda_target_name}"
                        )
                        continue
                    cda_target_name = modeled_target or cda_target_name
            target = targets.get(cda_target_name)
            if target is None:
                errors.append(
                    f"cda-mapping: {path} references unknown CDA target {cda_target_name}"
                )
                continue
            mode = rule.get("mode")
            if mode not in {
                None, "fallback", "fallback_if_active", "if_active", "presence",
            }:
                errors.append(
                    f"cda-mapping: {path} -> {target_name}: unknown assignment mode "
                    f"{rule.get('mode')!r}"
                )
            if mode not in {"fallback", "fallback_if_active"}:
                claims[cda_target_name].append(path)
            configured_targets.add(cda_target_name)
            configured_target_modes[cda_target_name] = bool(
                configured_target_modes.get(cda_target_name, True)
                and mode == "presence"
            )
            valid_presence_target = bool(
                mode == "presence" and target.get("renderable")
                and target.get("has_children") and not target.get("prohibited")
                and presence_target_complete(cda, target)
            )
            if target.get("prohibited") or (
                not target.get("writable") and not valid_presence_target
            ):
                errors.append(
                    f"cda-mapping: {path} references prohibited/non-renderable "
                    f"target {cda_target_name}"
                )
            locations = target.get("locations", [])
            if len(locations) != 1:
                errors.append(f"cda-mapping: {path} target {cda_target_name} has {len(locations)} physical locations")
            transform = rule.get("transform")
            for binding_reason in finite_mapping_binding_errors(
                field, target, transform,
                cda.get("terminology_constraints", {}),
            ):
                errors.append(f"cda-mapping: {path} -> {target_name}: {binding_reason}")
            for transform_reason in validate_transform(transform):
                errors.append(
                    f"cda-mapping: {path} -> {target_name}: {transform_reason}"
                )
            if (
                isinstance(transform, Mapping)
                and transform.get("type") == "coded_fallback"
            ):
                for transform_reason in coded_fallback_rule_errors(
                    transform, target, targets,
                    cda.get("terminology_constraints", {}),
                ):
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: "
                        + transform_reason
                    )
            if (
                isinstance(transform, Mapping)
                and transform.get("type") == "reviewed_coded_map"
            ):
                for transform_reason in reviewed_coded_map_rule_errors(
                    transform, field, target, targets,
                    cda.get("terminology_constraints", {}),
                ):
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: "
                        + transform_reason
                    )
            if mode == "presence":
                if str(field.get("type") or "") != "boolean":
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: presence mode requires a boolean source"
                    )
                continue
            if mode in {"fallback_if_active", "if_active"}:
                review_reason = rule.get("reason")
                if not isinstance(review_reason, str) or not review_reason.strip():
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: "
                        f"{mode} requires a non-empty review reason"
                    )
            if mode == "if_active":
                active_if = str(rule.get("active_if") or "")
                guard = targets.get(active_if)
                if not active_if or not isinstance(guard, Mapping):
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: if_active "
                        "requires one exact active_if CDA target"
                    )
                elif active_if == cda_target_name:
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: if_active "
                        "cannot guard itself"
                    )
                elif list(guard.get("repeat_ancestors") or []) != list(
                    target.get("repeat_ancestors") or []
                ):
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: if_active "
                        "guard and value must have the same occurrence shape"
                    )
            if mode == "fallback_if_active":
                target_required = bool(target.get("mandatory")) or int(
                    target.get("min") or 0
                ) >= 1
                if not target_required:
                    errors.append(
                        f"cda-mapping: {path} -> {target_name}: "
                        "fallback_if_active requires a target that is mandatory "
                        "inside its active branch"
                    )
            compatibility_field = field
            structure_name = rule.get("structure")
            structure = structures_by_id.get(str(structure_name or ""), {})
            if structure.get("type") == "repeat_by_discriminator":
                compatibility_field = dict(field)
                chain = list(
                    field.get("repeat_chain")
                    or ([] if not field.get("repeat") else [field.get("repeat")])
                )
                compatibility_field["repeat_chain"] = chain + [
                    f"repeat_by_discriminator:{structure_name}"
                ]
            compatible: bool
            reasons: list[str]
            if (
                structure.get("type") == "compose_coded"
                and str(structure.get("target") or "") == cda_target_name
                and any(
                    isinstance(source, Mapping)
                    and str(source.get("source") or "") == str(path)
                    for source in structure.get("sources", [])
                )
            ):
                # The structure owns the role-specific transforms and composes
                # their outputs into one coded datatype.  Validating either
                # source directly against that final coded target would reject
                # the display-name text before composition.
                compatible, reasons = True, []
            else:
                compatible, reasons = transformed_compatibility(
                    compatibility_field, target, transform
                )
            if for_each_target_positions(field, target, cda, cda_mapping) is not None:
                reasons = [
                    compatibility_reason
                    for compatibility_reason in reasons
                    if not compatibility_reason.startswith("dataset has ")
                ]
                compatible = not reasons
            if not compatible:
                wording = "not directly executable" if not transform else "not executable with configured transform"
                errors.append(f"cda-mapping: {path} -> {target_name} is {wording}: " + "; ".join(reasons))
            representation = target.get("value_representation", {})
            if (
                isinstance(representation, Mapping)
                and representation.get("kind") == ValueRepresentationKind.IDENTIFIER.value
                and site is not None
            ):
                if not identifier_root_for_target(cda_target_name, target, site):
                    errors.append(f"cda-mapping: {path} -> {target_name} is an II without a fixed/configured root")
    return errors, TargetClaims(claims, configured_targets, configured_target_modes)


def _construction_errors(
    cda: Mapping[str, Any], cda_mapping: Mapping[str, Any],
    site: Mapping[str, Any] | None, claims: TargetClaims,
) -> list[str]:
    errors: list[str] = []
    targets = cda.get("targets", {})
    for target_name, problems in unavoidable_targets_problems(
        cda, claims.presence_only,
    ).items():
        for problem in problems:
            errors.append(
                f"cda-mapping: target {target_name} is not admissible: "
                + cooccurrence_problem_message(problem)
            )
    site_cda = site.get("cda", {}) if isinstance(site, Mapping) else {}
    site_targets = {
        str(name)
        for key in ("values", "fallback_if_active")
        for name in (
            site_cda.get(key, {})
            if isinstance(site_cda, Mapping)
            and isinstance(site_cda.get(key, {}), Mapping)
            else {}
        )
    }
    declared_site_targets = site_requirement_targets(cda, cda_mapping)
    supplied_targets = claims.targets | site_targets | declared_site_targets
    for target_name in sorted(claims.targets | declared_site_targets):
        for required_target in map(
            str, targets.get(target_name, {}).get("non_null_requires", [])
        ):
            if not non_null_requirement_satisfied(
                cda, required_target, supplied_targets
            ):
                errors.append(
                    f"cda-mapping: target {target_name} requires a non-null "
                    f"companion at {required_target}"
                )
    for target_name, paths in sorted(claims.paths.items()):
        covered = covered_shared_claims(cda_mapping).get(target_name, set())
        if len(paths) > 1 and covered != set(paths):
            errors.append(f"cda-mapping: target {target_name} is assigned by multiple model fields without an explicit rule: " + ", ".join(sorted(paths)))
    return errors


def check_config(
    model: Mapping[str, Any], cda: Mapping[str, Any], csv_mapping: Mapping[str, Any],
    cda_mapping: Mapping[str, Any], codes_mapping: Mapping[str, Any] | None = None,
    site: Mapping[str, Any] | None = None,
    *, require_site_configuration: bool = True,
) -> list[str]:
    errors = _mapping_shape_errors(csv_mapping, cda_mapping)
    if errors:
        return errors
    errors.extend(_mapping_identity_errors(model, cda, csv_mapping, cda_mapping))
    target_errors, claims = _target_field_errors(model, cda, cda_mapping, site)
    errors.extend(target_errors)
    errors.extend(_construction_errors(cda, cda_mapping, site, claims))
    errors.extend(input_mapping_errors(model, csv_mapping, codes_mapping))
    if site is not None:
        errors.extend(check_site(site, cda))
        site_cda = site.get("cda", {})
        site_values = {
            str(name): value
            for key in ("values", "fallback_if_active")
            for name, value in (
                site_cda.get(key, {}).items()
                if isinstance(site_cda, Mapping)
                and isinstance(site_cda.get(key, {}), Mapping)
                else []
            )
        }
        if isinstance(site_values, Mapping):
            for problem in datatype_cooccurrence_problems(cda, site_values):
                errors.append(
                    f"site: cda.values[{problem.get('target')!r}] is not admissible: "
                    + cooccurrence_problem_message(problem)
                )
    errors.extend(validate_site_requirements(
        cda, cda_mapping, site,
        require_configured=require_site_configuration,
    ))
    errors.extend(validate_target_defaults(cda, cda_mapping))
    errors.extend(validate_structures(model, cda, cda_mapping))
    errors.extend(validate_narratives(model, cda, cda_mapping))
    errors.extend(
        f"cda-mapping: {problem}"
        for problem in required_construction_gaps(cda, cda_mapping, site)
    )
    return errors


def check_compiled_configuration(bundle: ReviewedBundle) -> list[str]:
    """Check all reviewed inputs when both specification and site are available."""
    errors = verify_compiled_cda(bundle.cda)
    errors.extend(check_config(
        bundle.model, bundle.cda, bundle.csv_mapping, bundle.cda_mapping,
        bundle.codes_mapping, bundle.site,
    ))
    return errors


def verify_compiled_cda(cda: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    document = cda.get("document", [])
    roots = [node for node in document if node.get("kind") == "element"]
    if len(roots) != 1:
        errors.append(f"compiled CDA must contain exactly one document root, found {len(roots)}")
    locations: dict[str, Mapping[str, Any]] = {}
    def walk(nodes: list[Mapping[str, Any]], prefix: tuple[int, ...] = ()) -> None:
        for index, node in enumerate(nodes):
            here = prefix + (index,)
            key = ".".join(map(str, here))
            locations[key] = node
            prohibited = str(node.get("conformance") or "").upper() == "NP"
            if prohibited and (node.get("mandatory") or int(node.get("min") or 0) > 0):
                errors.append(f"compiled CDA node {key} is NP but also required")
            if node.get("kind") == "choice":
                minimum = int(node.get("min") or 0)
                maximum = node.get("max")
                alternatives = list(node.get("children", []))
                if minimum < 0 or (
                    isinstance(maximum, int) and maximum < minimum
                ):
                    errors.append(
                        f"compiled CDA choice {key} has invalid bounds "
                        f"{minimum}..{maximum}"
                    )
                if not alternatives and minimum:
                    errors.append(
                        f"compiled CDA choice {key} requires alternatives but has none"
                    )
                invalid = [
                    str(child.get("kind") or "") for child in alternatives
                    if child.get("kind") not in {"element", "include", "choice"}
                ]
                if invalid:
                    errors.append(
                        f"compiled CDA choice {key} has invalid alternatives: "
                        + ", ".join(invalid)
                    )
            for attr_index, attr in enumerate(node.get("attributes", [])):
                attr_key = ".".join(map(str, here + (100000 + attr_index,)))
                locations[attr_key] = attr
                if attr.get("optional") is False and attr.get("value") is None and not attr.get("targets"):
                    errors.append(f"compiled CDA required attribute {attr_key} has neither fixed value nor target")
            walk(list(node.get("children", [])), here)
    walk(list(document))
    for name, target in cda.get("targets", {}).items():
        target_locations = list(target.get("locations", []))
        for location in target_locations:
            if str(location) not in locations:
                errors.append(f"CDA target {name} references missing location {location}")
        if target.get("prohibited") and target.get("renderable"):
            errors.append(f"CDA target {name} is prohibited but marked renderable")
        if target.get("fixed_text") is not None and target.get("renderable"):
            errors.append(f"CDA target {name} has fixed text but is marked renderable")
        if (
            target.get("kind") == "attribute"
            and target.get("fixed", {}).get("value") is not None
            and target.get("renderable")
            and not target.get("conditional_fixed")
        ):
            errors.append(f"CDA target {name} is a fixed attribute but marked renderable")
        if target.get("renderable") and len(target_locations) != 1:
            errors.append(f"CDA target {name} is renderable but has {len(target_locations)} physical locations")
        if target.get("writable") and not target.get("value_representation"):
            errors.append(f"CDA target {name} is writable without a compiled value representation")
        if target.get("writable") and len(target_locations) != 1:
            errors.append(f"CDA value target {name} has {len(target_locations)} physical locations")
        if target.get("writable") and not target.get("logical_types"):
            errors.append(f"CDA value target {name} has no compiled logical types")
    # Error-level ART-DECOR validation rules must be executable by the built-in
    # validator.  Evaluate them against an empty context only to distinguish
    # supported syntax from unsupported syntax; True/False is irrelevant here.
    dummy_root = ET.Element("{urn:hl7-org:v3}ClinicalDocument")
    dummy_context = ET.SubElement(dummy_root, "{urn:hl7-org:v3}observation")
    for rule in cda.get("validation_rules", []):
        if str(rule.get("role") or "error").casefold() not in {"fatal", "error"}:
            continue
        result = evaluate_assertion(
            str(rule.get("test") or ""), dummy_context, dummy_root, rule.get("lets", {}), rule.get("namespaces", {})
        )
        if result is None:
            errors.append(
                "compiled CDA contains unsupported error-level ART-DECOR "
                f"{rule.get('kind') or 'assert'}: {rule.get('test') or ''}"
            )
    return errors


def _problem(severity: str, path: str, message: str) -> dict[str, str]:
    return {"severity": severity, "path": path, "message": message}


def _occurrence_values(
    record: Mapping[str, Any], path: str, field: Mapping[str, Any],
) -> list[tuple[str, Any, Mapping[str, Any]]]:
    chain = list(field.get("repeat_chain") or ([] if not field.get("repeat") else [field.get("repeat")]))
    if not chain:
        scope = record.get("values", {})
        return [(path, scope.get(path), scope)]
    out: list[tuple[str, Any, Mapping[str, Any]]] = []
    def walk(instances: Mapping[str, Any], depth: int, coords: tuple[int, ...]) -> None:
        rows = instances.get(str(chain[depth]), []) if isinstance(instances, Mapping) else []
        for index, row in enumerate(rows if isinstance(rows, list) else []):
            current = coords + (index,)
            if not isinstance(row, Mapping):
                out.append((path + "".join(f"[{i}]" for i in current), None, {}))
                continue
            if depth == len(chain) - 1:
                scope = row.get("values", {})
                out.append((
                    path + "".join(f"[{i}]" for i in current),
                    scope.get(path), scope,
                ))
            else:
                walk(row.get("instances", {}), depth + 1, current)
    walk(record.get("instances", {}), 0, ())
    return out


def _group_problems(
    record: Mapping[str, Any], model: Mapping[str, Any],
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    groups = model.get("groups", {})
    for group_path, group in groups.items():
        if not group.get("repeating"):
            continue
        ancestors: list[str] = []
        parent = str(group.get("parent") or "")
        seen = {group_path}
        cyclic = False
        while parent:
            if parent in seen:
                problems.append(_problem("error", group_path, _msg('ui.group_cycle')))
                cyclic = True
                break
            seen.add(parent)
            ancestor = groups.get(parent, {})
            if ancestor.get("repeating"):
                ancestors.insert(0, parent)
            parent = str(ancestor.get("parent") or "")

        if cyclic:
            continue

        def check_group(scope: Mapping[str, Any], depth: int, coordinates: str) -> None:
            instances = scope.get("instances", {})
            if depth < len(ancestors):
                for index, row in enumerate(instances.get(ancestors[depth], [])):
                    check_group(row, depth + 1, coordinates + f"[{index}]")
                return
            rows = instances.get(group_path, [])
            if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
                problems.append(_problem("error", group_path + coordinates, _msg('ui.group_occurrences_type')))
                return
            # Non-repeated optional ancestors activate only when their subtree
            # contains data or occurrences in this parent scope.
            parent_path = str(group.get("parent") or "")
            while parent_path and parent_path not in ancestors:
                ancestor = groups.get(parent_path, {})
                if not ancestor.get("min"):
                    prefix = parent_path + "."
                    if not any(str(key).startswith(prefix) and value is not None for key, value in scope.get("values", {}).items()) and not any(str(key).startswith(prefix) and value for key, value in instances.items()):
                        return
                parent_path = str(ancestor.get("parent") or "")
            count = len(rows)
            minimum, maximum = int(group.get("min") or 0), group.get("max")
            if count < minimum:
                problems.append(_problem("error", group_path + coordinates, _msg('ui.group_minimum', count=count, minimum=minimum)))
            if maximum is not None and count > int(maximum):
                problems.append(_problem("error", group_path + coordinates, _msg('ui.group_maximum', count=count, maximum=maximum)))

        check_group(record, 0, "")

    return problems


def _value_problems(
    item_path: str, item: Any, field: Mapping[str, Any],
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if isinstance(item, Mapping) and item.get("nullFlavor"):
        problems.append(_problem("warning", item_path, f"represented as nullFlavor {item['nullFlavor']}"))
        return problems
    numeric_values: list[tuple[str, int | float]] = []
    if str(field.get("type") or "") == "quantity" and isinstance(item, Mapping):
        if "value" in item and set(item) <= {"value", "unit"}:
            value = item.get("value")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric_values.append((item_path, value))
            else:
                problems.append(_problem("error", item_path, "quantity value is not numeric"))
        elif set(item) <= {"low", "high"} and set(item) == {"low", "high"}:
            bounds: dict[str, int | float] = {}
            for label in ("low", "high"):
                bound = item.get(label)
                value = bound.get("value") if isinstance(bound, Mapping) else None
                if (
                    isinstance(bound, Mapping)
                    and set(bound) <= {"value", "unit"}
                    and isinstance(value, (int, float))
                    and not isinstance(value, bool)
                ):
                    bounds[label] = value
                    numeric_values.append((f"{item_path}.{label}", value))
                else:
                    problems.append(_problem(
                        "error", f"{item_path}.{label}",
                        "quantity range bound is not a numeric quantity",
                    ))
            if set(bounds) == {"low", "high"} and bounds["low"] > bounds["high"]:
                problems.append(_problem(
                    "error", item_path, "quantity range low exceeds high",
                ))
        else:
            problems.append(_problem(
                "error", item_path,
                "quantity must contain value, or low and high",
            ))
    elif isinstance(item, (int, float)) and not isinstance(item, bool):
        numeric_values.append((item_path, item))
    for numeric_path, numeric in numeric_values:
        if field.get("min_value") is not None and numeric < field["min_value"]:
            problems.append(_problem("error", numeric_path, f"{numeric} is below minimum {field['min_value']}"))
        if field.get("max_value") is not None and numeric > field["max_value"]:
            problems.append(_problem("error", numeric_path, f"{numeric} is above maximum {field['max_value']}"))
    if isinstance(item, str):
        if field.get("min_length") is not None and len(item) < field["min_length"]:
            problems.append(_problem("error", item_path, "value is shorter than minimum length"))
        if field.get("max_length") is not None and len(item) > field["max_length"]:
            problems.append(_problem("error", item_path, "value is longer than maximum length"))
    return problems


def validate_record(record: Mapping[str, Any], model: Mapping[str, Any]) -> list[dict[str, str]]:
    problems = list(record.get("problems", []))
    problems.extend(_group_problems(record, model))
    for path, field in model.get("fields", {}).items():
        occurrences = _occurrence_values(record, path, field)
        if not occurrences and field.get("required") and not field.get("repeat_chain"):
            problems.append(_problem("error", path, "required field is absent after normalization"))
            continue
        check_values: list[tuple[str, Any]] = []
        for item_path, item, scope in occurrences:
            if item is None:
                if field_required_in_scope(path, field, scope, model):
                    problems.append(_problem("error", item_path, "required field is absent after normalization"))
                continue
            check_values.append((item_path, item))
        maximum = field.get("max")
        if maximum is not None and not field.get("repeat_chain") and len(check_values) > int(maximum):
            problems.append(_problem("error", path, f"{len(check_values)} values exceed maximum {maximum}"))
        for item_path, item in check_values:
            problems.extend(_value_problems(item_path, item, field))
    return problems

def validate_records(records: list[NormalizedRecord], model: Mapping[str, Any]) -> dict[str, int]:
    counts = {"records": len(records), "errors": 0, "warnings": 0}
    for record in records:
        problems = validate_record(record, model)
        record["problems"] = problems
        counts["errors"] += sum(problem["severity"] == "error" for problem in problems)
        counts["warnings"] += sum(problem["severity"] == "warning" for problem in problems)
    return counts


def _present_occurrences(
    value: Any, prefix: tuple[int, ...] = (), *, null_flavor_exempt: bool = False,
) -> list[tuple[int, ...]]:
    if isinstance(value, list):
        return [
            occurrence
            for index, item in enumerate(value)
            for occurrence in _present_occurrences(
                item, prefix + (index,), null_flavor_exempt=null_flavor_exempt
            )
        ]
    if (
        null_flavor_exempt
        and isinstance(value, Mapping)
        and value.get("nullFlavor")
    ):
        return []
    return [prefix] if present(value) else []


def non_null_requirement_problems(
    cda: Mapping[str, Any], assignments: Mapping[str, Any],
) -> list[str]:
    """Validate compound-datatype companion values for each occurrence."""
    targets = cda.get("targets", {})
    supplied = set(assignments)
    problems: list[str] = []
    for name, value in assignments.items():
        target = targets.get(name, {})
        for required in map(str, target.get("non_null_requires", [])):
            owners = {
                str(owner) for owner in target.get(
                    "non_null_requirement_owners", {}
                ).get(required, [])
            }
            dependent_occurrences = _present_occurrences(
                value, null_flavor_exempt=name in owners
            )
            if non_null_requirement_satisfied(cda, required, supplied):
                required_target = targets.get(required, {})
                required_locations = list(required_target.get("locations", []))
                if len(required_locations) != 1:
                    companion_values: list[Any] = []
                else:
                    required_location = str(required_locations[0])
                    companion_values = [
                        other_value
                        for other_name, other_value in assignments.items()
                        if any(
                            location == required_location
                            or location.startswith(required_location + ".")
                            for location in map(
                                str, targets.get(other_name, {}).get("locations", [])
                            )
                        )
                    ]
                # A required template child needs no assignment; it is emitted
                # for every active parent occurrence.
                if (
                    required_target.get("mandatory")
                    or int(required_target.get("min") or 0) >= 1
                ):
                    continue
                missing = [
                    occurrence
                    for occurrence in dependent_occurrences
                    if not any(
                        present(value_at(companion, occurrence))
                        for companion in companion_values
                    )
                ]
            else:
                missing = dependent_occurrences
            for occurrence in missing:
                where = (
                    " at occurrence " + ".".join(map(str, occurrence))
                    if occurrence else ""
                )
                problems.append(
                    f"CDA target {name!r} has a non-null value{where} without "
                    f"required companion {required!r}"
                )
    return problems


def validate_render_evidence(
    xml: ET.Element, cda: Mapping[str, Any], evidence: Mapping[str, Any],
) -> tuple[list[str], list[str]]:
    """Apply compiled CDA checks to actual assignments and XML from a test run."""
    from .assertions import validate_contexts
    from ..cda.tree import document_index

    assignments = evidence.get("assignments")
    defaults = evidence.get("defaults")
    raw_contexts = evidence.get("contexts")
    if not isinstance(assignments, Mapping) or not isinstance(defaults, Mapping) or not isinstance(raw_contexts, list):
        raise ValueError(_msg("ui.validation_report_invalid"))
    errors = non_null_requirement_problems(cda, assignments)
    errors.extend(
        f"{problem.get('target')}: {cooccurrence_problem_message(problem)}"
        for problem in datatype_cooccurrence_problems(cda, {**defaults, **assignments})
    )
    nodes, _ = document_index(cda)
    elements = list(xml.iter())
    contexts: list[tuple[ET.Element, list[Mapping[str, Any]], Mapping[str, str]]] = []
    for context in raw_contexts:
        if not isinstance(context, Mapping):
            raise ValueError(_msg("ui.validation_report_invalid"))
        element_index = context.get("element")
        if type(element_index) is not int or not 0 <= element_index < len(elements):
            raise ValueError(_msg("ui.validation_report_invalid"))
        location = context.get("location")
        if not isinstance(location, list) or not all(type(index) is int for index in location):
            raise ValueError(_msg("ui.validation_report_invalid"))
        node = nodes.get(tuple(location))
        if not node or not node.get("validation_rules"):
            raise ValueError(_msg("ui.validation_report_invalid"))
        contexts.append((elements[element_index], node["validation_rules"], dict(node.get("lets", {}))))
    assertion_errors, warnings = validate_contexts(xml, contexts)
    return errors + assertion_errors, warnings
