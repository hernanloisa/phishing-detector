"""Tests for the exploration helpers used to measure the dataset bias."""

from analysis.explore import defang, url_format


def test_url_format_homepage_with_https_and_www():
    format = url_format("https://www.example.com")
    assert format["is_https"] and format["has_www"] and format["https_www_only"]
    assert not format["has_path"] and not format["has_query"]


def test_url_format_trailing_slash_is_still_homepage():
    assert url_format("https://www.example.com/")["https_www_only"]


def test_url_format_path_and_query():
    format = url_format("http://example.com/a/b/login.php?id=3")
    assert not format["is_https"] and not format["has_www"] and not format["https_www_only"]
    assert format["has_path"] and format["has_query"]
    assert format["path_depth"] == 3


def test_url_format_broken_url_does_not_crash():
    format = url_format("https://[::1")
    assert not format["has_path"] and not format["https_www_only"]


def test_defang_makes_url_unclickable():
    assert defang("https://bad.example.com/x") == "hxxps://bad[.]example[.]com/x"
