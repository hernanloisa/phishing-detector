"""Tests for the HTTP API, with a small model in a throwaway registry."""

import pytest
from fastapi.testclient import TestClient

from service.api import create_app

KEYS = {"test-key": "tests"}


@pytest.fixture()
def client(registry_with_model):
    registry, version = registry_with_model
    app = create_app(version, registry, default_threshold=0.5, max_batch=5, api_keys=KEYS)
    # runs the startup (model load); every request carries a valid key
    with TestClient(app, headers={"X-API-Key": "test-key"}) as test_client:
        yield test_client


def test_healthz_ok_with_the_version(client, registry_with_model):
    response = client.get("/healthz")
    assert response.status_code == 200 and response.json()["model_version"] == registry_with_model[1]


def test_healthz_503_when_the_model_cannot_load(registry_with_model):
    registry, _ = registry_with_model
    app = create_app("v19990101_000000", registry, api_keys=KEYS)
    with TestClient(app, headers={"X-API-Key": "test-key"}) as test_client:
        assert test_client.get("/healthz").status_code == 503
        assert test_client.post("/v1/check", json={"domains": ["a.com"]}).status_code == 503


def test_check_returns_one_result_per_domain_in_order(client):
    domains = ["news4.com", "secure-login3.paypal-verify77.xyz", "no es un dominio"]
    body = client.post("/v1/check", json={"domains": domains}).json()
    assert [result["input"] for result in body["results"]] == domains
    assert body["summary"] == {"checked": 3, "phishing": 1, "legitimate": 1, "errors": 1}
    assert body["threshold"] == 0.5


def test_check_uses_the_threshold_of_the_request(client):
    body = client.post("/v1/check", json={"domains": ["news4.com"], "threshold": 0.0}).json()
    assert body["threshold"] == 0.0 and body["results"][0]["is_phishing"] is True


@pytest.mark.parametrize("payload, status", [
    ({"domains": []}, 422),                              # empty batch
    ({"domains": ["a.com"] * 6}, 413),                   # over max_batch
    ({"domains": ["a.com"], "threshold": 1.5}, 422),     # threshold out of range
    ({"domains": ["x" * 3000 + ".com"]}, 422),           # absurdly long input
    ({"domain": "a.com"}, 422),                          # wrong field name
])
def test_check_rejects_bad_requests(client, payload, status):
    assert client.post("/v1/check", json=payload).status_code == status


def test_versions_lists_active_and_available(client, registry_with_model):
    body = client.get("/v1/versions").json()
    assert body["active"]["version"] == registry_with_model[1]
    assert registry_with_model[1] in body["available"]


def test_metrics_count_checks(client):
    client.post("/v1/check", json={"domains": ["news4.com"]})
    text = client.get("/metrics").text
    assert "phishing_checks_total" in text and "phishing_model_info" in text


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
def test_v1_needs_a_valid_api_key(registry_with_model, headers):
    registry, version = registry_with_model
    with TestClient(create_app(version, registry, api_keys=KEYS)) as anonymous:
        assert anonymous.post("/v1/check", json={"domains": ["a.com"]}, headers=headers).status_code == 401
        assert anonymous.get("/v1/versions", headers=headers).status_code == 401
        assert anonymous.get("/healthz").status_code == 200  # probes need no key


def test_no_keys_configured_means_closed(registry_with_model):
    registry, version = registry_with_model

    with TestClient(create_app(version, registry, api_keys={}), headers={"X-API-Key": "anything"}) as test_client:
        assert test_client.post("/v1/check", json={"domains": ["a.com"]}).status_code == 401


def test_rate_limit_counts_domains_per_client(registry_with_model):
    registry, version = registry_with_model
    app = create_app(version, registry, max_batch=5, rate_limit_per_minute=10, api_keys={"key-a": "a", "key-b": "b"})
    batch = {"domains": ["news1.com", "news2.com", "news3.com", "news4.com", "news5.com"]}

    with TestClient(app) as test_client:
        a = {"X-API-Key": "key-a"}
        assert test_client.post("/v1/check", json=batch, headers=a).status_code == 200
        assert test_client.post("/v1/check", json=batch, headers=a).status_code == 200
        over = test_client.post("/v1/check", json=batch, headers=a)
        assert over.status_code == 429 and int(over.headers["Retry-After"]) >= 1
        b = {"X-API-Key": "key-b"}  # another client still has its own quota
        assert test_client.post("/v1/check", json=batch, headers=b).status_code == 200


def test_rate_limit_must_fit_one_batch(registry_with_model):
    registry, version = registry_with_model
    
    with pytest.raises(ValueError):
        create_app(version, registry, max_batch=100, rate_limit_per_minute=10, api_keys=KEYS)
