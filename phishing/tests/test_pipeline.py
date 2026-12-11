"""Tests for the stream consumer's logic (no network)."""

import asyncio

import pytest

from stream.pipeline import RecentSet, accept, clean, load_known, take_batch


@pytest.mark.parametrize("raw, expected", [
    ("*.Example.COM", "example.com"),
    ("www.example.com.", "example.com"),
    ("  mail.example.com ", "mail.example.com"),
    ("*.", None),
    ("", None),
])
def test_clean(raw, expected):
    assert clean(raw) == expected


def test_recent_set_remembers_and_forgets_the_oldest():
    recent = RecentSet(max_size=2)
    assert recent.seen("a") is False
    assert recent.seen("b") is False
    assert recent.seen("a") is True    # "a" is now the most recent
    assert recent.seen("c") is False   # evicts "b", the least recently seen
    assert len(recent) == 2
    assert recent.seen("b") is False   # forgotten
    assert recent.seen("a") is False   # evicted when "b" came back


def test_accept_skips_known_repeated_and_invalid_and_counts_a_full_queue():
    queue = asyncio.Queue(maxsize=2)
    names = ["*.a.com", "x.a.com",        # same registrable domain: checked once
             "host.aws.dev",              # known registrable domain
             "no es un dominio",          # not a hostname
             "b.com", "c.com"]            # new, but the queue holds only two
    counts = accept(names, RecentSet(100), queue, known=frozenset({"aws.dev"}))
    assert counts == {"received": 6, "invalid": 1, "known": 1, "duplicate": 1,
                      "queued": 2, "queue_full": 1}
    assert [queue.get_nowait(), queue.get_nowait()] == ["a.com", "b.com"]


def test_load_known(tmp_path):
    path = tmp_path / "known.txt"
    path.write_text("aws.dev\nazure.com\n\n")
    assert load_known(path) == frozenset({"aws.dev", "azure.com"})
    assert load_known(tmp_path / "missing.txt") == frozenset()


def test_take_batch_by_size_and_by_time():
    async def scenario():
        queue = asyncio.Queue()
        for i in range(5):
            queue.put_nowait(f"d{i}.com")
        full = await take_batch(queue, size=3, wait=10)       # does not wait: size reached
        partial = await take_batch(queue, size=10, wait=0.05)  # only 2 left: returns on time
        return full, partial

    full, partial = asyncio.run(scenario())
    assert full == ["d0.com", "d1.com", "d2.com"]
    assert partial == ["d3.com", "d4.com"]


# --- stage 11: the consumer's CPU optimizations -------------------------------

def test_is_ip_fast_path_keeps_the_same_answers():
    from core.urls import _is_ip
    for host, expected in [("1.2.3.4", True), ("::1", True), ("2001:db8::1", True),
                           ("example.com", False), ("1.2.3.4.nip.io", False),
                           ("999.1.1.1", False), ("xn--bcher-kva.example", False)]:
        assert _is_ip(host) is expected, host


def test_lookup_is_cached_and_matches_normalize():
    from stream.pipeline import lookup
    lookup.cache_clear()
    assert lookup("login.secure-bank.example.com") == ("login.secure-bank.example.com", "example.com")
    assert lookup("login.secure-bank.example.com") == ("login.secure-bank.example.com", "example.com")
    assert lookup.cache_info().hits == 1
    assert lookup("not a hostname") is None
