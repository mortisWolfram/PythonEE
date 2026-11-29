from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True)
class ServerSentEvent:
    data: str
    event: str | None = None
    id: str | None = None
    retry: int | None = None

    def encode(self) -> str:
        lines: list[str] = []
        if self.event:
            lines.append(f"event: {self.event}")
        if self.id:
            lines.append(f"id: {self.id}")
        if self.retry is not None:
            lines.append(f"retry: {self.retry}")
        for line in self.data.splitlines() or [""]:
            lines.append(f"data: {line}")
        return "\n".join(lines) + "\n\n"


async def event_stream(
    queue: asyncio.Queue[ServerSentEvent | None],
    *,
    heartbeat_s: float = 15.0,
) -> AsyncIterator[str]:
    """Yield SSE frames; ``None`` closes the stream."""
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
        except TimeoutError:
            yield ": ping\n\n"
            continue
        if item is None:
            break
        yield item.encode()
