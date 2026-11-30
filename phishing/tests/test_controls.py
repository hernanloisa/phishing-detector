"""Tests for the control cases and their evaluation."""

from core.controls import MANDATORY_GROUP, evaluate, load_cases
from core.urls import normalize


def test_case_file_is_consistent():
    cases = load_cases()
    assert set(cases["group"]) == {"legit_subdomain", "legit_bare", "phishing_pattern"}
    assert set(cases["expected"]) == {0, 1}
    assert not cases["hostname"].duplicated().any()
    # Every mandatory case really has a subdomain, or it would not test the bias.
    subdomain_cases = cases[cases["group"] == MANDATORY_GROUP]["hostname"]
    assert all(normalize(hostname).subdomain for hostname in subdomain_cases)


def test_model_that_flags_every_subdomain_fails():
    # The structure shortcut: "has a subdomain -> phishing".
    result = evaluate(lambda X: (X["n_subdomains"] > 0).astype(float))
    assert result["groups"][MANDATORY_GROUP]["pct_flagged"] == 100.0
    assert not result["passed"]


def test_model_that_flags_nothing_passes_the_gate_but_misses_phishing():
    result = evaluate(lambda X: [0.0] * len(X))
    assert result["passed"]
    assert result["groups"]["phishing_pattern"]["correct"] == 0
