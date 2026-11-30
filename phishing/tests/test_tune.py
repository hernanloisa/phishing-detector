"""Tests for the cross-validated hyperparameter search."""

import pandas as pd

from core.dataset import build
from training.tune import cross_validate


def _dataset():
    urls = [f"https://www.shop{i}.com" for i in range(150)]
    urls += [f"http://login{i}.paypal-verify{i}.xyz/a" for i in range(150)]
    dataframe, _ = build(pd.Series(urls), pd.Series([0] * 150 + [1] * 150), source="test")
    return dataframe


def test_cross_validation_tries_every_combination_and_picks_the_best():
    grid = {"n_estimators": [5], "max_depth": [2, None]}
    cv_results = cross_validate(_dataset(), "random_forest", grid)
    assert cv_results["folds"] == 5
    assert len(cv_results["table"]) == 2
    assert cv_results["best_params"] in [row["params"] for row in cv_results["table"]]
    best = max(row["mean_f1"] for row in cv_results["table"])
    assert [result["mean_f1"] for result in cv_results["table"] if result["params"] == cv_results["best_params"]][0] == best
