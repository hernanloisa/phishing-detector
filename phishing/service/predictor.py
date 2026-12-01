"""Scores domains with one version of the model registry. No HTTP here.

The API (service/api.py) is a thin layer over this class, so the prediction logic can be tested and reused (the stream consumer of stage 5 uses it too)
without starting a web server.

    predictor = Predictor.load("v20261130_211552")
    predictor.score(["login-paypal-verify.xyz", "mail.google.com"])

What happens to each domain:
  1. core.urls.normalize: same normalization as the training data (drops scheme, www, port and path), then check_hostname. A domain that is not
     a valid hostname is not scored: it comes back with an "error" and the rest of the batch goes on.
  2. core.features.extract: the same 16 features used in training.
  3. One predict_proba call for the whole batch (much faster than one call per domain).

The score is the model probability of phishing. The verdict uses a threshold that the caller can change: each client decides how much a false alarm costs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from core.features import FEATURE_COLUMNS, extract
from core.urls import normalize
from training.registry import REGISTRY_DIR, list_versions, load_metadata, load_model

DEFAULT_THRESHOLD = 0.5
MAX_HOSTNAME_LENGTH = 253
# DNS labels: letters, digits and hyphens, 1-63 chars, no hyphen at the ends.
# "_" is accepted because it shows up in real subdomains.
_LABEL = r"(?!-)[a-z0-9_-]{1,63}(?<!-)"
_HOSTNAME = re.compile(rf"{_LABEL}(\.{_LABEL})+")


def check_hostname(n) -> None:
    """normalize() is lenient (it was built to read a dataset); the API is not.

    Raises ValueError for anything that cannot be a public hostname: spaces, symbols, a single label like "localhost", or more than 253 characters.
    """
    if n.is_ip:
        return
    if len(n.hostname) > MAX_HOSTNAME_LENGTH or not _HOSTNAME.fullmatch(n.hostname):
        raise ValueError(f"not a valid hostname: {n.hostname!r}")


def resolve_version(requested: str | None, registry: Path = REGISTRY_DIR) -> str:
    """The version must be given explicitly and must exist in the registry.

    There is no "latest" on purpose, for the same reason images are never deployed with the :latest tag: two replicas started at different times
    could load different models, and an environment could not be recreated.
    """
    if not requested:
        raise RuntimeError("an explicit model version is required, e.g. v20261130_211552")
    
    if requested not in list_versions(registry):
        raise RuntimeError(f"version {requested} not found in {registry}")
    
    return requested


@dataclass
class Predictor:
    version: str
    model: object
    metadata: dict

    @classmethod
    def load(cls, version: str, registry: Path = REGISTRY_DIR) -> "Predictor":
        version = resolve_version(version, registry)
        metadata = load_metadata(version, registry)
        # A model trained with other features would get columns it never saw.
        trained_with = metadata["features"]["columns"]
        if trained_with != FEATURE_COLUMNS:
            raise RuntimeError(
                f"version {version} was trained with other features: {trained_with}"
            )
        return cls(version, load_model(version, registry), metadata)

    def info(self) -> dict:
        results = self.metadata["results"]
        return {
            "version": self.version,
            "algorithm": results["algorithm"],
            "created_at": self.metadata["created_at"],
            "dataset": self.metadata["dataset"]["file"],
            "test_metrics": {metric: results["test"].get(metric)
                             for metric in ("f1", "recall", "precision", "roc_auc")},
            "controls_passed": results["controls"]["passed"],
        }

    def score(self, domains: list[str], threshold: float = DEFAULT_THRESHOLD) -> list[dict]:
        """One result per input domain, in the same order."""
        results, rows, positions = [], [], []
        for raw in domains:
            try:
                normalizedUrl = normalize(raw)
                check_hostname(normalizedUrl)
            except ValueError as exc:
                results.append({"input": raw, "error": f"invalid domain: {exc}"})
                continue
            results.append({"input": raw, "hostname": normalizedUrl.hostname,
                            "registrable_domain": normalizedUrl.registrable_domain})
            rows.append(extract(normalizedUrl))
            positions.append(len(results) - 1)

        if rows:
            features = pd.DataFrame(rows)[FEATURE_COLUMNS]
            probabilities = self.model.predict_proba(features)[:, 1]
            for position, probability in zip(positions, probabilities):
                score = round(float(probability), 4)
                results[position]["score"] = score
                results[position]["is_phishing"] = score >= threshold
        return results
