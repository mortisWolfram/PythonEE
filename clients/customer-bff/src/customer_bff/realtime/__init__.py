"""Realtime building blocks: order status hub and Kafka event handler."""

from customer_bff.realtime.consumer import EVENT_TYPE, OrderStatusEventHandler
from customer_bff.realtime.hub import HubKey, OrderStatusHub

__all__ = ["EVENT_TYPE", "HubKey", "OrderStatusEventHandler", "OrderStatusHub"]
