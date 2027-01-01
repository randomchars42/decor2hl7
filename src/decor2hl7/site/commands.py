"""Validate user-authored site configuration and compile deployment."""
from __future__ import annotations

import argparse
from pathlib import Path

from ..cli_support import workspace_root
from ..lib.portable import portable_directory
from ..i18n import message as _msg
from ..ui import out as _out
from .configuration import load_site_bundle, validate_site_bundle


def cmd_check_site(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    portable = portable_directory(root, args.portable)
    bundle = load_site_bundle(root, portable, args.site_config)
    validate_site_bundle(bundle)
    _out(_msg("ui.configuration_ok"))
    return 0


def cmd_compile_deployment(args: argparse.Namespace) -> int:
    from .deployment import compile_deployment

    destination = Path(args.output).expanduser().resolve()
    compile_deployment(workspace_root(args), destination,
                       portable_override=args.portable, site_config_override=args.site_config)
    _out(_msg("cli.deployment_compiled", path=destination))
    return 0
