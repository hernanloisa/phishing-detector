"""Tests for the cleaning rules of the domain-level dataset."""

import pandas as pd

from core.dataset import COLUMNS, build


def _build(rows):
    urls = pd.Series([url for url, _ in rows])
    labels = pd.Series([label for _, label in rows])
    return build(urls, labels, source="test")


def test_duplicates_collapse_to_one_hostname():
    dataframe, stats = _build([
        ("https://www.example.com", 0),
        ("http://example.com/another-page", 0),
        ("example.com", 0),
    ])
    assert list(dataframe["hostname"]) == ["example.com"]
    assert stats["dropped_duplicates"] == 2


def test_hostname_with_both_labels_is_dropped():
    dataframe, stats = _build([
        ("https://www.conflict.com", 0),
        ("http://conflict.com/login", 1),
        ("https://www.clean.com", 0),
    ])
    assert list(dataframe["hostname"]) == ["clean.com"]
    assert stats["dropped_hostname_in_both_classes"] == 2


def test_registrable_in_both_classes_is_kept_and_flagged():
    dataframe, _ = _build([
        ("https://www.site.com", 0),
        ("http://account.site.com/verify", 1),
        ("https://www.other.com", 0),
    ])
    flagged = dataframe.set_index("hostname")["registrable_in_both_classes"]
    assert flagged["site.com"] and flagged["account.site.com"]
    assert not flagged["other.com"]


def test_unparseable_urls_are_dropped():
    dataframe, stats = _build([("http://", 1), ("https://www.ok.com", 0)])
    assert list(dataframe["hostname"]) == ["ok.com"]
    assert stats["dropped_unparseable"] == 1


def test_output_columns_and_counts():
    dataframe, stats = _build([("https://www.a.com", 0), ("http://b.xyz/login", 1)])
    assert list(dataframe.columns) == COLUMNS
    assert stats["output_rows"] == 2
    assert stats["legitimate"] == 1 and stats["phishing"] == 1
    assert set(dataframe["source"]) == {"test"}
