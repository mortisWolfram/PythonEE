from __future__ import annotations

from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shared.idempotency.model import ProcessedMessage
from shared.idempotency.store import IdempotencyStore


class PostgresIdempotencyStore(IdempotencyStore):
    """Idempotency store backed by ``processed_messages``.

    Each method opens its own short transaction from ``session_factory``
    and commits. This is the "post-handler" mode of deduplication, consistent
    with the current ``KafkaConsumer`` design (see its docstring).

    ``scope`` namespaces the deduplication. A message id is unique per
    publication, but the same event is consumed by several independent
    consumers (for example ``delivery.order-placed`` and
    ``notifications.order-placed``). Without a scope the first consumer would
    mark the id and the others would skip the event as a duplicate. The
    container passes one scope per consumer, so each of them deduplicates
    independently.

    A future iteration may introduce a transaction-scoped variant that shares
    the handler's UoW session so that aggregate write + idempotency insert
    commit atomically.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        scope: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._scope = scope

    def _key(self, message_id: UUID) -> UUID:
        if self._scope is None:
            return message_id
        return uuid5(NAMESPACE_URL, f"python-ee:{self._scope}:{message_id}")

    async def is_processed(self, message_id: UUID) -> bool:
        key = self._key(message_id)
        async with self._session_factory() as session:
            stmt = select(ProcessedMessage.message_id).where(
                ProcessedMessage.message_id == key
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none() is not None

    async def mark_processed(self, message_id: UUID) -> None:
        key = self._key(message_id)
        async with self._session_factory() as session:
            stmt = (
                pg_insert(ProcessedMessage)
                .values(message_id=key, processed_at=datetime.now(UTC))
                .on_conflict_do_nothing(index_elements=["message_id"])
            )
            await session.execute(stmt)
            await session.commit()
