"""Builds the domain-level training dataset from labeled URLs.

The model never sees full URLs: every row is a normalized hostname (see core.urls). Training uses this module directly, so the same cleaning
 rules apply locally and in the cloud.

Cleaning rules (documented in docs/tfi/01-datos-y-sesgo.md, section 6):
  1. URLs that cannot be normalized are dropped.
  2. Duplicates are removed: one row per hostname and label.
  3. Hostnames that appear with both labels are dropped (contradictory).
  4. Registrable domains that appear with both labels are kept but flagged: they are real cases (phishing hosted under a legitimate domain) 
  and the flag lets training measure them separately. The train/test split groups every hostname by registrable domain anyway, so no domain 
  is on both sides.
"""

from __future__ import annotations

import pandas as pd

from core.urls import normalize

COLUMNS = [
    "hostname",
    "registrable_domain",
    "subdomain",
    "suffix",
    "is_ip",
    "is_phishing",
    "registrable_in_both_classes",
    "source",
]


def build(urls: pd.Series, is_phishing: pd.Series, source: str) -> tuple[pd.DataFrame, dict]:
    """Returns the cleaned dataset and the count of rows removed at each step.

    urls: full URLs or bare domains. is_phishing: 1 for phishing, 0 for legitimate.
    """
    stats = {"input_rows": int(len(urls))}

    rows = []
    for url, label in zip(urls.astype(str), is_phishing.astype(int)):
        try:
            n = normalize(url)
        except ValueError:
            continue
        rows.append({**n.to_dict(), "is_phishing": label})
    dataframe = pd.DataFrame(rows, columns=COLUMNS[:6])
    stats["dropped_unparseable"] = stats["input_rows"] - len(dataframe)

    before = len(dataframe)
    dataframe = dataframe.drop_duplicates(subset=["hostname", "is_phishing"])
    stats["dropped_duplicates"] = before - len(dataframe)

    labels_per_host = dataframe.groupby("hostname")["is_phishing"].transform("nunique")
    stats["dropped_hostname_in_both_classes"] = int((labels_per_host > 1).sum())
    dataframe = dataframe[labels_per_host == 1].copy()

    labels_per_reg = dataframe.groupby("registrable_domain")["is_phishing"].transform("nunique")
    dataframe["registrable_in_both_classes"] = labels_per_reg > 1
    dataframe["source"] = source
    dataframe = dataframe[COLUMNS].sort_values(["is_phishing", "hostname"]).reset_index(drop=True)

    stats.update({
        "output_rows": int(len(dataframe)),
        "legitimate": int((dataframe["is_phishing"] == 0).sum()),
        "phishing": int(dataframe["is_phishing"].sum()),
        "pct_phishing": round(100 * float(dataframe["is_phishing"].mean()), 2),
        "unique_registrable_domains": int(dataframe["registrable_domain"].nunique()),
        "rows_with_registrable_in_both_classes": int(dataframe["registrable_in_both_classes"].sum()),
    })
    return dataframe, stats
