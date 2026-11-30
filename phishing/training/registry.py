"""Model registry: every training run becomes a version that is never overwritten.

A version is a folder named after the course convention, vYYYYMMDD_HHMMSS:

    registry/v20261130_143500/
        model.joblib      the fitted pipeline (encoding + classifier)
        metadata.json     what was trained, on which data, how long it took,its metrics, its control cases and the comparison with the previous version

The registry is a local folder for now (not in git: models can weigh hundreds of MB). In the cloud stage the same layout goes to a Cloud Storage bucket.
A copy of each metadata.json is kept in docs/tfi/reportes/versiones/, which is in git, so the history of versions is part of the repository.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib

from core.controls import CASES_FILE
from core.features import BRANDS, FEATURE_COLUMNS, OFFICIAL_LABELS, SUSPICIOUS_WORDS

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_DIR = REPO_ROOT / "registry"
VERSIONS_REPORT_DIR = REPO_ROOT / "docs" / "tfi" / "reportes" / "versiones"
COMPARED_METRICS = ("accuracy", "precision", "recall", "f1", "roc_auc")


def sha256(path: Path) -> str:
    hash = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            hash.update(chunk)
    return hash.hexdigest()


def version_name(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("v%Y%m%d_%H%M%S")


def list_versions(registry: Path = REGISTRY_DIR) -> list[str]:
    """Versions with a metadata.json, oldest first (the names sort by date)."""
    if not registry.exists():
        return []
    
    return sorted(path.parent.name for path in registry.glob("v*/metadata.json"))


def load_metadata(version: str, registry: Path = REGISTRY_DIR) -> dict:
    return json.loads((registry / version / "metadata.json").read_text())


def load_model(version: str, registry: Path = REGISTRY_DIR):
    return joblib.load(registry / version / "model.joblib")


def compare(current: dict, previous: dict | None) -> dict:
    """Test metrics of this version minus those of the previous one.

    The comparison is only fair on the same dataset (same test split), so it says whether the dataset hash matches.
    """
    if previous is None:
        return {"previous_version": None}
    
    deltas = {
        metrics: round(current["results"]["test"][metrics] - previous["results"]["test"][metrics], 4)
        for metrics in COMPARED_METRICS
        if current["results"]["test"].get(metrics) is not None
        and previous["results"]["test"].get(metrics) is not None
    }
    return {
        "previous_version": previous["version"],
        "previous_algorithm": previous["results"]["algorithm"],
        "same_dataset": current["dataset"]["sha256"] == previous["dataset"]["sha256"],
        "test_deltas": deltas,
        "improved_f1": deltas.get("f1", 0) > 0,
        "controls_passed": current["results"]["controls"]["passed"],
    }


def save_version(model, results: dict, dataset_path: Path, registry: Path = REGISTRY_DIR,
                 reports_dir: Path | None = VERSIONS_REPORT_DIR) -> dict:
    """Saves model and metadata as a new version and returns the metadata."""
    existing = list_versions(registry)
    previous = load_metadata(existing[-1], registry) if existing else None

    version = version_name()
    folder = registry / version
    folder.mkdir(parents=True, exist_ok=False)  # never overwrite a version
    joblib.dump(model, folder / "model.joblib")

    metadata = {
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": {"file": Path(dataset_path).name, "sha256": sha256(dataset_path)},
        "features": {
            "columns": FEATURE_COLUMNS,
            "brands": len(BRANDS),
            "official_labels": len(OFFICIAL_LABELS),
            "suspicious_words": len(SUSPICIOUS_WORDS),
        },
        "control_cases": {"file": CASES_FILE.name, "sha256": sha256(CASES_FILE)},
        "model_file": {"file": "model.joblib", "size_kb": round((folder / "model.joblib").stat().st_size / 1024, 1)},
        "results": results,
    }
    metadata["comparison"] = compare(metadata, previous)

    text = json.dumps(metadata, indent=2, ensure_ascii=False)
    (folder / "metadata.json").write_text(text)
    if reports_dir is not None:
        reports_dir.mkdir(parents=True, exist_ok=True)
        (reports_dir / f"{version}.json").write_text(text)

    return metadata
