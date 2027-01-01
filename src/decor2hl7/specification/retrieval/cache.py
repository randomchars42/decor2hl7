"""Cache representation integrity, storage and manifest verification."""

from __future__ import annotations
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from .expansion import expansion_status
from ...lib.io import load_json
from ..cda_validation import validation_package_problems
from .payload import _filename, _identity, classify_payload


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _existing_cache_payload(
    target: Path,
    old: Mapping[str, Any],
    *,
    classify_xml: bool = True,
) -> bytes | None:
    """Return a usable on-disk cache payload, even if the manifest is stale.

    A valid file is enough to reconstruct a missing/stale manifest entry.  If an
    existing successful manifest entry carries a checksum, however, a checksum
    mismatch is treated as a modified/corrupt cache entry and forces a fresh
    download rather than silently blessing the changed bytes.
    """
    if not target.is_file():
        return None
    try:
        payload = target.read_bytes()
    except OSError:
        return None
    if classify_xml:
        status, _detail = classify_payload(payload)
        if status != "ok":
            return None
    expected = str(old.get("sha256") or "")
    if old.get("status") == "ok" and expected and _digest(payload) != expected:
        return None
    return payload


def _previous_resource(
    manifest: dict[str, Any], key: str, resolved_want: Mapping[str, object],
) -> Mapping[str, Any]:
    old = manifest.setdefault("resources", {}).get(key, {})
    # An earlier dynamic request may already have frozen the exact revision
    # now named by a reviewed profile rule. Reuse that checksum-verified
    # representation instead of requiring a duplicate network fetch or file.
    if not old.get("file"):
        wanted_identity = _identity(resolved_want)
        wanted_date = str(wanted_identity.get("effective_date") or "")
        if wanted_date:
            for candidate in manifest.setdefault("resources", {}).values():
                if not isinstance(candidate, Mapping):
                    continue
                identity = candidate.get("identity", {})
                if not isinstance(identity, Mapping):
                    continue
                if (
                    candidate.get("status") == "ok"
                    and candidate.get("file")
                    and str(identity.get("type") or "")
                    == str(wanted_identity.get("type") or "")
                    and str(identity.get("id") or "")
                    == str(wanted_identity.get("id") or "")
                    and str(identity.get("effective_date") or "") == wanted_date
                ):
                    old = candidate
                    break
    return old if isinstance(old, Mapping) else {}


@dataclass(frozen=True)
class CachedRepresentations:
    entries: dict[str, dict[str, Any]]
    payloads: dict[str, bytes]
    expansion_warning: str


def _cached_representations(
    release_dir: Path, old: Mapping[str, Any],
) -> CachedRepresentations:
    old_representations = (
        old.get("representations", {})
        if isinstance(old.get("representations"), Mapping) else {}
    )

    def cached_representation(form: str) -> tuple[bytes | None, dict[str, Any]]:
        entry = old_representations.get(form, {})
        if not isinstance(entry, Mapping) or not entry.get("file"):
            return None, {}
        path = release_dir / str(entry["file"])
        payload = _existing_cache_payload(path, entry)
        return payload, dict(entry) if payload is not None else {}

    cached_representations: dict[str, dict[str, Any]] = {}
    cached_payloads: dict[str, bytes] = {}
    cached_expansion_warning = ""
    for form in old_representations:
        payload, entry = cached_representation(str(form))
        if payload is not None:
            if str(form) == "expansion":
                usable, warning = expansion_status(payload)
                if not usable:
                    cached_expansion_warning = warning
                    cached_representations["expansion-evidence"] = entry
                    cached_payloads["expansion-evidence"] = payload
                    continue
            elif str(form) == "expansion-evidence":
                _, cached_expansion_warning = expansion_status(payload)
            cached_representations[str(form)] = entry
            cached_payloads[str(form)] = payload
    return CachedRepresentations(cached_representations, cached_payloads, cached_expansion_warning)


def _store_representation(
    form: str, payload: bytes, url: str, *, release_dir: Path, relative: str,
    request_want: Mapping[str, object], manifest: dict[str, Any],
    saved_representations: dict[str, dict[str, Any]],
) -> Path:
    form_relative = relative if form == "analysis" else _filename(request_want, form)
    path = release_dir / form_relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    representation = {
        "status": "ok",
        "file": form_relative,
        "url": url,
        "bytes": len(payload),
        "sha256": _digest(payload),
    }
    saved_representations[form] = representation
    # Dynamic and exact requests can converge on one frozen representation
    # path. Expansion envelopes carry request-time UUID/timestamp metadata,
    # so a later equivalent response changes the physical checksum. Keep
    # every manifest reference to that shared file synchronized.
    resources = manifest.get("resources", {})
    for resource in resources.values() if isinstance(resources, Mapping) else ():
        if not isinstance(resource, dict):
            continue
        forms = resource.get("representations", {})
        if not isinstance(forms, dict):
            continue
        for old_form, old_representation in list(forms.items()):
            if (
                isinstance(old_representation, Mapping)
                and old_representation.get("file") == form_relative
            ):
                forms[old_form] = dict(representation)
    return path


def verify_manifest(release_dir: Path) -> list[str]:
    manifest_path = release_dir / "manifest.json"
    if not manifest_path.exists():
        return [f"missing {manifest_path}"]
    manifest = load_json(manifest_path)
    errors: list[str] = []
    checked: set[tuple[str, str]] = set()

    def verify_entry(label: str, entry: Mapping[str, Any]) -> None:
        relative = str(entry.get("file") or "")
        if entry.get("status") != "ok" or not relative:
            return
        marker = (relative, str(entry.get("sha256") or ""))
        if marker in checked:
            return
        checked.add(marker)
        path = release_dir / relative
        if not path.exists():
            errors.append(f"{label}: missing downloaded file {relative}")
        elif entry.get("sha256") and _digest(path.read_bytes()) != entry["sha256"]:
            errors.append(f"{label}: checksum mismatch for {relative}")
        elif (
            entry.get("expected_sha256")
            and _digest(path.read_bytes()) != entry["expected_sha256"]
        ):
            errors.append(f"{label}: pinned checksum mismatch for {relative}")

    for key, entry in manifest.get("resources", {}).items():
        if not isinstance(entry, Mapping):
            continue
        verify_entry(key, entry)
        representations = entry.get("representations", {})
        if isinstance(representations, Mapping):
            for form, representation in representations.items():
                if isinstance(representation, Mapping):
                    verify_entry(f"{key}[{form}]", representation)
    validation_packages = manifest.get("validation_packages", {})
    if isinstance(validation_packages, Mapping) and validation_packages.get("status") == "ok":
        errors.extend(
            f"validation packages: {problem}"
            for problem in validation_package_problems(release_dir)
        )
    return errors
