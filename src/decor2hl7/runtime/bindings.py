"""Execute prepared CDA bindings against one normalized record."""

from __future__ import annotations

from ..lib.occurrences import present as _present, value_at as _value_at_occurrence
from typing import Any, Mapping
from ..lib.records import field_value
from ..lib.values import identifier_root_for_target
from ..lib.template import ValueRepresentationKind
from ..lib.transforms import OMIT, REVIEWED_CODED_MAP_MARKER, apply_transform
from ..lib.template import BindingPlan


FALLBACK_IF_ACTIVE_MARKER = "__fallback_if_active__"
_EACH_ACTIVE_OCCURRENCE_MARKER = "__each_active_occurrence__"


class _CodedOriginalTextAuthorization:
    """In-memory capability for an explicitly reviewed coded composition."""


_CODED_ORIGINAL_TEXT_AUTHORIZATION = _CodedOriginalTextAuthorization()
_CODED_ORIGINAL_TEXT_MARKER = "__decor2hl7_coded_original_text__"


def fallback_if_active_value(
    value: Any, *, each_active_occurrence: bool = False,
) -> dict[str, Any]:
    """Mark a fallback that must not activate an optional CDA branch."""
    fallback = {FALLBACK_IF_ACTIVE_MARKER: value}
    if each_active_occurrence and not isinstance(value, list):
        fallback[_EACH_ACTIVE_OCCURRENCE_MARKER] = True
    return fallback


def is_fallback_if_active(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and FALLBACK_IF_ACTIVE_MARKER in value
    )


def assigned_value_at(value: Any, occurrence: tuple[int, ...]) -> Any:
    """Resolve a value for an occurrence already selected by the renderer."""
    if is_fallback_if_active(value):
        configured = value[FALLBACK_IF_ACTIVE_MARKER]
        if value.get(_EACH_ACTIVE_OCCURRENCE_MARKER) is True:
            return configured
        value = configured
    return _value_at_occurrence(value, occurrence)


def authorizes_coded_original_text(value: Any) -> bool:
    """Return whether a runtime-composed coded value authorizes originalText.

    The identity-only marker cannot be supplied through JSON input or site
    configuration.  It is used for an owner-reviewed representation such as
    an uncoded medication name carried by ``code nullFlavor=\"NA\"``.
    """
    return (
        isinstance(value, Mapping)
        and value.get(_CODED_ORIGINAL_TEXT_MARKER)
        is _CODED_ORIGINAL_TEXT_AUTHORIZATION
    )


def _authorize_coded_original_text(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **dict(value),
        _CODED_ORIGINAL_TEXT_MARKER: _CODED_ORIGINAL_TEXT_AUTHORIZATION,
    }


def assignment_evidence(value: Any) -> Any:
    """Export diagnostic values without serializing an in-memory authorization."""
    if isinstance(value, Mapping):
        return {
            key: assignment_evidence(item)
            for key, item in value.items() if key not in (_CODED_ORIGINAL_TEXT_MARKER, REVIEWED_CODED_MAP_MARKER)
        }
    if isinstance(value, list):
        return [assignment_evidence(item) for item in value]
    return value


def _prepare_identifier(
    name: str, target: Mapping[str, Any], value: Any, site: Mapping[str, Any]
) -> Any:
    representation = target.get("value_representation", {})
    if (
        not isinstance(representation, Mapping)
        or representation.get("kind") != ValueRepresentationKind.IDENTIFIER.value
    ):
        return value
    root = identifier_root_for_target(name, target, site)
    if root is None:
        raise ValueError(f"CDA identifier target {name!r} has no fixed/configured root")

    def one(item: Any) -> Any:
        if item is None or (isinstance(item, Mapping) and item.get("nullFlavor")):
            return item
        if isinstance(item, Mapping):
            result = dict(item)
            result.setdefault("root", root)
            return result
        return {"root": root, "extension": str(item)}

    return [one(item) for item in value] if isinstance(value, list) else one(value)


def _quantity_range_projections(value: Any) -> tuple[Any, Any, Any, bool]:
    """Project mixed scalar/range occurrence trees onto compiled CDA slots."""
    if isinstance(value, list):
        projected = [_quantity_range_projections(item) for item in value]
        return (
            [item[0] for item in projected],
            [item[1] for item in projected],
            [item[2] for item in projected],
            any(item[3] for item in projected),
        )
    if isinstance(value, Mapping) and ("low" in value or "high" in value):
        return None, value.get("low"), value.get("high"), True
    return value, None, None, False


def _expand_quantity_range_assignments(
    assignments: dict[str, Any],
    targets: Mapping[str, Any],
    problems: list[str],
) -> None:
    """Route target-neutral ranges through compiler-selected bound targets."""
    for name, value in list(assignments.items()):
        scalar, low, high, contains_range = _quantity_range_projections(value)
        if not contains_range:
            continue
        target = targets.get(name, {})
        representation = target.get("value_representation", {})
        range_targets = (
            representation.get("range_targets", {})
            if isinstance(representation, Mapping) else {}
        )
        if not isinstance(range_targets, Mapping) or set(range_targets) != {
            "low", "high",
        }:
            assignments.pop(name, None)
            problems.append(
                f"CDA target {name!r} has no compiled low/high quantity targets"
            )
            continue
        assignments.pop(name, None)
        _assign(assignments, name, scalar)
        _assign(assignments, str(range_targets["low"]), low)
        _assign(assignments, str(range_targets["high"]), high)


def _align_for_each_value(
    value: Any, positions: list[int], target_depth: int
) -> Any:
    """Insert singleton CDA containers around source-shaped repeated values."""
    bound = set(positions)

    def align(current: Any, target_index: int) -> Any:
        if target_index >= target_depth:
            return current
        if target_index in bound:
            items = current if isinstance(current, list) else [current]
            return [align(item, target_index + 1) for item in items]
        return [align(current, target_index + 1)]

    return align(value, 0)


def _assign(assignments: dict[str, Any], name: str, value: Any) -> None:
    if not _present(value):
        return
    if name in assignments and assignments[name] != value:
        raise ValueError(
            f"multiple model fields assign CDA target {name!r}; "
            "configure an explicit structural rule"
        )
    assignments[name] = value


def _fallback(primary: Any, fallback: Any) -> Any:
    """Fill absent leaves without replacing values in sibling occurrences."""
    if isinstance(primary, list) or isinstance(fallback, list):
        primary_items = primary if isinstance(primary, list) else [primary]
        fallback_items = fallback if isinstance(fallback, list) else [fallback]
        count = max(len(primary_items), len(fallback_items))
        return [
            _fallback(
                primary_items[index] if index < len(primary_items) else None,
                fallback_items[index] if index < len(fallback_items) else None,
            )
            for index in range(count)
        ]
    return primary if _present(primary) else fallback


def _distribute_branch_values(
    values: list[tuple[Any, Mapping[str, Any]]], depth: int
) -> tuple[Any, dict[str, Any]]:
    """Add one branch occurrence below ``depth`` existing source repeats."""
    if depth == 0:
        active = [(value, constants) for value, constants in values if _present(value)]
        active_payload = [value for value, _ in active]
        constant_names = {
            str(name) for _, constants in active for name in constants
        }
        constants_out = {
            name: [constants.get(name) for _, constants in active]
            for name in sorted(constant_names)
        }
        return active_payload, constants_out

    count = max(
        (len(value) if isinstance(value, list) else (1 if _present(value) else 0))
        for value, _ in values
    ) if values else 0
    nested_payload: list[Any] = []
    constants_by_name: dict[str, list[Any]] = {}
    for index in range(count):
        nested: list[tuple[Any, Mapping[str, Any]]] = []
        for value, constants in values:
            if isinstance(value, list):
                child = value[index] if index < len(value) else None
            else:
                child = value if index == 0 else None
            nested.append((child, constants))
        child_payload, child_constants = _distribute_branch_values(
            nested, depth - 1
        )
        nested_payload.append(child_payload)
        for name in set(constants_by_name) | set(child_constants):
            constants_by_name.setdefault(name, []).append(child_constants.get(name))
    return nested_payload, constants_by_name


def _discriminator_identity(value: Any) -> tuple[str, ...]:
    if isinstance(value, Mapping):
        code = str(value.get("code") or "")
        system = str(value.get("codeSystem") or value.get("code_system") or "")
        if code and system:
            return ("code", code, system)
        flavor = str(value.get("nullFlavor") or value.get("null_flavor") or "")
        if flavor:
            return ("nullFlavor", flavor, str(value.get("raw") or ""))
    return ("value", repr(value))


def _present_items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [value] if _present(value) else []


def _merge_discriminator_occurrences(
    existing_discriminator: Any,
    existing_payload: Any,
    generated_discriminator: Any,
    generated_payload: Any,
    depth: int,
    label: str,
) -> tuple[Any, Any]:
    """Merge generated occurrences with an equal explicit discriminator.

    At ``depth`` zero, generated values contain the one occurrence level added
    by ``repeat_by_discriminator`` while an explicit discriminator may still be
    scalar.  Higher source repeat levels are traversed positionally first.
    """
    if depth > 0:
        existing_items = _present_items(existing_discriminator)
        existing_payload_items = _present_items(existing_payload)
        generated_items = _present_items(generated_discriminator)
        generated_payload_items = _present_items(generated_payload)
        count = max(len(existing_items), len(generated_items))
        discriminators: list[Any] = []
        payloads: list[Any] = []
        for index in range(count):
            payload, discriminator = _merge_discriminator_occurrences(
                existing_items[index] if index < len(existing_items) else None,
                (
                    existing_payload_items[index]
                    if index < len(existing_payload_items) else None
                ),
                generated_items[index] if index < len(generated_items) else None,
                (
                    generated_payload_items[index]
                    if index < len(generated_payload_items) else None
                ),
                depth - 1,
                f"{label}[{index}]",
            )
            payloads.append(payload)
            discriminators.append(discriminator)
        return payloads, discriminators

    explicit = _present_items(existing_discriminator)
    explicit_payload = _present_items(existing_payload)
    generated = _present_items(generated_discriminator)
    generated_values = _present_items(generated_payload)
    discriminators = list(explicit)
    payloads = [
        explicit_payload[index] if index < len(explicit_payload) else None
        for index in range(len(discriminators))
    ]
    positions = {
        _discriminator_identity(value): index
        for index, value in enumerate(discriminators)
    }
    for index, discriminator in enumerate(generated):
        if not _present(discriminator):
            continue
        payload = generated_values[index] if index < len(generated_values) else None
        identity = _discriminator_identity(discriminator)
        position = positions.get(identity)
        if position is None:
            positions[identity] = len(discriminators)
            discriminators.append(discriminator)
            payloads.append(payload)
            continue
        if (
            _present(payloads[position])
            and _present(payload)
            and payloads[position] != payload
        ):
            raise ValueError(
                f"repeat_by_discriminator rule {label!r} received conflicting "
                f"values for discriminator {identity!r}"
            )
        if _present(payload):
            payloads[position] = payload
    return payloads, discriminators


def _comparable_wording(value: Any) -> str:
    transformed = apply_transform(value, {"type": "narrative"})
    return "" if transformed is OMIT else str(transformed).strip()


def _coalesce(
    values: list[Any], policy: str, label: str,
    problems: list[str] | None = None,
) -> Any:
    if any(isinstance(value, list) for value in values if value is not None):
        count = max(len(value) if isinstance(value, list) else 1 for value in values if value is not None)
        return [
            _coalesce(
                [
                    value[index] if isinstance(value, list) and index < len(value)
                    else value if not isinstance(value, list) and index == 0
                    else None
                    for value in values
                ],
                policy,
                f"{label}[{index}]",
                problems,
            )
            for index in range(count)
        ]
    present = [value for value in values if _present(value)]
    if not present:
        return None
    if policy == "equal_or_error":
        if any(value != present[0] for value in present[1:]):
            raise ValueError(f"coalesce rule {label!r} received differing values: {present!r}")
        return present[0]
    if policy == "prefer_first":
        return present[0]
    if policy == "prefer_first_warn_if_different":
        comparable = [_comparable_wording(value) for value in present]
        if any(value != comparable[0] for value in comparable[1:]):
            if problems is not None:
                problems.append(
                    f"coalesce rule {label!r} received differing values "
                    f"{comparable!r}; used the first source"
                )
        return present[0]
    if policy == "earliest":
        return min(present)
    if policy == "latest":
        return max(present)
    raise ValueError(f"coalesce rule {label!r} has unknown policy {policy!r}")


def _concatenate(values: list[Any], separator: str) -> Any:
    if any(isinstance(value, list) for value in values if value is not None):
        count = max(
            len(value) if isinstance(value, list) else 1
            for value in values if value is not None
        )
        return [
            _concatenate([
                value[index]
                if isinstance(value, list) and index < len(value)
                else value if not isinstance(value, list) and index == 0
                else None
                for value in values
            ], separator)
            for index in range(count)
        ]
    present = [str(value) for value in values if _present(value)]
    return separator.join(present) if present else None


def _compose_coded_value(
    code: Any,
    display_name: Any,
    *,
    null_flavor: str,
) -> Any:
    """Compose a coded datatype from occurrence-aligned code and name values."""
    if isinstance(code, list) or isinstance(display_name, list):
        count = max(
            len(value) if isinstance(value, list) else 1
            for value in (code, display_name)
            if value is not None
        )
        return [
            _compose_coded_value(
                (
                    code[index]
                    if isinstance(code, list) and index < len(code)
                    else code if not isinstance(code, list) and index == 0
                    else None
                ),
                (
                    display_name[index]
                    if isinstance(display_name, list)
                    and index < len(display_name)
                    else (
                        display_name
                        if not isinstance(display_name, list) and index == 0
                        else None
                    )
                ),
                null_flavor=null_flavor,
            )
            for index in range(count)
        ]

    wording = _comparable_wording(display_name)
    if _present(code):
        if not isinstance(code, Mapping):
            raise ValueError(
                "compose_coded requires its code source transform to produce "
                "a coded object"
            )
        result = dict(code)
        if wording:
            result["displayName"] = wording
            result["raw"] = wording
        return result
    if not wording:
        return None
    return _authorize_coded_original_text({
        "nullFlavor": null_flavor,
        "raw": wording,
    })


def execute_bindings(
    record: Mapping[str, Any],
    plan: BindingPlan,
    site: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Apply prepared bindings to one record without resolving mapping targets."""
    targets = plan.targets
    assignments: dict[str, Any] = {}
    fallback_assignments: list[tuple[str, Any]] = []
    active_fallback_assignments: list[tuple[str, Any]] = []
    conditional_assignments: list[tuple[str, Any, str]] = []
    problems: list[str] = []
    for binding in plan.fields:
        value = field_value(record, binding.path, binding.field)
        if not _present(value):
            continue
        for rule in binding.rules:
            if rule.problem:
                problems.append(rule.problem)
                continue
            name = rule.name
            if rule.mode == "presence":
                if bool(value):
                    _assign(assignments, name, {"__presence__": True})
                continue
            transformed = apply_transform(value, rule.transform)
            prepared = _prepare_identifier(name, rule.target, transformed, site)
            if rule.repeat_positions:
                prepared = _align_for_each_value(
                    prepared, rule.repeat_positions, rule.target_depth,
                )
            if rule.mode == "fallback":
                fallback_assignments.append((name, prepared))
            elif rule.mode == "fallback_if_active":
                active_fallback_assignments.append((name, prepared))
            elif rule.mode == "if_active":
                conditional_assignments.append((name, prepared, rule.active_if))
            else:
                _assign(assignments, name, prepared)

    for binding_structure in plan.structures:
        kind = binding_structure.kind
        rule_id = binding_structure.rule_id
        structure = binding_structure.rule
        target_name = binding_structure.target_name
        if kind in {"coalesce", "concatenate"}:
            collected_values: list[Any] = []
            for source in binding_structure.sources:
                transformed = apply_transform(
                    field_value(record, source.path, source.field), source.transform,
                )
                collected_values.append(
                    None if transformed is OMIT else transformed
                )
            if kind == "coalesce":
                value = _coalesce(
                    collected_values,
                    str(structure.get("policy") or "equal_or_error"),
                    rule_id,
                    problems,
                )
            else:
                value = _concatenate(
                    collected_values, str(structure.get("separator") or "; ")
                )
            value = apply_transform(value, structure.get("transform"))
            target = targets.get(target_name, {})
            _assign(assignments, target_name, _prepare_identifier(target_name, target, value, site))
            continue
        if kind == "compose_coded":
            role_values: dict[str, Any] = {}
            for role, source in zip(("code", "display_name"), binding_structure.sources):
                transformed = apply_transform(
                    field_value(record, source.path, source.field), source.transform,
                )
                role_values[role] = (
                    None if transformed is OMIT else transformed
                )
            target = targets.get(target_name, {})
            value = _compose_coded_value(
                role_values["code"],
                role_values["display_name"],
                null_flavor=str(structure.get("null_flavor") or "NA"),
            )
            _assign(
                assignments,
                target_name,
                _prepare_identifier(target_name, target, value, site),
            )
            continue
        if kind == "repeat_by_discriminator":
            branch_values: list[tuple[Any, Mapping[str, Any]]] = []
            for source, branch_constant in zip(
                binding_structure.sources, binding_structure.branch_constants,
            ):
                value = apply_transform(
                    field_value(record, source.path, source.field), source.transform,
                )
                branch_values.append((value, branch_constant))
            payload, constants = _distribute_branch_values(
                branch_values, binding_structure.repeat_depth,
            )
            if not _present(payload):
                continue
            if structure.get("coalesce_existing_discriminator"):
                discriminator = structure.get("discriminator", {})
                discriminator_name = str(
                    discriminator.get("target") or ""
                ) if isinstance(discriminator, Mapping) else ""
                if set(constants) != {discriminator_name}:
                    raise ValueError(
                        f"repeat_by_discriminator rule {rule_id!r} can coalesce "
                        "only its one discriminator constant"
                    )
                if _present(constants.get(discriminator_name)):
                    existing_discriminator = assignments.pop(
                        discriminator_name, None
                    )
                    existing_payload = assignments.pop(target_name, None)
                    payload, constants[discriminator_name] = (
                        _merge_discriminator_occurrences(
                            existing_discriminator,
                            existing_payload,
                            constants[discriminator_name],
                            payload,
                            binding_structure.repeat_depth,
                            rule_id,
                        )
                    )
            target = targets.get(target_name, {})
            _assign(assignments, target_name, _prepare_identifier(target_name, target, payload, site))
            for name, value in constants.items():
                constant_target = targets.get(name, {})
                _assign(assignments, name, _prepare_identifier(name, constant_target, value, site))
            continue
        problems.append(f"unknown structural binding type {kind!r} in {rule_id!r}")
    for name, value in fallback_assignments:
        assignments[name] = _fallback(assignments.get(name), value)
    for name, value in active_fallback_assignments:
        if not _present(assignments.get(name)) and _present(value):
            assignments[name] = fallback_if_active_value(value)
    for name, value, active_if in conditional_assignments:
        guard = assignments.get(active_if)
        if (
            _present(guard)
            and not is_fallback_if_active(guard)
            and _present(value)
        ):
            _assign(assignments, name, value)
    _expand_quantity_range_assignments(assignments, targets, problems)
    return assignments, problems
