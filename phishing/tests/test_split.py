"""Tests for the train/test split grouped by registrable domain."""

import pandas as pd

from core.split import grouped_split

def _dataset(n_domains=200):
    rows = []
    for i in range(n_domains):
        label = int(i % 3 == 0)  # one domain in three is phishing
        for sub in ("", "mail.", "shop."):
            rows.append({"hostname": f"{sub}site{i}.com",
                         "registrable_domain": f"site{i}.com", "is_phishing": label})
            
    return pd.DataFrame(rows)


def test_no_registrable_domain_on_both_sides():
    dataframe = _dataset()
    train, test = grouped_split(dataframe)
    train_domains = set(dataframe.iloc[train]["registrable_domain"])
    test_domains = set(dataframe.iloc[test]["registrable_domain"])
    assert train_domains.isdisjoint(test_domains)
    assert len(train) + len(test) == len(dataframe)


def test_about_twenty_percent_and_same_class_share():
    dataframe = _dataset()
    train, test = grouped_split(dataframe)
    assert 0.15 <= len(test) / len(dataframe) <= 0.25
    share = dataframe["is_phishing"].mean()
    assert abs(dataframe.iloc[test]["is_phishing"].mean() - share) < 0.05


def test_same_seed_same_split():
    dataframe = _dataset()
    assert (grouped_split(dataframe)[1] == grouped_split(dataframe)[1]).all()
