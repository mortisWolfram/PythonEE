from __future__ import annotations

from shared.domain.exceptions import DomainError


class DeliveryError(DomainError):
    """Base class for delivery-domain rule violations."""


class DeliveryNotFoundError(DeliveryError):
    """Delivery aggregate is not present in the store."""


class DeliveryNotCompletableError(DeliveryError):
    """Requested completion transition is not allowed from the current state."""


class DeliveryNotAssignableError(DeliveryError):
    """Requested assignment transition is not allowed from the current state."""


class AccessDeniedError(DeliveryError):
    """Actor is not the courier assigned to this delivery."""


class CourierNotFoundError(DeliveryError):
    """Requested courier is not an active courier of the tenant."""


class InvalidAddressError(DeliveryError):
    """Delivery address violates the contract."""


class InvalidRecipientError(DeliveryError):
    """Delivery recipient name/phone violates the contract."""


class InvalidDeliveryItemError(DeliveryError):
    """Delivery item violates quantity/name invariants."""
