"""Tests for the model registry (versioning and comparison)."""

import re

import pandas as pd
import pytest

from core.dataset import build
from training import registry
from training.registry import list_versions, load_model, save_version
from training.train import train


@pytest.fixture(scope="module")
def trained():
    urls = [f"https://www.shop{i}.com" for i in range(150)]
    urls += [f"http://login{i}.paypal-verify{i}.xyz/a" for i in range(150)]
    dataframe, _ = build(pd.Series(urls), pd.Series([0] * 150 + [1] * 150), source="test")
    return train(dataframe, "logreg")


@pytest.fixture
def dataset_file(tmp_path):
    path = tmp_path / "combined_test.csv"
    path.write_text("hostname\nexample.com\n")
    return path


def test_first_version_has_no_previous(tmp_path, trained, dataset_file):
    model, results = trained
    meta = save_version(model, results, dataset_file, registry=tmp_path / "reg", reports_dir=tmp_path / "reports")
    assert re.fullmatch(r"v\d{8}_\d{6}", meta["version"])
    assert meta["comparison"]["previous_version"] is None
    folder = tmp_path / "reg" / meta["version"]
    assert (folder / "model.joblib").exists() and (folder / "metadata.json").exists()
    assert (tmp_path / "reports" / f"{meta['version']}.json").exists()
    assert hasattr(load_model(meta["version"], tmp_path / "reg"), "predict_proba")


def test_second_version_is_compared_with_the_first(tmp_path, trained, dataset_file, monkeypatch):
    model, results = trained
    reg = tmp_path / "reg"
    names = iter(["v20261130_100000", "v20261130_110000"])
    monkeypatch.setattr(registry, "version_name", lambda: next(names))
    first = save_version(model, results, dataset_file, registry=reg, reports_dir=None)
    second = save_version(model, results, dataset_file, registry=reg, reports_dir=None)
    assert list_versions(reg) == [first["version"], second["version"]]
    comparison = second["comparison"]
    assert comparison["previous_version"] == first["version"]
    assert comparison["same_dataset"] is True
    assert comparison["test_deltas"]["f1"] == 0 and comparison["improved_f1"] is False


def test_a_version_is_never_overwritten(tmp_path, trained, dataset_file, monkeypatch):
    model, results = trained
    monkeypatch.setattr(registry, "version_name", lambda: "v20261130_100000")
    save_version(model, results, dataset_file, registry=tmp_path / "reg", reports_dir=None)
    
    with pytest.raises(FileExistsError):
        save_version(model, results, dataset_file, registry=tmp_path / "reg", reports_dir=None)
