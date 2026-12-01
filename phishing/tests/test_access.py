"""Tests for API keys and the per-client rate limit."""

import pytest

from service.access import RateLimiter, client_for, parse_api_keys


def test_parse_api_keys():
    assert parse_api_keys("mail-filter=abc, certstream=def") == {"abc": "mail-filter", "def": "certstream"}
    assert parse_api_keys("") == {} and parse_api_keys(None) == {}


@pytest.mark.parametrize("text", ["abc", "=abc", "mail=", "a=k,b=k"])
def test_parse_api_keys_rejects_malformed(text):
    with pytest.raises(ValueError):
        parse_api_keys(text)


def test_client_for():
    keys = {"abc": "mail-filter"}
    assert client_for("abc", keys) == "mail-filter"
    assert client_for("abd", keys) is None
    assert client_for(None, keys) is None and client_for("abc", {}) is None


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_rate_limiter_spends_refills_and_separates_clients():
    clock = FakeClock()
    limiter = RateLimiter(per_minute=60, clock=clock)  # 1 domain per second
    assert limiter.take("a", 60) == 0          # a full minute at once
    assert limiter.take("a", 1) == 1           # empty: wait one second
    assert limiter.take("b", 10) == 0          # other client, own bucket
    clock.now += 10
    assert limiter.take("a", 10) == 0          # refilled 10 in 10 seconds
    assert limiter.take("a", 5) == 5


def test_rate_limiter_cost_over_capacity_never_fits():
    clock = FakeClock()
    limiter = RateLimiter(per_minute=60, clock=clock)
    assert limiter.take("a", 100) > 0
