from __future__ import annotations

from abc import abstractmethod

from modules.delivery.domain.repository import (
    DeliveryProjectionRepository,
    DeliveryRepository,
)
from shared.application.unit_of_work import UnitOfWork
from shared.outbox.repository import OutboxRepository


class DeliveryUnitOfWork(UnitOfWork):
    """Transaction boundary for deliveries, order snapshots and the outbox."""

    @property
    @abstractmethod
    def deliveries(self) -> DeliveryRepository: ...

    @property
    @abstractmethod
    def projections(self) -> DeliveryProjectionRepository: ...

    @property
    @abstractmethod
    def outbox(self) -> OutboxRepository: ...
