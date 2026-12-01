from __future__ import annotations

import asyncio

from bff_kit.sse import ServerSentEvent, event_stream


def test_sse_frame_encoding() -> None:
    event = ServerSentEvent(data='{"status":"shipped"}', event="status", id="3")

    assert event.encode() == 'event: status\nid: 3\ndata: {"status":"shipped"}\n\n'


async def test_event_stream_closes_on_none() -> None:
    queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()
    await queue.put(ServerSentEvent(data="one"))
    await queue.put(None)

    frames = [frame async for frame in event_stream(queue)]

    assert frames == ["data: one\n\n"]
