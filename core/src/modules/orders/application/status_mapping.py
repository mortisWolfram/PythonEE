"""Translation between internal order statuses and the public wire format.

The domain keeps the persisted status names (``created``), while the public
BFF contract exposes a slightly different enum (``new``). All translation
lives in the application layer so the domain stays wire-agnostic.
"""

from __future__ import annotations

from modules.orders.domain.value_objects import OrderStatus

_WIRE_BY_STATUS: dict[OrderStatus, str] = {
    OrderStatus.CREATED: "new",
    OrderStatus.PARTIALLY_SHIPPED: "partially_shipped",
    OrderStatus.SHIPPED: "shipped",
}

_STATUS_BY_WIRE: dict[str, OrderStatus] = {
    wire: status for status, wire in _WIRE_BY_STATUS.items()
}


def to_wire(status: OrderStatus) -> str:
    """Return the public status for an internal one."""
    try:
        return _WIRE_BY_STATUS[status]
    except KeyError as exc:
        raise ValueError(f"unsupported order status: {status!r}") from exc


def to_db_filter(wire_status: str) -> OrderStatus | None:
    """Map a wire status filter to the internal status stored in the DB.

    ``delivered`` exists in the public enum but is not implemented in this
    phase; it maps to ``None`` so the caller can return an empty page instead
    of matching unrelated rows.
    """
    if wire_status == "delivered":
        return None
    try:
        return _STATUS_BY_WIRE[wire_status]
    except KeyError as exc:
        raise ValueError(f"unknown order status: {wire_status!r}") from exc
