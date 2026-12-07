from __future__ import annotations

import asyncio
from collections.abc import Callable

import structlog
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from modules.catalog.application.handlers import CreateProductHandler
from modules.catalog.application.query_handlers import (
    GetProductHandler,
    GetProductsByIdsHandler,
    ListProductsHandler,
)
from modules.catalog.infrastructure.unit_of_work import (
    SQLAlchemyProductUnitOfWork,
)
from modules.catalog.presentation.kafka_consumer import (
    build_catalog_create_product_consumer,
)
from modules.delivery.application.handlers import (
    AssignCourierHandler,
    MarkDeliveredHandler,
    OrderPlacedProjectionHandler,
    OrderShippedProjectionHandler,
)
from modules.delivery.application.query_handlers import (
    GetDeliveryHandler,
    ListDeliveriesHandler,
)
from modules.delivery.domain.entities import Delivery
from modules.delivery.infrastructure.assignment_sweeper import (
    DeliveryAssignmentSweeper,
)
from modules.delivery.infrastructure.courier_directory import (
    IdentityCourierDirectory,
)
from modules.delivery.infrastructure.unit_of_work import (
    SQLAlchemyDeliveryUnitOfWork,
)
from modules.delivery.presentation.kafka_consumer import (
    build_delivery_mark_delivered_consumer,
    build_delivery_order_placed_consumer,
    build_delivery_order_shipped_consumer,
)
from modules.identity.application.query_handlers import ListActiveCouriersHandler
from modules.identity.infrastructure.unit_of_work import SQLAlchemyIdentityUnitOfWork
from modules.notifications.application.sink import LogSink, NotificationSink
from modules.notifications.presentation.kafka_consumer import (
    build_order_placed_consumer,
    build_order_shipped_consumer,
)
from modules.orders.application.handlers import (
    CreateOrderHandler,
    OrderDeliveryCompletedHandler,
    ShipOrderHandler,
)
from modules.orders.application.query_handlers import (
    GetOrderHandler,
    ListOrdersHandler,
)
from modules.orders.infrastructure.catalog_adapter import CatalogProductAdapter
from modules.orders.infrastructure.unit_of_work import (
    SQLAlchemyOrderUnitOfWork,
)
from modules.orders.presentation.kafka_consumer import (
    build_orders_create_consumer,
    build_orders_delivery_completed_consumer,
    build_orders_ship_consumer,
)
from shared.config.settings import Settings
from shared.idempotency.postgres import PostgresIdempotencyStore
from shared.kafka.consumer import KafkaConsumer
from shared.kafka.producer import KafkaProducer
from shared.outbox.relay import OutboxRelay

log = structlog.get_logger(__name__)


class Container:
    """Composition root.

    Owns the lifecycle of every long-running component: Kafka producer,
    nine consumers (2 orders-command, 1 catalog, 2 notifications, 3 delivery,
    1 orders delivery-completed), outbox relay, delivery assignment sweeper,
    and the SQLAlchemy engine. ``start()`` launches asyncio tasks; ``stop()``
    performs a graceful shutdown (SIGTERM-friendly).
    """

    def __init__(
        self,
        *,
        settings: Settings,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
        producer: KafkaProducer,
        outbox_relay: OutboxRelay,
        consumers: list[KafkaConsumer],
        list_products: ListProductsHandler,
        get_product: GetProductHandler,
        list_orders: ListOrdersHandler,
        get_order: GetOrderHandler,
        list_deliveries: ListDeliveriesHandler,
        get_delivery: GetDeliveryHandler,
        assignment_sweeper: DeliveryAssignmentSweeper,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._session_factory = session_factory
        self._producer = producer
        self._outbox_relay = outbox_relay
        self._consumers = consumers
        self._list_products = list_products
        self._get_product = get_product
        self._list_orders = list_orders
        self._get_order = get_order
        self._list_deliveries = list_deliveries
        self._get_delivery = get_delivery
        self._assignment_sweeper = assignment_sweeper
        self._stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._started = False

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory

    @property
    def consumers(self) -> list[KafkaConsumer]:
        return self._consumers

    @property
    def list_products(self) -> ListProductsHandler:
        return self._list_products

    @property
    def get_product(self) -> GetProductHandler:
        return self._get_product

    @property
    def list_orders(self) -> ListOrdersHandler:
        return self._list_orders

    @property
    def get_order(self) -> GetOrderHandler:
        return self._get_order

    @property
    def list_deliveries(self) -> ListDeliveriesHandler:
        return self._list_deliveries

    @property
    def get_delivery(self) -> GetDeliveryHandler:
        return self._get_delivery

    @property
    def assignment_sweeper(self) -> DeliveryAssignmentSweeper:
        return self._assignment_sweeper

    async def start(self) -> None:
        if self._started:
            return
        await self._producer.start()
        for consumer in self._consumers:
            task = asyncio.create_task(
                consumer.run(),
                name=f"consumer:{type(consumer).__name__}:{id(consumer)}",
            )
            self._tasks.append(task)
        relay_task = asyncio.create_task(
            self._outbox_relay.run(self._stop_event), name="outbox-relay"
        )
        self._tasks.append(relay_task)
        sweeper_task = self._assignment_sweeper.start(self._stop_event)
        self._tasks.append(sweeper_task)
        self._started = True
        log.info("core_started", consumers=len(self._consumers))

    async def stop(self, timeout_s: float = 30.0) -> None:
        if not self._started:
            return
        log.info("core_stopping")

        self._stop_event.set()
        for consumer in self._consumers:
            await consumer.stop()
        await self._assignment_sweeper.stop()

        if self._tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._tasks, return_exceptions=True),
                    timeout=timeout_s,
                )
            except TimeoutError:
                log.warning("core_shutdown_timeout", timeout_s=timeout_s)
                for task in self._tasks:
                    task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

        await self._producer.stop()
        await self._engine.dispose()
        self._started = False
        log.info("core_stopped")


def build_container(
    settings: Settings,
    *,
    sink: NotificationSink | None = None,
) -> Container:
    """Assemble dependencies.

    ``sink`` is injectable so e2e tests can swap ``LogSink`` for
    ``InMemorySink`` without touching production wiring.
    """
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    producer = KafkaProducer.from_settings(settings)

    def idempotency_for(scope: str) -> PostgresIdempotencyStore:
        """Give each consumer its own deduplication namespace.

        Several consumers subscribe to the same topic (delivery projection and
        notifications both react to ``order-placed``/``order-shipped``). A
        global ``processed_messages`` key would make the first consumer win
        and the others silently skip the event.
        """
        return PostgresIdempotencyStore(session_factory, scope=scope)

    effective_sink: NotificationSink = sink or LogSink()

    order_uow_factory = lambda: SQLAlchemyOrderUnitOfWork(  # noqa: E731
        session_factory
    )
    catalog_uow_factory = lambda: SQLAlchemyProductUnitOfWork(  # noqa: E731
        session_factory
    )
    identity_uow_factory: Callable[  # noqa: E731
        [], SQLAlchemyIdentityUnitOfWork
    ] = lambda: SQLAlchemyIdentityUnitOfWork(session_factory)
    delivery_uow_factory: Callable[  # noqa: E731
        [], SQLAlchemyDeliveryUnitOfWork
    ] = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)

    create_order_handler = CreateOrderHandler(
        order_uow_factory,
        CatalogProductAdapter(GetProductsByIdsHandler(catalog_uow_factory)),
    )
    ship_order_handler = ShipOrderHandler(order_uow_factory)
    create_product_handler = CreateProductHandler(catalog_uow_factory)
    list_products_handler = ListProductsHandler(catalog_uow_factory)
    get_product_handler = GetProductHandler(catalog_uow_factory)
    list_orders_handler = ListOrdersHandler(order_uow_factory)
    get_order_handler = GetOrderHandler(order_uow_factory)

    courier_directory = IdentityCourierDirectory(
        ListActiveCouriersHandler(identity_uow_factory)
    )
    assign_courier_handler = AssignCourierHandler(
        delivery_uow_factory, courier_directory
    )
    mark_delivered_handler = MarkDeliveredHandler(delivery_uow_factory)
    order_placed_projection = OrderPlacedProjectionHandler(delivery_uow_factory)
    order_shipped_projection = OrderShippedProjectionHandler(delivery_uow_factory)
    list_deliveries_handler = ListDeliveriesHandler(delivery_uow_factory)
    get_delivery_handler = GetDeliveryHandler(delivery_uow_factory)
    order_delivery_completed_handler = OrderDeliveryCompletedHandler(
        order_uow_factory
    )

    async def _list_pending_assignment(limit: int) -> list[Delivery]:
        async with delivery_uow_factory() as uow:
            return await uow.deliveries.list_pending_assignment(limit)

    assignment_sweeper = DeliveryAssignmentSweeper(
        assign_courier_handler,
        _list_pending_assignment,
        interval_s=settings.delivery_assignment_interval_s,
        batch_size=settings.delivery_assignment_batch_size,
    )

    consumers: list[KafkaConsumer] = [
        build_orders_create_consumer(
            settings=settings,
            idempotency=idempotency_for("orders.create"),
            handler=create_order_handler,
            dlq_producer=producer,
        ),
        build_orders_ship_consumer(
            settings=settings,
            idempotency=idempotency_for("orders.ship"),
            handler=ship_order_handler,
            dlq_producer=producer,
        ),
        build_catalog_create_product_consumer(
            settings=settings,
            idempotency=idempotency_for("catalog.create-product"),
            handler=create_product_handler,
            dlq_producer=producer,
        ),
        build_order_placed_consumer(
            settings=settings,
            idempotency=idempotency_for("notifications.order-placed"),
            sink=effective_sink,
            dlq_producer=producer,
        ),
        build_order_shipped_consumer(
            settings=settings,
            idempotency=idempotency_for("notifications.order-shipped"),
            sink=effective_sink,
            dlq_producer=producer,
        ),
        build_delivery_order_placed_consumer(
            settings=settings,
            idempotency=idempotency_for("delivery.order-placed"),
            projection_handler=order_placed_projection,
            assign_handler=assign_courier_handler,
            dlq_producer=producer,
        ),
        build_delivery_order_shipped_consumer(
            settings=settings,
            idempotency=idempotency_for("delivery.order-shipped"),
            projection_handler=order_shipped_projection,
            assign_handler=assign_courier_handler,
            dlq_producer=producer,
        ),
        build_delivery_mark_delivered_consumer(
            settings=settings,
            idempotency=idempotency_for("delivery.mark-delivered"),
            handler=mark_delivered_handler,
            dlq_producer=producer,
        ),
        build_orders_delivery_completed_consumer(
            settings=settings,
            idempotency=idempotency_for("orders.delivery-completed"),
            handler=order_delivery_completed_handler,
            dlq_producer=producer,
        ),
    ]

    relay = OutboxRelay(
        session_factory=session_factory,
        producer=producer,
        poll_interval_ms=settings.outbox_poll_interval_ms,
    )

    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        producer=producer,
        outbox_relay=relay,
        consumers=consumers,
        list_products=list_products_handler,
        get_product=get_product_handler,
        list_orders=list_orders_handler,
        get_order=get_order_handler,
        list_deliveries=list_deliveries_handler,
        get_delivery=get_delivery_handler,
        assignment_sweeper=assignment_sweeper,
    )
