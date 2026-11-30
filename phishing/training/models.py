"""The algorithms the training service can use, as scikit-learn pipelines.

Every model is a Pipeline: the feature encoding travels inside the saved model, so the API only needs core.features and model.predict_proba.

  - numeric features: scaled for logistic regression (it is sensitive to scale), left as they are for tree models (they are not);
  -tld: one-hot encoded; TLDs seen fewer than MIN_TLD_COUNT times in training are grouped as "infrequent", and unknown ones at prediction time too.
"""

from __future__ import annotations

from lightgbm import LGBMClassifier
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from core.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES

MIN_TLD_COUNT = 50

DEFAULT_PARAMS = {
    "logreg": {"C": 1.0, "max_iter": 1000},
    "random_forest": {"n_estimators": 200, "max_depth": None, "min_samples_leaf": 1},
    "lightgbm": {"n_estimators": 300, "learning_rate": 0.1, "num_leaves": 31},
}


def _encoder(scale_numeric: bool) -> ColumnTransformer:
    tld = OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=MIN_TLD_COUNT)
    numeric = StandardScaler() if scale_numeric else "passthrough"
    
    return ColumnTransformer([("numeric", numeric, NUMERIC_FEATURES),("tld", tld, CATEGORICAL_FEATURES),])


def build_model(algorithm: str, params: dict | None = None, seed: int = 42) -> Pipeline:
    """Returns an untrained pipeline. params override DEFAULT_PARAMS[algorithm]."""
    if algorithm not in DEFAULT_PARAMS:
        raise ValueError(f"unknown algorithm {algorithm!r}; choose from {sorted(DEFAULT_PARAMS)}")
    
    p = {**DEFAULT_PARAMS[algorithm], **(params or {})}
    if algorithm == "logreg":
        classifier = LogisticRegression(random_state=seed, **p)
        return Pipeline([("encode", _encoder(scale_numeric=True)), ("classify", classifier)])
    
    if algorithm == "random_forest":
        classifier = RandomForestClassifier(random_state=seed, n_jobs=-1, **p)
    else:
        # Gradient boosting: trees are built one after another, each one
        # correcting the errors of the previous ones. verbose=-1 keeps it quiet.
        classifier = LGBMClassifier(random_state=seed, n_jobs=-1, verbose=-1, **p)
    return Pipeline([("encode", _encoder(scale_numeric=False)), ("classify", classifier)])
