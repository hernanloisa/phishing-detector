"""Tests for the predictor that the API and the stream consumer use."""

import pytest

from core.urls import normalize
from service.predictor import Predictor, check_hostname, resolve_version


def test_resolve_version_explicit(registry_with_model):
    registry, version = registry_with_model
    assert resolve_version(version, registry) == version


@pytest.mark.parametrize("requested", [None, "", "latest", "v19990101_000000"])
def test_resolve_version_refuses_missing_latest_or_unknown(registry_with_model, requested):
    registry, _ = registry_with_model
    with pytest.raises(RuntimeError):
        resolve_version(requested, registry)


def test_score_keeps_order_and_normalizes(registry_with_model):
    registry, version = registry_with_model
    predictor = Predictor.load(version, registry)
    results = predictor.score(["https://www.shop5.com/ayuda", "secure-login3.paypal-verify77.xyz"])
    assert [r["input"] for r in results] == ["https://www.shop5.com/ayuda", "secure-login3.paypal-verify77.xyz"]
    assert results[0]["hostname"] == "shop5.com"
    assert 0.0 <= results[0]["score"] <= 1.0
    assert results[0]["is_phishing"] is False
    assert results[1]["is_phishing"] is True


def test_invalid_domain_does_not_break_the_batch(registry_with_model):
    registry, version = registry_with_model
    results = Predictor.load(version, registry).score(["", "news4.com"])
    assert "error" in results[0] and "score" not in results[0]
    assert "score" in results[1]


def test_threshold_changes_only_the_verdict(registry_with_model):
    registry, version = registry_with_model
    predictor = Predictor.load(version, registry)
    strict = predictor.score(["news4.com"], threshold=0.0)[0]
    lenient = predictor.score(["news4.com"], threshold=1.01)[0]
    assert strict["score"] == lenient["score"]
    assert strict["is_phishing"] is True and lenient["is_phishing"] is False


def test_info_describes_the_loaded_version(registry_with_model):
    registry, version = registry_with_model
    info = Predictor.load(version, registry).info()
    assert info["version"] == version and info["algorithm"] == "lightgbm"
    assert set(info["test_metrics"]) == {"f1", "recall", "precision", "roc_auc"}


@pytest.mark.parametrize("raw", ["no es un dominio", "localhost", "-bad.com", "bad-.com",
                                 "a" * 64 + ".com", "google!.com", "x." * 130 + "com"])
def test_check_hostname_rejects_what_is_not_a_hostname(raw):
    with pytest.raises(ValueError):
        check_hostname(normalize(raw))


@pytest.mark.parametrize("raw", ["mail.google.com", "https://www.bancogalicia.com.ar/x",
                                 "dkim_1.example.org", "192.168.0.1", "xn--mercadolibr-ifb.com"])
def test_check_hostname_accepts_real_hostnames(raw):
    check_hostname(normalize(raw))
