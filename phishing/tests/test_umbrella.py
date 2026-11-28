"""Tests for the selection of legitimate subdomains from Umbrella."""

import pandas as pd

from analysis.add_umbrella import normalize_names, select_subdomains
from core.dataset import COLUMNS, build

BASE, _ = build(
    pd.Series([
        "https://www.google.com",          # legitimate
        "https://www.example.org",         # legitimate
        "https://www.mixed.com",           # legitimate...
        "http://login.mixed.com/verify",   # ...and phishing on the same domain
        "http://evil-login.xyz/a",         # phishing
    ]),
    pd.Series([0, 0, 0, 1, 1]),
    source="test",
)


def _umbrella(names):
    return normalize_names(pd.DataFrame({"rank": range(1, len(names) + 1), "name": names}))


def test_keeps_only_subdomains_of_legitimate_domains():
    urls = _umbrella(["mail.google.com", "google.com", "cdn.unknown.net", "www.evil-login.xyz"])
    out = select_subdomains(urls, BASE, per_domain=5)
    assert list(out["hostname"]) == ["mail.google.com"]
    assert list(out.columns) == COLUMNS
    assert (out["is_phishing"] == 0).all() and (out["source"] == "umbrella").all()


def test_excludes_domains_that_also_have_phishing():
    urls = _umbrella(["shop.mixed.com", "docs.example.org"])
    out = select_subdomains(urls, BASE, per_domain=5)
    assert list(out["hostname"]) == ["docs.example.org"]


def test_skips_hostnames_already_in_the_dataset():
    urls = _umbrella(["login.mixed.com", "www.google.com", "maps.google.com"])
    out = select_subdomains(urls, BASE, per_domain=5)
    assert list(out["hostname"]) == ["maps.google.com"]


def test_per_domain_limit_keeps_the_most_popular():
    urls = _umbrella(["a.google.com", "b.google.com", "c.google.com", "d.example.org"])
    out = select_subdomains(urls, BASE, per_domain=2)
    assert sorted(out["hostname"]) == ["a.google.com", "b.google.com", "d.example.org"]
