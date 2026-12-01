"""Who may call the API and how much: API keys per client and a rate limit.

API keys. Each client system (the mail filter, the stream consumer, ...) has its own key, so its traffic can be told apart in the metrics and its key can
be revoked without touching the others. They come from the environment (a Kubernetes Secret in the cluster, never from git):

    API_KEYS="mail-filter=4f9c...,certstream=a1b2..."

With no keys configured every request is refused (fail closed): a missing Secret must not turn into an open service.

Rate limit. A token bucket per client, counted in DOMAINS (not requests): checking 1000 domains costs 1000 times more than checking one. The bucket
holds up to one minute of quota and refills continuously. Over the limit the API answers 429 with Retry-After.

The limit lives in each replica's memory, so with N replicas a client can get up to N times the limit. That is acceptable here: it protects each replica
from being saturated by one client, and the global limit per client belongs in the Ingress (stage 7).
"""

from __future__ import annotations

import hmac
import math
import threading
import time
from collections.abc import Callable


def parse_api_keys(text: str | None) -> dict[str, str]:
    """"name=key,name=key" -> {key: name}. Raises ValueError if malformed."""
    keys: dict[str, str] = {}
    for item in (text or "").split(","):
        item = item.strip()
        if not item:
            continue
        
        name, sep, key = item.partition("=")
        name, key = name.strip(), key.strip()

        if not sep or not name or not key:
            raise ValueError("API_KEYS must look like name=key,name=key")
        
        if key in keys:
            raise ValueError(f"the key of {name} is repeated")
        
        keys[key] = name

    return keys


def client_for(api_key: str | None, keys: dict[str, str]) -> str | None:
    """Client name for an API key, or None. Constant-time comparison."""
    if not api_key:
        return None
    
    found = None
    for key, name in keys.items():
        if hmac.compare_digest(api_key.encode(), key.encode()):
            found = name

    return found


class RateLimiter:
    """Token bucket per client: `per_minute` domains, refilled continuously."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic):
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0  # tokens per second
        self.clock = clock
        self.buckets: dict[str, tuple[float, float]] = {}  # client -> (tokens, last time)
        self.lock = threading.Lock()  # sync endpoints run in a thread pool

    def take(self, client: str, cost: int) -> float:
        """Spends `cost` tokens. Returns 0 if allowed, else seconds to wait."""
        with self.lock:
            now = self.clock()
            tokens, last = self.buckets.get(client, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)

            if cost <= tokens:
                self.buckets[client] = (tokens - cost, now)
                return 0.0
            
            self.buckets[client] = (tokens, now)

            if cost > self.capacity:  # it will never fit: wait for a full bucket
                return math.ceil((self.capacity - tokens) / self.rate) or 1
            
            return math.ceil((cost - tokens) / self.rate) or 1
