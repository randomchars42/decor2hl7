"""Run compiled CDA validation with pinned XSD and Schematron assets."""

from __future__ import annotations

import base64
import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

from ..lib.io import sha256_file
from ..i18n import localized, message as _msg
from ..lib.io import write_json
from .compile.core import CORE_REVISION


SVRL = "{http://purl.oclc.org/dsdl/svrl}"
SCHEMATRON = "{http://purl.oclc.org/dsdl/schematron}"
HL7_NAMESPACE = "urn:hl7-org:v3"
SDTC_NAMESPACE = "urn:hl7-org:sdtc"
XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"
XML_NAMESPACE = "http://www.w3.org/XML/1998/namespace"


@dataclass(frozen=True)
class PackageArchive:
    key: str
    filename: str
    url: str
    sha256: str
    version: str
    license: str
    project: str


DECOR_CORE = PackageArchive(
    key="validation-package:DECOR-core@2.2.28",
    filename="DECOR-core-2.2.28.xar",
    url=(
        "https://repository.art-decor.org/exist/apps/stable3/public/"
        "DECOR-core-2.2.28.xar"
    ),
    sha256="14bda739197800f754dff57a6242aa780c01004e58af0d33fc85de72888f9110",
    version="2.2.28",
    license="GNU-LGPL",
    project="ART-DECOR/DECOR-core",
)

CDA_CORE = PackageArchive(
    key=f"validation-package:CDA-core-2.0@{CORE_REVISION}",
    filename=f"CDA-core-2.0-{CORE_REVISION}.tar.gz",
    url=f"https://github.com/HL7/CDA-core-2.0/archive/{CORE_REVISION}.tar.gz",
    sha256="cad63f59b3247b73b3ddc8caa4105080fb3a23c164a73a5dc000946d5be34ad4",
    version=CORE_REVISION,
    license="HL7 CDA R2 schema license",
    project="HL7/CDA-core-2.0",
)

SAXON_HE = PackageArchive(
    key="validation-tool:Saxon-HE@12.5",
    filename="Saxon-HE-12.5.jar",
    url=(
        "https://repo1.maven.org/maven2/net/sf/saxon/Saxon-HE/12.5/"
        "Saxon-HE-12.5.jar"
    ),
    sha256="98c3a91e6e5aaf9b3e2b37601e04b214a6e67098493cdd8232fcb705fddcb674",
    version="12.5",
    license="MPL-2.0",
    project="Saxonica/Saxon-HE",
)

XMLRESOLVER = PackageArchive(
    key="validation-tool:xmlresolver@5.2.2",
    filename="xmlresolver-5.2.2.jar",
    url=(
        "https://repo1.maven.org/maven2/org/xmlresolver/xmlresolver/5.2.2/"
        "xmlresolver-5.2.2.jar"
    ),
    sha256="efc92bd7ed32b3e57095e0b3e872051ccfbbdcc980831ef33e89e38161a85222",
    version="5.2.2",
    license="Apache-2.0",
    project="xmlresolver/xmlresolver",
)

VALIDATION_ARCHIVES = (DECOR_CORE, CDA_CORE, SAXON_HE, XMLRESOLVER)


def package_archive_path(release_dir: Path, package: PackageArchive) -> Path:
    category = "tools" if package.key.startswith("validation-tool:") else "packages"
    return release_dir / "validation" / category / package.filename


def decor_core_dir(release_dir: Path) -> Path:
    return release_dir / "validation" / "decor-core" / DECOR_CORE.version


def cda_core_dir(release_dir: Path) -> Path:
    return release_dir / "validation" / "cda-core" / CDA_CORE.version


def cda_schema_path(release_dir: Path, *, sdtc: bool = True) -> Path:
    relative = (
        "schema/extensions/SDTC/infrastructure/cda/CDA_SDTC.xsd"
        if sdtc else "schema/normative/infrastructure/cda/CDA.xsd"
    )
    return cda_core_dir(release_dir) / relative


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (
        "\\" in name
        or path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError(f"unsafe validation-package member: {name}")
    return path


def validation_package_problems(release_dir: Path) -> list[str]:
    problems: list[str] = []
    for package in VALIDATION_ARCHIVES:
        path = package_archive_path(release_dir, package)
        if not path.is_file():
            problems.append(f"missing {path.relative_to(release_dir)}")
        elif sha256_file(path) != package.sha256:
            problems.append(f"checksum mismatch for {path.relative_to(release_dir)}")
    lock_path = release_dir / "validation" / "package-lock.json"
    if not lock_path.is_file():
        problems.append("missing validation/package-lock.json")
        return problems
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        problems.append(f"invalid validation/package-lock.json: {error}")
        return problems
    if not isinstance(lock, Mapping):
        problems.append("invalid validation/package-lock.json: root must be an object")
        return problems
    package_rows = lock.get("packages", [])
    if not isinstance(package_rows, list):
        package_rows = []
        problems.append("package lock packages must be a list")
    locked_packages = {
        str(item.get("key")): item
        for item in package_rows
        if isinstance(item, Mapping)
    }
    for package in VALIDATION_ARCHIVES:
        item = locked_packages.get(package.key, {})
        if any(
            item.get(field) != expected
            for field, expected in (
                ("version", package.version),
                ("url", package.url),
                ("sha256", package.sha256),
                ("license", package.license),
                ("project", package.project),
            )
        ):
            problems.append(f"package lock does not match pinned {package.key}")
    extracted = lock.get("extracted", {})
    if not isinstance(extracted, Mapping):
        extracted = {}
        problems.append("package lock extracted files must be an object")
    for group, base in (
        ("decor_core", decor_core_dir(release_dir)),
        ("cda_core", cda_core_dir(release_dir)),
    ):
        rows = extracted.get(group, {})
        if not isinstance(rows, Mapping) or not rows:
            problems.append(f"package lock has no {group} extracted files")
            continue
        for relative, expected in rows.items():
            try:
                locked_path = _safe_member(str(relative))
            except ValueError as error:
                problems.append(str(error))
                continue
            path = base.joinpath(*locked_path.parts)
            if not path.is_file():
                problems.append(f"missing extracted {group} file {relative}")
            elif sha256_file(path) != expected:
                problems.append(f"checksum mismatch for extracted {group} file {relative}")
    return problems


def validation_packages_available(release_dir: Path) -> bool:
    return not validation_package_problems(release_dir)


def _saxon_command(release_dir: Path) -> list[str]:
    java = shutil.which("java")
    if java is None:
        raise ValueError("Java is required for the pinned Saxon validation backend")
    classpath = os.pathsep.join(
        str(package_archive_path(release_dir, package))
        for package in (SAXON_HE, XMLRESOLVER)
    )
    return [java, "-cp", classpath, "net.sf.saxon.Transform"]


def _run_xslt(
    release_dir: Path,
    source: Path,
    stylesheet: Path,
    output: Path,
    *,
    parameters: Mapping[str, str] | None = None,
    timeout: int = 300,
) -> str:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        *_saxon_command(release_dir),
        f"-s:{source.resolve()}",
        f"-xsl:{stylesheet.resolve()}",
        f"-o:{output.resolve()}",
        *[f"{key}={value}" for key, value in (parameters or {}).items()],
    ]
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.returncode:
        detail = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        raise ValueError(f"Saxon validation transform failed: {detail}")
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())


def _svrl_diagnostics(path: Path, *, phase: str, document: Path) -> list[dict[str, Any]]:
    root = ET.parse(path).getroot()
    diagnostics: list[dict[str, Any]] = []
    for kind in ("failed-assert", "successful-report"):
        for node in root.findall(f".//{SVRL}{kind}"):
            role = str(node.get("role") or "error").lower()
            text = " ".join("".join(node.itertext()).split())
            diagnostics.append({
                "phase": phase,
                "severity": role if role in {"error", "warning", "info"} else "error",
                "kind": kind,
                "rule_id": str(node.get("id") or ""),
                "test": str(node.get("test") or ""),
                "location": str(node.get("location") or ""),
                "document": str(document),
                "message": text,
            })
    return diagnostics


def validate_schematron(
    release_dir: Path,
    validator: Path,
    documents: Sequence[Path],
    *,
    phase: str,
    report_dir: Path,
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    report_dir.mkdir(parents=True, exist_ok=True)
    for index, document in enumerate(documents):
        svrl = report_dir / f"{phase}-{index + 1}.svrl.xml"
        _run_xslt(release_dir, document, validator, svrl)
        diagnostics.extend(_svrl_diagnostics(svrl, phase=phase, document=document))
    return diagnostics


def validate_xsd(schema: Path, documents: Sequence[Path], *, phase: str) -> list[dict[str, Any]]:
    java = shutil.which("java")
    if java is None:
        raise ValueError("Java is required for XML Schema validation")
    source = resources.files("decor2hl7.specification").joinpath("XsdValidator.java")
    with resources.as_file(source) as source_path:
        command = [java, str(source_path), str(schema), *map(str, documents)]
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=300, check=False
        )
    if result.returncode:
        detail = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        raise ValueError(f"XML Schema validation backend failed: {detail}")
    diagnostics: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        columns = line.split("\t", 4)
        if len(columns) != 5:
            continue
        document, severity, line_number, column_number, encoded = columns
        diagnostics.append({
            "phase": phase,
            "severity": severity,
            "kind": "xsd",
            "rule_id": "",
            "test": "",
            "location": f"{line_number}:{column_number}",
            "document": document,
            "message": base64.b64decode(encoded).decode("utf-8", "replace"),
        })
    return diagnostics


def _compiled_element_qname(node: Mapping[str, Any]) -> str:
    name = str(node.get("name") or "element").split("[", 1)[0]
    uri = str(node.get("namespace_uri") or "")
    if not uri and name.startswith(("hl7:", "cda:")):
        uri = HL7_NAMESPACE
    # Generated CDA/RIM and datatype particles are unprefixed in the compiled
    # model but serialize below the default CDA namespace.
    if not uri and ":" not in name:
        uri = HL7_NAMESPACE
    local_name = name.split(":", 1)[-1]
    return f"{{{uri}}}{local_name}" if uri else local_name


def _compiled_profile_paths(
    cda: Mapping[str, Any],
) -> tuple[set[tuple[str, ...]], set[tuple[tuple[str, ...], str]], set[str]]:
    """Return exact foreign-namespace placements selected by the CDA model."""
    elements: set[tuple[str, ...]] = set()
    attributes: set[tuple[tuple[str, ...], str]] = set()
    namespaces: set[str] = set()

    def walk(nodes: Sequence[Mapping[str, Any]], path: tuple[str, ...]) -> None:
        for node in nodes:
            here = path
            if node.get("kind") == "element":
                qname = _compiled_element_qname(node)
                here = path + (qname,)
                uri = str(node.get("namespace_uri") or "")
                if uri and uri not in {HL7_NAMESPACE, SDTC_NAMESPACE}:
                    elements.add(here)
                    namespaces.add(uri)
                for attribute in node.get("attributes", []):
                    attribute_uri = str(attribute.get("namespace_uri") or "")
                    if (
                        attribute_uri
                        and attribute_uri not in {
                            HL7_NAMESPACE, SDTC_NAMESPACE, XSI_NAMESPACE,
                            XML_NAMESPACE,
                        }
                    ):
                        name = str(attribute.get("name") or "attribute")
                        attributes.add((
                            here,
                            f"{{{attribute_uri}}}{name.split(':', 1)[-1]}",
                        ))
                        namespaces.add(attribute_uri)
            walk(list(node.get("children", [])), here)

    walk(list(cda.get("document", [])), ())
    return elements, attributes, namespaces


def _namespace_uri(qname: str) -> str:
    return qname[1:].split("}", 1)[0] if qname.startswith("{") else ""


def _profile_extension_projection(
    model_dir: Path,
    documents: Sequence[Path],
    destination: Path,
) -> tuple[list[Path], list[dict[str, Any]], int, set[str]]:
    """Strip only exact compiled profile-extension subtrees for CDA-core XSD.

    CDA R2 core does not declare the Pharmacy extension model.  The complete
    document remains the input to the exact transaction Schematron; this
    projection is solely the base CDA/SDTC XSD gate. Unknown foreign elements
    and attributes, or foreign nodes in an uncompiled location, are reported as
    errors.
    """
    cda_path = model_dir / "cda.json"
    if not cda_path.is_file():
        return list(documents), [], 0, set()
    cda = json.loads(cda_path.read_text(encoding="utf-8"))
    if not isinstance(cda, Mapping):
        raise ValueError("compiled cda.json must contain an object")
    allowed_elements, allowed_attributes, namespaces = _compiled_profile_paths(cda)
    if not namespaces:
        return list(documents), [], 0, set()

    destination.mkdir(parents=True, exist_ok=True)
    diagnostics: list[dict[str, Any]] = []
    projected: list[Path] = []
    removed = 0
    core_namespaces = {
        "", HL7_NAMESPACE, SDTC_NAMESPACE, XSI_NAMESPACE, XML_NAMESPACE,
    }
    for document_index, document in enumerate(documents):
        tree = ET.parse(document)
        root = tree.getroot()

        def inspect(element: ET.Element, path: tuple[str, ...]) -> None:
            here = path + (element.tag,)
            uri = _namespace_uri(element.tag)
            if uri not in core_namespaces and here not in allowed_elements:
                diagnostics.append({
                    "phase": "cda-profile-extension-structure",
                    "severity": "error",
                    "kind": "profile-extension",
                    "rule_id": "compiled-foreign-element-location",
                    "test": "compiled foreign-namespace path",
                    "location": "/" + "/".join(
                        item.rsplit("}", 1)[-1] for item in here
                    ),
                    "document": str(document),
                    "message": (
                        f"foreign element {element.tag!r} is not selected by "
                        "the compiled reviewed CDA profile overlay"
                    ),
                })
            for attribute_name in element.attrib:
                attribute_uri = _namespace_uri(attribute_name)
                if (
                    attribute_uri not in core_namespaces
                    and (here, attribute_name) not in allowed_attributes
                ):
                    diagnostics.append({
                        "phase": "cda-profile-extension-structure",
                        "severity": "error",
                        "kind": "profile-extension",
                        "rule_id": "compiled-foreign-attribute-location",
                        "test": "compiled foreign-namespace attribute path",
                        "location": "/" + "/".join(
                            item.rsplit("}", 1)[-1] for item in here
                        ),
                        "document": str(document),
                        "message": (
                            f"foreign attribute {attribute_name!r} is not "
                            "selected by the compiled reviewed CDA profile overlay"
                        ),
                    })
            for child in list(element):
                inspect(child, here)

        inspect(root, ())
        projected_root = copy.deepcopy(root)

        def strip(element: ET.Element) -> None:
            nonlocal removed
            for attribute_name in list(element.attrib):
                if _namespace_uri(attribute_name) in namespaces:
                    del element.attrib[attribute_name]
                    removed += 1
            for child in list(element):
                if _namespace_uri(child.tag) in namespaces:
                    element.remove(child)
                    removed += 1
                else:
                    strip(child)

        strip(projected_root)
        output = destination / f"document-{document_index + 1}.xml"
        # ``ElementTree`` keeps its namespace registry process-global.  Other
        # build steps may therefore have replaced CDA's default namespace with
        # a generated prefix before this projection is serialized.  That is
        # not merely cosmetic: unprefixed QName values such as
        # ``xsi:type="CE"`` resolve through the default namespace.  Preserve
        # the normal CDA bindings so stripping a profile extension cannot
        # change the meaning of the remaining document.
        ET.register_namespace("", HL7_NAMESPACE)
        ET.register_namespace("sdtc", SDTC_NAMESPACE)
        ET.register_namespace("xsi", XSI_NAMESPACE)
        ET.ElementTree(projected_root).write(
            output, encoding="utf-8", xml_declaration=True
        )
        projected.append(output)
    return projected, diagnostics, removed, namespaces


def _summary(diagnostics: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        severity: sum(item.get("severity") == severity for item in diagnostics)
        for severity in ("error", "warning", "info")
    }


@localized
def write_conformance_report(
    destination: Path,
    *,
    scope: str,
    diagnostics: Sequence[Mapping[str, Any]],
    stages: Sequence[Mapping[str, Any]],
    policy: str,
    output_language: str = "en",
) -> dict[str, Any]:
    summary = _summary(diagnostics)
    if summary["error"] or any(stage.get("status") == "failed" for stage in stages):
        status = "failed"
    elif any(stage.get("status") == "degraded" for stage in stages):
        status = "degraded"
    elif stages and all(stage.get("status") == "not-run" for stage in stages):
        status = "not-run"
    elif any(stage.get("status") == "not-run" for stage in stages):
        status = "degraded"
    else:
        status = "passed"
    result = {
        "version": 1,
        "scope": scope,
        "status": status,
        "policy": policy,
        "packages": {
            package.key: {
                "version": package.version,
                "sha256": package.sha256,
                "license": package.license,
                "url": package.url,
            }
            for package in VALIDATION_ARCHIVES
        },
        "summary": summary,
        "stages": list(stages),
        "diagnostics": list(diagnostics),
    }
    write_json(destination.with_suffix(".json"), result)
    lines = [
        (_msg('markdown.conformance_validation')),
        "",
        f"**Scope:** {scope}",
        "",
        f"**Status:** {str(result['status']).upper()} ({policy})",
        "",
        f"Errors: {summary['error']} · Warnings: {summary['warning']} · "
        f"Information: {summary['info']}",
        "",
        (_msg('markdown.package_validation_is_independent_of_dataset_to_cda')),
        "",
        (_msg('markdown.stages')),
        "",
        "| Stage | Status | Detail |",
        "|---|---|---|",
    ]
    for stage in stages:
        detail = str(stage.get("detail") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {stage.get('phase')} | {stage.get('status')} | {detail} |")
    lines.append("")
    if diagnostics:
        lines += [
            (_msg('markdown.diagnostics')),
            "",
            (_msg('markdown.severity_phase_location_message')),
            "|---|---|---|---|",
        ]
        displayed = diagnostics[:200]
        for item in displayed:
            message = str(item.get("message") or "").replace("|", "\\|").replace("\n", " ")
            location = str(item.get("location") or "").replace("|", "\\|")
            lines.append(
                f"| {item.get('severity')} | {item.get('phase')} | `{location}` | {message} |"
            )
        if len(diagnostics) > len(displayed):
            lines += [
                "",
                f"{_msg('markdown.showing_the_first')}{len(displayed)} of {len(diagnostics)}{_msg('markdown.diagnostics_the_complete_list_is_in')}`{destination.with_suffix('.json').name}`.",
            ]
    else:
        lines += [(_msg('markdown.no_conformance_diagnostics_were_emitted')), ""]
    destination.with_suffix(".md").write_text(
        ("\n".join(lines)),
        encoding="utf-8",
    )
    return result


@localized
def validate_cda_documents(
    release_dir: Path,
    model_dir: Path,
    documents: Sequence[Path],
    report_base: Path,
    *,
    output_language: str = "en",
) -> dict[str, Any]:
    if not validation_packages_available(release_dir):
        raise ValueError("validation packages are unavailable; run `decor2hl7-spec fetch`")
    validator = model_dir / "conformance-validation" / "cda-template.xsl"
    if not validator.is_file():
        raise ValueError("generated CDA Schematron is unavailable; run `decor2hl7-spec build`")
    validator_manifest_path = (
        model_dir / "conformance-validation" / "validator-manifest.json"
    )
    if not validator_manifest_path.is_file():
        raise ValueError("generated CDA validator manifest is unavailable; run `decor2hl7-spec build`")
    validator_manifest = json.loads(validator_manifest_path.read_text(encoding="utf-8"))
    if not isinstance(validator_manifest, Mapping):
        raise ValueError("generated CDA validator manifest must contain an object")
    if validator_manifest.get("validator_sha256") != sha256_file(validator):
        raise ValueError(
            "generated CDA validator checksum does not match its manifest; "
            "rerun `decor2hl7-spec build`"
        )
    with tempfile.TemporaryDirectory(prefix="decor2hl7-cda-profile-") as temporary:
        (
            xsd_documents,
            profile_diagnostics,
            removed_extension_subtrees,
            profile_namespaces,
        ) = _profile_extension_projection(
            model_dir, documents, Path(temporary)
        )
        xsd_diagnostics = validate_xsd(
            cda_schema_path(release_dir, sdtc=True),
            xsd_documents,
            phase="cda-sdtc-xsd",
        )
    diagnostics = profile_diagnostics + xsd_diagnostics
    validator_executable = bool(validator_manifest.get("executable"))
    generation_complete = bool(validator_manifest.get("complete"))
    if not validator_executable:
        provenance_detail = (
            "validator compilation probe failed; see validator-compilation-errors.txt"
        )
    elif not generation_complete:
        provenance_detail = (
            "upstream Schematron generation was incomplete; see "
            "generation-messages.txt"
        )
    else:
        provenance_detail = "exact transaction validator is complete"
    stages: list[dict[str, Any]] = [{
        "phase": "template-validator-provenance",
        "status": "passed" if generation_complete else "failed",
        "detail": provenance_detail,
    }]
    if profile_namespaces:
        stages.append({
            "phase": "cda-profile-extension-structure",
            "status": (
                "failed"
                if any(
                    item["severity"] == "error"
                    for item in profile_diagnostics
                )
                else "passed"
            ),
            "detail": (
                f"{len(profile_namespaces)} reviewed namespace(s); "
                f"{removed_extension_subtrees} extension node(s) "
                "projected out only for the CDA-core XSD gate"
            ),
        })
    stages.append({
        "phase": "cda-sdtc-xsd",
        "status": (
            "failed"
            if any(item["severity"] == "error" for item in xsd_diagnostics)
            else "passed"
        ),
        "detail": (
            f"{len(documents)} document(s)"
            + (
                "; base CDA/SDTC projection; full document remains subject "
                "to the exact template Schematron"
                if profile_namespaces else ""
            )
        ),
    })
    if validator_executable:
        template_diagnostics = validate_schematron(
            release_dir, validator, documents, phase="cda-template-schematron",
            report_dir=report_base.parent / "svrl",
        )
        diagnostics.extend(template_diagnostics)
        stages.append({
            "phase": "cda-template-schematron",
            "status": (
                "failed"
                if any(item["severity"] == "error" for item in template_diagnostics)
                else "passed"
            ),
            "detail": f"{len(template_diagnostics)} diagnostic(s)",
        })
    else:
        stages.append({
            "phase": "cda-template-schematron",
            "status": "not-run",
            "detail": "validator compilation probe failed; see validator-compilation-errors.txt",
        })
    return write_conformance_report(
        report_base, scope="generated CDA", diagnostics=diagnostics,
        stages=stages, policy="enforced",
        output_language=output_language,
    )
