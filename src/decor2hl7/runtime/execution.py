"""Input-to-document execution, pending handover and committed lineage."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence
from .. import __version__
from ..hashing import json_digest as _json_digest
from .pending import DocumentIdentity, read_pending
from ..contracts import SiteConfig
from ..i18n import message as _msg, Translator, OUTPUT_LANGUAGE as _OUTPUT_LANGUAGE
from ..transport_config import configuration_error, configured_name
from ..ui import say as _say
from ..artifact_config import explicit_path
from ..deployment import read_manifest
from .configuration import RuntimeDeployment, admit_deployment, deployment_directory, outside_deployment
from ..workspace import (state_dir, transaction_out_dir,
                        input_dir, load_json, write_json, write_bytes)

def _safe_document_key(value: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "record"
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
    return f"{base}--{digest}"


def _state_key(transaction: Mapping[str, Any], record_key: str) -> str:
    # Transaction identity, not release identity: a later release of the same
    # transaction should still detect unchanged/corrected source records.
    return f"{transaction['id']}::{record_key}"


def _prune_stale_pending(out_dir: Path, state_key: str, fingerprint: str, state_path: Path) -> int:
    """Remove only uncommitted artifacts for an older source state."""
    from .state import delivered_artifacts

    committed = delivered_artifacts(state_path)
    removed = 0
    if not out_dir.exists():
        return removed
    for sidecar in out_dir.glob("*.json"):
        try:
            info = load_json(sidecar)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if str(info.get("state_key") or "") != state_key:
            continue
        if str(info.get("fingerprint") or "") == fingerprint:
            continue
        if (state_key, info.get("document_version"), info.get("fingerprint")) in committed:
            continue
        xml = sidecar.with_suffix(".xml")
        if xml.exists():
            xml.unlink()
        sidecar.unlink()
        removed += 1
    return removed


def _prune_absent_pending(out_dir: Path, current_keys: set[str], state_path: Path) -> int:
    """Remove unsent artifacts whose source record is no longer present."""
    from . import state

    removed = 0
    if not out_dir.exists():
        return removed
    committed = state.delivered_artifacts(state_path)
    for sidecar in out_dir.glob("*.json"):
        try:
            info = load_json(sidecar)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        stream_key = str(info.get("state_key") or "")
        if not stream_key or stream_key in current_keys:
            continue
        if (stream_key, info.get("document_version"), info.get("fingerprint")) in committed:
            continue
        xml = sidecar.with_suffix(".xml")
        if xml.exists():
            xml.unlink()
        sidecar.unlink()
        removed += 1
    return removed


def _transformation_context(
    release: Mapping[str, Any], transaction: Mapping[str, Any], model: Mapping[str, Any],
    cda: Mapping[str, Any], mapping_sha256: str, site: Mapping[str, Any],
) -> dict[str, Any]:
    relevant_site = {
        "identifiers": site.get("identifiers", {}),
        "null_flavor": site.get("null_flavor", {}),
        "cda": site.get("cda", {}),
    }
    return {
        "decor2hl7": __version__,
        "release": {"key": release.get("key"), "date": release.get("date")},
        "transaction": {"id": transaction.get("id"), "effective_date": transaction.get("effective_date")},
        "model": _json_digest(model), "cda": _json_digest(cda),
        "cda_mapping": mapping_sha256, "site": _json_digest(relevant_site),
    }


def _document_identity(
    record_key: str, document_version: int, site: Mapping[str, Any],
) -> DocumentIdentity:
    root = str(site.get("identifiers", {}).get("document_root") or "")
    return {
        "document_id": {
            "root": root, "extension": f"{record_key}-{document_version}",
        },
        "set_id": {"root": root, "extension": record_key},
        "version": document_version,
    }


def _same_transaction(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return all(left.get(key) == right.get(key) for key in ("key", "id", "effective_date"))


def _reuse_pending_document(path: Path, expected: Mapping[str, Any]) -> bool:
    """Preserve the exact handover bytes until delivery has been committed."""
    sidecar = path.with_suffix(".json")
    if not path.is_file() or not sidecar.is_file():
        return False
    info = read_pending(path)
    if not _same_transaction(info["transaction"], expected["transaction"]) or any(
        info.get(key) != value for key, value in expected.items() if key != "transaction"
    ):
        raise ValueError(Translator(_OUTPUT_LANGUAGE.get()).text(
            "cli.pending_metadata_inconsistent", path=path,
        ))
    return True


def _recover_spool_publications(
    root: Path, out_dir: Path, site: Mapping[str, Any],
    runtime_bundle: RuntimeDeployment,
) -> int:
    from . import state, transport

    if configured_name(site) != "spool":
        return 0
    recovered = 0
    for path in sorted(out_dir.glob("*.xml")):
        sidecar = path.with_suffix(".json")
        if not sidecar.is_file():
            continue
        info = read_pending(path)
        stream_key = str(info.get("state_key") or "")
        disposition, version = state.classify(state_dir(root), stream_key, str(info.get("fingerprint") or ""))
        if disposition == "UNCHANGED" or info.get("document_version") != version:
            continue
        if transport.is_published(path, site, workspace=root):
            # This records a handover that already happened. Do it before
            # pruning, even if today's source changed or the case is absent.
            sent, failed = _send_paths(
                root, runtime_bundle, [path],
            )
            if failed:
                raise ValueError(Translator(_OUTPUT_LANGUAGE.get()).text(
                    "cli.spool_recovery_failed", path=path,
                ))
            recovered += sent
    return recovered


def _quarantine_record(
    root: Path, run_id: str, record: Mapping[str, Any], *,
    stage: str, problems: Sequence[Any], document_version: int | None = None,
) -> None:
    key = str(record.get("key") or "unknown")
    directory = state_dir(root) / "quarantine" / run_id
    stem = _safe_document_key(key)
    write_json(directory / f"{stem}.json", {
        "key": key,
        "stage": stage,
        "document_version": document_version,
        "problems": list(problems),
        "record": dict(record),
    })


def _transform(
    root: Path,
    runtime_bundle: RuntimeDeployment,
    input_override: str | Path | None = None,
    *,
    run_id: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    source_snapshot: Mapping[str, Any] | None = None,
    prune_absent: bool = True,
    details: list[dict[str, Any]] | None = None,
) -> tuple[list[Path], dict[str, int]]:
    from ..cda.render import emit
    from .. import data
    from ..occurrences import present
    from . import state

    release, transaction = runtime_bundle.release, runtime_bundle.transaction
    bundle = runtime_bundle.compiled
    model, cda = bundle.model, bundle.cda
    csv_mapping, codes_mapping = bundle.csv_mapping, bundle.codes_mapping
    site = runtime_bundle.site
    template = bundle.template
    source_root = input_dir(root, input_override, required=True)
    records = data.ingest(source_root, model, csv_mapping, codes_mapping, site)
    if limit is not None:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        records = records[:limit]
    validation = {"records": len(records), "errors": 0, "warnings": 0}
    for record in records:
        for problem in record["problems"]:
            validation["errors" if problem["severity"] == "error" else "warnings"] += 1
    out_dir = transaction_out_dir(root, release, transaction)
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
    emitted: list[Path] = []
    skipped_unchanged = skipped_invalid = quarantined = 0
    run_id = run_id or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    state_path = state_dir(root)
    recovered = (
        _recover_spool_publications(
            root, out_dir, site, runtime_bundle
        )
        if not dry_run else 0
    )
    current_state = state.load_state(state_path)
    current_keys = {_state_key(transaction, str(record["key"])) for record in records}
    if not dry_run and prune_absent and limit is None:
        _prune_absent_pending(out_dir, current_keys, state_path)
    transformation_context = _transformation_context(
        release, transaction, model, cda, str(bundle.manifest["mapping_sha256"]), site,
    )
    for record in records:
        raw_key = str(record["key"])
        detail: dict[str, Any] | None = None
        if details is not None:
            detail = {
                "key": raw_key,
                "present_fields": [
                    path for path, field in model.get("fields", {}).items()
                    if present(data.field_value(record, path, field))
                ],
                "validation": record.get("problems", []),
                "normalized": record,
            }
            details.append(detail)
        stream_key = _state_key(transaction, raw_key)
        digest = state.fingerprint(record, transformation_context)
        # Invalidate an older pending representation even when the current
        # record is invalid and therefore cannot be emitted.
        if not dry_run:
            _prune_stale_pending(out_dir, stream_key, digest, state_path)
        if any(problem.get("severity") == "error" for problem in record.get("problems", [])):
            skipped_invalid += 1
            if detail is not None:
                detail["status"] = "invalid"
            if not dry_run:
                _quarantine_record(
                    root, run_id, record, stage="input-validation",
                    problems=list(record.get("problems", [])),
                )
                quarantined += 1
            continue
        disposition, document_version = state.classify_loaded(
            current_state, stream_key, digest
        )
        if disposition == "UNCHANGED":
            skipped_unchanged += 1
            if detail is not None:
                detail["status"] = "unchanged"
            continue
        if dry_run:
            emitted.append(Path(f"{_safe_document_key(raw_key)}-v{document_version}.xml"))
            continue
        previous = state.previous_document_loaded(current_state, stream_key)
        if disposition == "CHANGED" and previous is None:
            raise ValueError(_msg('ui.committed_identity_missing', stream_key=stream_key))
        stem = f"{_safe_document_key(raw_key)}-v{document_version}"
        xml_path = out_dir / f"{stem}.xml"
        identity = _document_identity(raw_key, document_version, site)
        artifact = {
            "key": raw_key,
            "state_key": stream_key,
            "fingerprint": digest,
            "document_version": document_version,
            "release": release.get("key"),
            "transaction": transaction,
            "source_status": disposition,
            "document_id": identity["document_id"],
            "set_id": identity["set_id"],
            "previous_document": previous if disposition == "CHANGED" else None,
        }
        if _reuse_pending_document(xml_path, artifact):
            if detail is not None:
                detail.update(status="reused", document=str(xml_path))
            emitted.append(xml_path)
            continue
        assigned_targets: set[str] | None = set() if detail is not None else None
        try:
            payload, render_problems = emit(
                record, site,
                document_version=document_version,
                previous_document=previous if disposition == "CHANGED" else None,
                binding_plan=template.bindings,
                tree_plan=template.tree,
                narrative_plan=template.narratives,
                assigned_targets=assigned_targets,
                validation_evidence=detail,
            )
        except ValueError as error:
            if detail is not None:
                detail.update(status="invalid", error=str(error), assigned_targets=sorted(assigned_targets or ()))
            skipped_invalid += 1
            quarantined += 1
            _quarantine_record(
                root, run_id, record, stage="cda-render",
                problems=[str(error)], document_version=document_version,
            )
            continue
        write_bytes(xml_path, payload)
        write_json(out_dir / f"{stem}.json", {
            **artifact,
            "prepared_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "payload_sha256": hashlib.sha256(payload).hexdigest(),
            "source_snapshot": dict(source_snapshot) if source_snapshot is not None else None,
            "validation": record.get("problems", []),
            "render_warnings": render_problems,
        })
        if detail is not None:
            detail.update(status="emitted", document=str(xml_path),
                          assigned_targets=sorted(assigned_targets or ()),
                          render_warnings=render_problems)
        emitted.append(xml_path)
    return emitted, {
        **validation,
        "emitted": len(emitted),
        "unchanged": skipped_unchanged,
        "invalid": skipped_invalid,
        "quarantined": quarantined,
        "recovered": recovered,
    }


def _new_run_id() -> str:
    return (
        dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        + "-" + uuid.uuid4().hex[:8]
    )


def _failure_threshold(site: SiteConfig) -> int:
    operation = site.get("operation") or {}
    return operation.get("failure_threshold") or 0


def transform_documents(
    root: Path, *, input_override: str | Path | None = None,
    deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
    report_path: str | Path | None = None,
) -> int:
    from . import state

    runtime_bundle = admit_deployment(root, deployment_override, site_config_override)
    report = explicit_path(report_path) if report_path is not None else None
    details: list[dict[str, Any]] | None = [] if report is not None else None
    if report is not None:
        outside_deployment(report, runtime_bundle.directory)
        if report.exists():
            raise ValueError(_msg("ui.transform_report_exists", path=report))
    run_id = _new_run_id()
    with state.workspace_lock(state_dir(root)):
        state.start_run(state_dir(root), run_id, kind="transform")
        try:
            emitted, summary = _transform(root, runtime_bundle, input_override, run_id=run_id, details=details)
            if report is not None:
                write_json(report, {"release": runtime_bundle.release, "transaction": runtime_bundle.transaction, "summary": summary, "records": details})
            threshold = _failure_threshold(runtime_bundle.site)
            ok = int(summary["invalid"]) <= threshold
            state.finish_run(
                state_dir(root), run_id,
                status="completed" if ok else "failed", summary=summary,
            )
        except BaseException as error:
            state.finish_run(
                state_dir(root), run_id, status="failed", error=str(error),
            )
            raise
    print(json.dumps(summary, ensure_ascii=False))
    for path in emitted:
        print(path)
    return 0 if ok else 2


def _send_paths(
    root: Path, runtime_bundle: RuntimeDeployment, paths: list[Path] | None = None,
) -> tuple[int, int]:
    from . import state, transport

    release, transaction = runtime_bundle.release, runtime_bundle.transaction
    site = runtime_bundle.site
    error = configuration_error(site)
    if error:
        raise ValueError(error)
    out_dir = transaction_out_dir(root, release, transaction)
    candidates = paths if paths is not None else sorted(out_dir.glob("*.xml"))
    committed = state.delivered_artifacts(state_dir(root))
    sent = failed = 0
    for path in candidates:
        sidecar_path = path.with_suffix(".json")
        if not sidecar_path.exists():
            _say(f"{_msg('ui.skip')}{path.name}: no sidecar")
            failed += 1
            continue
        try:
            info = read_pending(path)
        except ValueError as error:
            _say(str(error))
            failed += 1
            continue
        if not _same_transaction(info["transaction"], transaction) or info["release"] != release["key"]:
            _say(_msg("ui.pending_bundle_mismatch", path=path))
            failed += 1
            continue
        raw_key = info["key"]
        stream_key = info["state_key"]
        if (stream_key, info["document_version"], info["fingerprint"]) in committed:
            continue
        disposition, expected_version = state.classify(
            state_dir(root), stream_key, str(info["fingerprint"])
        )
        if disposition == "UNCHANGED":
            continue
        document_version = int(info["document_version"])
        expected_identity = _document_identity(raw_key, document_version, site)
        if document_version != expected_version:
            _say(
                f"{_msg('ui.send_failed')}{path.name}: artifact version {document_version} does not match next committed version {expected_version}"
            )
            failed += 1
            continue
        if (
            info.get("document_id") != expected_identity["document_id"]
            or info.get("set_id") != expected_identity["set_id"]
        ):
            _say(f"{_msg('ui.send_failed')}{path.name}: artifact CDA identity is missing or inconsistent")
            failed += 1
            continue
        if document_version > 1:
            committed_previous = state.previous_document(state_dir(root), stream_key)
            if committed_previous is None:
                raise ValueError(_msg('ui.committed_identity_missing', stream_key=stream_key))
            if info.get("previous_document") != committed_previous:
                _say(f"{_msg('ui.send_failed')}{path.name}: replacement lineage does not match committed state")
                failed += 1
                continue
        ok, message = transport.send(path, site, workspace=root)
        if not ok:
            _say(f"{_msg('ui.send_failed')}{path.name}: {message}")
            failed += 1
            continue
        delivery_status = (
            "published" if configured_name(site) == "spool" else "sent"
        )
        state.record_delivery(
            state_dir(root), key=stream_key, digest=str(info["fingerprint"]),
            document_version=document_version, file=str(path),
            spec_version=str(release["key"]), status=delivery_status,
            document_id=info["document_id"], set_id=info["set_id"],
            previous=info["previous_document"],
        )
        committed.add((stream_key, document_version, info["fingerprint"]))
        _say(f"delivered {path.name}: {message}")
        sent += 1
    return sent, failed


def send_documents(
    root: Path, *, files: Sequence[str] = (),
    deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
) -> int:
    from . import state

    runtime_bundle = admit_deployment(root, deployment_override, site_config_override)
    run_id = _new_run_id()
    with state.workspace_lock(state_dir(root)):
        state.start_run(state_dir(root), run_id, kind="send")
        try:
            sent, failed = _send_paths(
                root, runtime_bundle, [Path(value) for value in files] if files else None,
            )
            state.finish_run(
                state_dir(root), run_id,
                status="completed" if failed == 0 else "failed",
                summary={"sent": sent, "failed": failed},
            )
        except BaseException as error:
            state.finish_run(
                state_dir(root), run_id, status="failed", error=str(error),
            )
            raise
    print(json.dumps({"sent": sent, "failed": failed}))
    return 0 if failed == 0 else 2


def run_documents(
    root: Path, *, input_override: str | Path | None = None,
    deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None, send: bool = False,
) -> int:
    from . import state

    runtime_bundle = admit_deployment(root, deployment_override, site_config_override)
    run_id = _new_run_id()
    with state.workspace_lock(state_dir(root)):
        state.start_run(state_dir(root), run_id, kind="run")
        try:
            if send:
                site = runtime_bundle.site
                error = configuration_error(site)
                if error:
                    raise ValueError(error)
            emitted, summary = _transform(root, runtime_bundle, input_override, run_id=run_id)
            print(json.dumps(summary, ensure_ascii=False))
            failed = 0
            if send:
                sent, failed = _send_paths(
                    root, runtime_bundle, emitted,
                )
                print(json.dumps({"sent": sent, "failed": failed}))
            threshold = _failure_threshold(runtime_bundle.site)
            failure_count = int(summary["invalid"]) + failed
            ok = failure_count <= threshold
            state.finish_run(
                state_dir(root), run_id,
                status="completed" if ok else "failed",
                summary={**summary, "delivery_failed": failed},
            )
        except BaseException as error:
            state.finish_run(
                state_dir(root), run_id, status="failed", error=str(error),
            )
            raise
    if send:
        return 0 if ok else 2
    _say((_msg('ui.documents_were_emitted_but_not_sent_pass_send')))
    return 0 if ok else 2


def _check_source(runtime_bundle: RuntimeDeployment) -> None:
    from . import source

    errors = source.query_errors(runtime_bundle.site, runtime_bundle.directory)
    if errors:
        raise ValueError("\n".join(errors))


def extract_source_snapshot(
    root: Path, *, output_path: str | Path, since: dt.date | None = None,
    deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None, output_language: str = "en",
) -> int:
    from . import source, state

    runtime_bundle = admit_deployment(root, deployment_override, site_config_override)
    _check_source(runtime_bundle)
    output = explicit_path(output_path)
    outside_deployment(output, runtime_bundle.directory)
    run_id = _new_run_id()
    with state.workspace_lock(state_dir(root)):
        state.start_run(
            state_dir(root), run_id, kind="extract-source",
            snapshot_path=str(output),
        )
        try:
            manifest = source.extract(
                runtime_bundle.site, runtime_bundle.directory, output, since=since,
                config_dir=runtime_bundle.connection_dir, output_language=output_language,
            )
            state.finish_run(
                state_dir(root), run_id, status="extracted",
                summary=manifest, snapshot_path=str(output),
                snapshot_max_ts=(
                    str(manifest["snapshot_max_ts"])
                    if manifest.get("snapshot_max_ts") is not None else None
                ),
            )
        except BaseException as error:
            state.finish_run(
                state_dir(root), run_id, status="failed",
                snapshot_path=str(output), error=str(error),
            )
            raise
    print(json.dumps({"snapshot": str(output), **manifest}, ensure_ascii=False))
    return 0


def run_source(
    root: Path, *, since: dt.date | None = None,
    snapshot_output: str | Path | None = None,
    deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None, limit: int | None = None,
    dry_run: bool = False, send: bool = False, output_language: str = "en",
) -> int:
    from . import source, state

    if dry_run and send:
        raise ValueError(_msg('ui.source_preview_send_conflict'))
    runtime_bundle = admit_deployment(root, deployment_override, site_config_override)
    _check_source(runtime_bundle)
    site = runtime_bundle.site
    if send:
        error = configuration_error(site)
        if error:
            raise ValueError(error)
    run_id = _new_run_id()
    snapshot = (
        explicit_path(snapshot_output)
        if snapshot_output else state_dir(root) / "snapshots" / run_id
    )
    outside_deployment(snapshot, runtime_bundle.directory)
    with state.workspace_lock(state_dir(root)):
        state.start_run(
            state_dir(root), run_id, kind="run-source",
            snapshot_path=str(snapshot),
        )
        manifest: dict[str, Any] | None = None
        source_stream: str | None = None
        try:
            manifest = source.extract(
                site, runtime_bundle.directory, snapshot, since=since,
                config_dir=runtime_bundle.connection_dir, output_language=output_language,
            )
            source_config = site.get("source", {})
            require_advance = (
                bool(source_config.get("require_snapshot_advance", True))
                if isinstance(source_config, Mapping) else True
            )
            maximum = manifest.get("snapshot_max_ts")
            transaction = runtime_bundle.transaction
            source_stream = _json_digest({
                "transaction": {
                    "id": transaction["id"],
                    "effective_date": transaction.get("effective_date"),
                },
                "source_identity_sha256": manifest["source_identity_sha256"],
            })
            previous_maximum = state.last_snapshot_max_ts(state_dir(root), source_stream)
            if not dry_run and require_advance and previous_maximum is not None:
                if maximum is None or str(maximum) <= previous_maximum:
                    raise ValueError(
                        "source snapshot has not advanced: last completed "
                        f"maximum {previous_maximum!r}, current {maximum!r}"
                    )

            snapshot_evidence = {"path": str(snapshot), **manifest}
            emitted, summary = _transform(
                root, runtime_bundle, snapshot,
                run_id=run_id, limit=limit, dry_run=dry_run,
                source_snapshot=snapshot_evidence, prune_absent=False,
            )
            print(json.dumps(summary, ensure_ascii=False))
            sent = failed = 0
            if send:
                sent, failed = _send_paths(
                    root, runtime_bundle, emitted,
                )
                print(json.dumps({"sent": sent, "failed": failed}))
            threshold = _failure_threshold(site)
            failure_count = int(summary["invalid"]) + failed
            ok = failure_count <= threshold
            status = (
                "failed" if not ok else
                "inspected" if dry_run else
                "partial" if limit is not None else
                "completed" if send else "transformed"
            )
            state.finish_run(
                state_dir(root), run_id, status=status,
                summary={
                    **summary, "sent": sent, "delivery_failed": failed,
                },
                snapshot_path=str(snapshot),
                snapshot_max_ts=(str(maximum) if maximum is not None else None),
                source_stream=source_stream,
            )
        except BaseException as error:
            state.finish_run(
                state_dir(root), run_id, status="failed",
                snapshot_path=str(snapshot),
                snapshot_max_ts=(
                    str(manifest["snapshot_max_ts"])
                    if manifest and manifest.get("snapshot_max_ts") is not None
                    else None
                ),
                error=str(error),
                source_stream=source_stream,
            )
            raise
    if not send and not dry_run:
        _say(_msg('ui.source_documents_not_delivered'))
    return 0 if ok else 2


def runtime_status(
    root: Path, *, deployment_override: str | Path | None = None,
) -> int:
    from . import state

    directory = deployment_directory(root, deployment_override)
    manifest = read_manifest(directory)
    outside_deployment(state_dir(root), directory)
    release, transaction = manifest["release"], manifest["transaction"]
    current = state.load_state(state_dir(root))
    out_dir = transaction_out_dir(root, release, transaction)
    outside_deployment(out_dir, directory)
    pending = 0
    committed = state.delivered_artifacts(state_dir(root))
    for sidecar_path in out_dir.glob("*.json") if out_dir.exists() else []:
        info = read_pending(sidecar_path.with_suffix(".xml"))
        if not _same_transaction(info["transaction"], transaction) or info["release"] != release["key"]:
            raise ValueError(_msg("ui.pending_bundle_mismatch", path=sidecar_path))
        if (info["state_key"], info["document_version"], info["fingerprint"]) in committed:
            continue
        disposition, _ = state.classify_loaded(
            current, info["state_key"], info["fingerprint"],
        )
        pending += disposition != "UNCHANGED"
    print(json.dumps({
        "delivered_documents": len(current.get("documents", {})),
        "pending_documents": pending,
        "recent_runs": state.recent_runs(state_dir(root), 5),
        "release": release.get("key"),
        "transaction": transaction.get("key"),
    }, ensure_ascii=False, indent=2))
    return 0


