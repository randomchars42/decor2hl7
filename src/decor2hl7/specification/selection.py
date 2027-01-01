"""Workspace selection and exact ART-DECOR release discovery."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from ..cli_support import workspace_root
from ..i18n import Translator, message as _msg
from ..ui import out as _out, say as _say
from .workspace import (
    init_workspace,
    release_spec_dir,
    set_release,
    set_transaction,
    transaction_spec_dir,
)
from .workspace import load_settings, selected_release, selected_transaction


def _network(root: Path, ipv6_override: bool = False) -> tuple[str, str, bool, str]:
    from .retrieval.client import DEFAULT_API_BASE

    settings = load_settings(root)
    prefix = str(settings.get("prefix") or "aktin-")
    language = str(settings.get("language") or "de-DE")
    configured = bool((settings.get("network") or {}).get("ipv4", True))
    api_base = str((settings.get("api") or {}).get("base_url") or DEFAULT_API_BASE)
    return prefix, language, False if ipv6_override else configured, api_base


def cmd_init(args: argparse.Namespace) -> int:
    if args.recovery:
        from .recovery import init_recovery_workspace, read_recovery
        path = init_recovery_workspace(
            workspace_root(args), read_recovery(Path(args.recovery).expanduser()),
            args.prefix, args.language, args.output_language,
        )
    else:
        path = init_workspace(
            workspace_root(args), args.prefix, args.language, args.output_language
        )
    _say(Translator(args.output_language).text(
        "cli.workspace_initialized", path=path
    ))
    return 0


def _filter(rows: list[dict[str, str]], needle: str | None) -> list[dict[str, str]]:
    if not needle:
        return rows
    value = needle.casefold()
    return [row for row in rows if any(value in str(item).casefold() for item in row.values())]


def _print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Print a compact terminal table with visibly separated columns."""
    localized_headers = [
        (header) for header in headers
    ]
    widths = [len(header) for header in localized_headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    print("  ".join(
        header.ljust(widths[index])
        for index, header in enumerate(localized_headers)
    ))
    for row in rows:
        print("  ".join(
            value.ljust(widths[index]) for index, value in enumerate(row)
        ))


def cmd_list_versions(args: argparse.Namespace) -> int:
    from .retrieval.catalog import releases

    root = workspace_root(args)
    prefix, _, ipv4, api_base = _network(root, args.ipv6)
    rows = _filter(
        releases(prefix, ipv4=ipv4, base_url=api_base), args.filter
    )
    selected = load_settings(root).get("release") or {}
    table = [
        (row["key"], "*" if row["key"] == selected.get("key") else "",
         row["label"], row["date"], row["status"])
        for row in rows
    ]
    _print_table(("KEY", (_msg('ui.selected')), "LABEL", "RELEASE_DATE", (_msg('ui.status'))), table)
    if rows:
        _say((_msg('ui.select_with') + ' decor2hl7-spec set-version <KEY>'))
    return 0 if rows else 1


def cmd_set_version(args: argparse.Namespace) -> int:
    from .retrieval.catalog import releases, select_release

    root = workspace_root(args)
    prefix, _, ipv4, api_base = _network(root, args.ipv6)
    row = select_release(
        releases(prefix, ipv4=ipv4, base_url=api_base), args.identifier
    )
    set_release(root, row)
    _say(f"{_msg('ui.selected_release')} {row['key']} ({row['date']})")
    _say((_msg('ui.transaction_selection_cleared') + ' run `decor2hl7-spec list-transactions`'))
    return 0


def _transaction_rows(root: Path, ipv6: bool = False) -> list[dict[str, str]]:
    from .retrieval.catalog import transactions

    release = selected_release(root)
    prefix, language, ipv4, api_base = _network(root, ipv6)
    return transactions(
        prefix, str(release["date"]), language=language, ipv4=ipv4,
        base_url=api_base,
    )


def cmd_list_transactions(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    rows = _filter(_transaction_rows(root, args.ipv6), args.filter)
    selected = load_settings(root).get("transaction") or {}
    table = [
        (row["key"], "*" if row["key"] == selected.get("key") else "",
         row["version_label"], row["effective_date"], row["status"], row["name"], row["id"])
        for row in rows
    ]
    _print_table(("KEY", (_msg('ui.selected')), "VERSION", "EFFECTIVE_DATE", (_msg('ui.status')), "NAME", "OID"), table)
    if rows:
        _say((_msg('ui.select_with') + ' decor2hl7-spec set-transaction <KEY>'))
    return 0 if rows else 1


def cmd_set_transaction(args: argparse.Namespace) -> int:
    from .retrieval.catalog import select_transaction

    root = workspace_root(args)
    row = select_transaction(_transaction_rows(root, args.ipv6), args.identifier)
    set_transaction(root, row)
    _say(
        f"{_msg('ui.selected_transaction')} {row['key']} ({row['id']} @ {row['effective_date'] or 'dynamic'})"
    )
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    from .compile.extensions import load_extensions
    from .retrieval.fetch import fetch_spec
    from .retrieval.sources import load_source_hints

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    prefix, language, ipv4, api_base = _network(root, args.ipv6)
    result = fetch_spec(
        release_spec_dir(root, release),
        transaction_spec_dir(root, release, transaction),
        prefix=prefix,
        release=release,
        transaction=transaction,
        language=language,
        ipv4=ipv4,
        retry_missing=args.retry_missing,
        offline=args.offline,
        max_requests=args.max_requests,
        progress=_say,
        api_base=api_base,
        source_hints=load_source_hints(root / "config" / "sources.json"),
        cda_extensions=load_extensions(
            root / "config" / "cda-extensions.json", transaction
        ),
        cda_core=True,
        validation_packages=True,
    )
    closure = result["closure"]
    summary = closure.get("summary", {})
    _say(
        f"selected transaction fetch: {summary.get('ok', 0)} cached/ok, "
        f"{summary.get('missing', 0)} missing, "
        f"{summary.get('unavailable', 0)} unavailable, "
        f"{summary.get('waived', 0)} waived, "
        f"{summary.get('partial', 0)} partial, "
        f"{summary.get('error', 0)} errors"
    )
    _say(
        f"{_msg('ui.transaction_closure')} {len(closure.get('build_resources', []))} {_msg('ui.build_resources')}, {len(closure.get('evidence_resources', []))} {_msg('ui.evidence_resources')}"
    )
    if closure.get("truncated"):
        _say((_msg('ui.warning') + ' closure stopped at --max-requests; increase the limit and rerun fetch'))
    if closure.get("crawl_complete") and not closure.get("build_ready", True):
        for error in closure.get("readiness_errors", []):
            _say(f"{_msg('ui.error')} {error}")
    for warning in closure.get("degradation_warnings", []):
        _say(f"{_msg('ui.warning')} {warning}")
    if closure.get("errors"):
        for error in closure.get("errors", []):
            _say(f"{_msg('ui.error')} {error}")
    succeeded = (
        not closure.get("errors")
        and not closure.get("truncated")
        and closure.get("build_ready", True)
    )
    if getattr(args, "fail_on_degraded", False) and closure.get("degraded_resources"):
        _say((_msg('ui.error') + ' --fail-on-degraded rejected the degraded retrieval closure'))
        succeeded = False
    return 0 if succeeded else 2
