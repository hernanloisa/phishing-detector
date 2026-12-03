"""Tests for the stream consumer: API retries and the WebSocket reader (local only)."""

import asyncio
import json

import httpx
import pytest
import websockets

from stream.consumer import read_stream, send_batch
from stream.pipeline import RecentSet

OK_BODY = {"summary": {"checked": 2, "phishing": 1, "legitimate": 1, "errors": 0}}


def _client(responses: list):
    """An httpx client whose API answers with `responses`, in order."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        answer = responses[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://api")
    return client, calls


def _send(responses, max_retries=3):
    client, calls = _client(responses)

    async def scenario():
        async with client:
            return await send_batch(client, ["a.com", "b.xyz"], max_retries,
                                    wait_for=lambda attempt: 0)

    return asyncio.run(scenario()), calls


def test_batch_is_sent_as_stream():
    result, calls = _send([httpx.Response(200, json=OK_BODY)])
    assert result == "ok"
    assert calls == [{"domains": ["a.com", "b.xyz"], "source": "stream"}]


def test_retries_after_429_and_503_then_succeeds():
    result, calls = _send([
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(503),
        httpx.ConnectError("api down"),
        httpx.Response(200, json=OK_BODY),
    ])
    assert result == "ok" and len(calls) == 4


def test_gives_up_after_max_retries():
    result, calls = _send([httpx.Response(503)] * 3, max_retries=2)
    assert result == "api_unavailable" and len(calls) == 3


@pytest.mark.parametrize("status", [401, 413, 422])
def test_client_errors_are_not_retried(status):
    result, calls = _send([httpx.Response(status)])
    assert result == "rejected" and len(calls) == 1


def test_reader_queues_new_domains_from_a_local_websocket():
    messages = [
        {"message_type": "dns_entries", "data": ["*.a.com", "a.com", "b.com"]},
        {"message_type": "heartbeat"},
        {"message_type": "dns_entries", "data": ["b.com", "c.com"]},
    ]

    async def certstream(ws):  # a fake certstream server on this machine
        for message in messages:
            await ws.send(json.dumps(message))
        await ws.wait_closed()

    async def scenario():
        async with websockets.serve(certstream, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            queue = asyncio.Queue()
            reader = asyncio.create_task(read_stream(f"ws://127.0.0.1:{port}", RecentSet(100), queue))
            names = [await asyncio.wait_for(queue.get(), 5) for _ in range(3)]
            reader.cancel()
            return names

    assert asyncio.run(scenario()) == ["a.com", "b.com", "c.com"]
