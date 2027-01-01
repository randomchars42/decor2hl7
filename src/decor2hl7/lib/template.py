"""Data-only execution plans shared by the specification compiler and runtime reader."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence
from .tree import Location
from enum import Enum


@dataclass(frozen=True)
class FieldRule:
    """One already-resolved scalar assignment; no record data."""

    name: str
    target: Mapping[str, Any]
    transform: Mapping[str, Any] | None
    mode: str
    active_if: str
    repeat_positions: list[int] | None
    target_depth: int
    problem: str | None = None


@dataclass(frozen=True)
class FieldBinding:
    path: str
    field: Mapping[str, Any]
    rules: tuple[FieldRule, ...]


@dataclass(frozen=True)
class StructureSource:
    path: str
    field: Mapping[str, Any]
    transform: Mapping[str, Any] | None


@dataclass(frozen=True)
class StructureBinding:
    kind: str
    rule_id: str
    rule: Mapping[str, Any]
    target_name: str
    sources: tuple[StructureSource, ...]
    branch_constants: tuple[Mapping[str, Any], ...] = ()
    repeat_depth: int = 0


@dataclass(frozen=True)
class BindingPlan:
    """In-memory preparation of an admitted mapping, reused for all records.

    Model and mapping references are read-only for the lifetime of the plan.
    The canonical template is read into these ephemeral indexes.
    """

    fields: tuple[FieldBinding, ...]
    structures: tuple[StructureBinding, ...]
    targets: Mapping[str, Any]
    target_defaults: Mapping[str, Any]
    required_null_flavor: str
    site_requirements: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PreparedNode:
    """Static renderer metadata for one physical location in the compiled tree."""

    ordered_children: tuple[tuple[int, Mapping[str, Any]], ...]
    subtree_targets: frozenset[str]
    qname: str
    identity: str
    attribute_qnames: tuple[str, ...]
    fixed_attributes: tuple[tuple[str, str], ...]
    representation_target: Mapping[str, Any] | None
    represented_attributes: frozenset[str]
    fixed_code: Mapping[str, Any] | None
    assertion_context: bool


@dataclass(frozen=True)
class TreePlan:
    """Execution particles and their indexes, without owner-model metadata."""

    document: Sequence[Mapping[str, Any]]
    targets: Mapping[str, Any]
    domains: Mapping[str, Any]
    nodes: Mapping[Location, PreparedNode]
    target_locations: Mapping[str, tuple[Location, ...]]
    repeat_sources: Mapping[Location, tuple[tuple[str, int | None], ...]]
    namespaces: tuple[tuple[str, str], ...]
    system_targets: tuple[tuple[str, str], ...]
    physical_roles: tuple[tuple[Location, str, Mapping[str, Any]], ...]
    companions: tuple[tuple[tuple[str, ...], tuple[tuple[str, bool], ...]], ...]
    replacement_following_names: frozenset[str] | None


@dataclass(frozen=True)
class NarrativeSection:
    narrative_target: str
    title_target: str
    label: str
    title: str
    depth: int


@dataclass(frozen=True)
class NarrativeSource:
    source: str
    field: Mapping[str, Any]
    label: str
    section_id: int
    target_name: str
    source_depth: int
    section_indices: tuple[int | None, ...] | None
    used_indices: frozenset[int]
    local_repeat_chain: tuple[str, ...]
    transform: Mapping[str, Any] | None = None
    presence: bool = False
    coalesce: str | None = None
    paragraph: bool = False
    activate: bool = False


@dataclass(frozen=True)
class NarrativeLink:
    source_name: str
    reference_name: str
    section_name: str
    occurrence_depth: int
    section_depth: int
    owner_targets: frozenset[str]
    label: str


@dataclass(frozen=True)
class NarrativePlan:
    """Static narrative presentation rules over read-only configuration."""

    sections: tuple[NarrativeSection, ...]
    activation_targets: Mapping[str, tuple[int, int]]
    sources: tuple[NarrativeSource, ...]
    coalesces: Mapping[str, tuple[str, tuple[StructureSource, ...]]]
    links: tuple[NarrativeLink, ...]


@dataclass(frozen=True)
class PreparedTemplate:
    bindings: BindingPlan
    tree: TreePlan
    narratives: NarrativePlan


class ValueRepresentationKind(str, Enum):
    ELEMENT_TEXT = "element_text"
    ATTRIBUTE = "attribute"
    XML_ATTRIBUTE = "xml_attribute"
    IDENTIFIER = "identifier"
    TIMESTAMP = "timestamp"
    QUANTITY = "quantity"
    CODED = "coded"
    BOOLEAN = "boolean"
