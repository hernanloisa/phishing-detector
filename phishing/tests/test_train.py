"""Tests for the training service on a small synthetic dataset."""

import random

import pandas as pd
import pytest

from core.controls import load_cases
from core.dataset import build
from training.models import build_model
from training.train import train


@pytest.fixture(scope="module")
def dataset():
    rnd = random.Random(0)
    words = ["shop", "news", "music", "travel", "school", "garden", "cars", "books"]
    urls, labels = [], []
    for i in range(300):
        urls.append(f"https://www.{rnd.choice(words)}{i}.com")
        labels.append(0)
        urls.append(f"http://secure-login{i}.paypal-verify{rnd.randint(0, 9999)}.xyz/a")
        labels.append(1)

    # Two control hostnames that must be removed before training.
    urls += ["mail.google.com", "paypal-secure-login.com"]
    labels += [0, 1]
    dataframe, _ = build(pd.Series(urls), pd.Series(labels), source="test")
    return dataframe


@pytest.mark.parametrize("algorithm", ["logreg", "random_forest", "lightgbm"])
def test_train_returns_model_and_results(dataset, algorithm):
    params = {"n_estimators": 10} if algorithm in ("random_forest", "lightgbm") else None
    model, results = train(dataset, algorithm, params)
    assert results["rows"]["excluded_control_hostnames"] == 2
    assert results["rows"]["train"] + results["rows"]["test"] == results["rows"]["total"]
    assert results["test"]["accuracy"] > 0.9  # the synthetic classes are easy to tell apart
    assert set(results["timings"]) >= {"features_seconds", "split_seconds", "train_seconds"}
    assert "passed" in results["controls"]
    assert hasattr(model, "predict_proba")


def test_unknown_algorithm():
    with pytest.raises(ValueError):
        build_model("svm")


def test_control_hostnames_never_reach_training(dataset):
    controls = set(load_cases()["hostname"])
    assert controls & set(dataset["hostname"])  # the fixture does contain some
    _, r = train(dataset, "logreg")
    assert r["rows"]["total"] == len(dataset) - len(controls & set(dataset["hostname"]))
