from __future__ import annotations

from modules.orders.domain.exceptions import OrderError


class OrderCheckoutError(OrderError):
    """Checkout cannot be completed with the current catalog state."""


class ProductNotFoundError(OrderCheckoutError):
    """A requested product does not exist or is outside the tenant."""


class InsufficientStockError(OrderCheckoutError):
    """Requested quantity exceeds the available quantity."""


class CurrencyMismatchError(OrderCheckoutError):
    """Order items use different currencies."""
