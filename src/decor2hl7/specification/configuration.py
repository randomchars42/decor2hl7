"""Load reviewed specification and site inputs for the combined check."""
from __future__ import annotations

from pathlib import Path

from ..artifact_config import require_path, site_paths
from .bundle import cda_mapping_path
from .bundle import admit_mapping
from .contracts import ReviewedBundle, target_mapping
from ..contracts import dataset_model, cda_model, input_mapping, code_mapping, site_config
from ..workspace import selected_release, selected_transaction, transaction_model_dir, load_json


def load_reviewed_bundle(
    root: Path,
    cda_mapping_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
) -> ReviewedBundle:
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    _, csv_path, codes_path, site_path = site_paths(
        root, release, transaction, site_config_override
    )
    mapping_path = cda_mapping_path(
        root, release, transaction, cda_mapping_override
    )
    model_path, cda_path = model_dir / "model.json", model_dir / "cda.json"
    model = dataset_model(
        load_json(require_path(model_path, "run `decor2hl7 build`")), model_path,
    )
    cda = cda_model(
        load_json(require_path(cda_path, "run `decor2hl7 build`")), cda_path,
    )
    csv_mapping = input_mapping(
        load_json(require_path(csv_path, "run `decor2hl7 init-site-config`")), csv_path,
    )
    codes_mapping = code_mapping(
        load_json(require_path(codes_path, "run `decor2hl7 init-site-config`")), codes_path,
    )
    cda_mapping = target_mapping(
        load_json(require_path(mapping_path, "run `decor2hl7 init-cda-mapping`")), mapping_path,
    )
    site = site_config(
        load_json(require_path(site_path, "run `decor2hl7 init-site-config`")), site_path,
    )
    admit_mapping(mapping_path, release, transaction, model, cda)
    return ReviewedBundle(model, cda, csv_mapping, codes_mapping, cda_mapping, site)
