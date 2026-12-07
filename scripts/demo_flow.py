"""End-to-end demo: checkout -> ship -> deliver through the three BFFs.

The scenario is synchronous (``httpx``) and prints every step. It exits with a
non-zero code as soon as a request fails or a poll times out.

Usage (from the repository root, stack running via ``docker compose up -d``)::

    uv run python scripts/demo_flow.py
    uv run python scripts/demo_flow.py --seed
    uv run python scripts/demo_flow.py --product-id aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa02
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
from shared.demo.seed import (
    COURIER_ID,
    CUSTOMER_ID,
    PRODUCT_IDS,
    SELLER_ID,
    seed_from_url,
)

DEFAULT_CUSTOMER_URL = "http://localhost:8001"
DEFAULT_SELLER_URL = "http://localhost:8002"
DEFAULT_COURIER_URL = "http://localhost:8003"
DEFAULT_DATABASE_URL = (
    "postgresql+asyncpg://python-ee:python-ee@localhost:5432/python-ee"
)

TENANT_ID = "tenant-1"
POLL_INTERVAL_S = 1.0
TOTAL_STEPS = 7

# Values from ``bff-openapi.yaml`` / the e2e fixtures.
DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}

_HINTS: dict[int, str] = {
    401: "identity headers are missing or invalid",
    403: "the demo user lacks the required capability",
    409: "conflict: check catalog quantity and order status",
    502: "a BFF got an unexpected answer from core",
    503: "core or Kafka is unavailable; check `docker compose ps`",
}


class DemoError(RuntimeError):
    """A failed scenario step with a human-readable message."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


def _step(number: int, title: str) -> None:
    print(f"\n[{number}/{TOTAL_STEPS}] {title}")


def _detail(message: str) -> None:
    print(f"    {message}")


def _identity_headers(user_id: UUID, role: str) -> dict[str, str]:
    return {
        "X-User-Id": str(user_id),
        "X-User-Role": role,
        "X-Tenant-Id": TENANT_ID,
    }


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def _problem_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:300] if text else "empty response"
    if isinstance(body, dict):
        for key in ("detail", "title"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value
    return "unexpected problem response"


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    allow: frozenset[int] = frozenset(),
) -> httpx.Response:
    """Perform one request; map transport and HTTP errors to ``DemoError``."""
    try:
        response = client.request(
            method,
            url,
            headers=headers,
            params=params,
            json=json_body,
        )
    except httpx.HTTPError as exc:
        raise DemoError(f"cannot reach {url}: {exc}") from exc

    if response.is_error and response.status_code not in allow:
        hint = _HINTS.get(response.status_code)
        suffix = f" ({hint})" if hint else ""
        raise DemoError(
            f"{method} {url} -> HTTP {response.status_code}: "
            f"{_problem_detail(response)}{suffix}"
        )
    return response


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise DemoError(
            f"{response.request.method} {response.request.url} returned a non-JSON body"
        ) from exc
    if not isinstance(data, dict):
        raise DemoError(
            f"{response.request.method} {response.request.url} did not return a JSON object"
        )
    return data


def _poll(
    fetch: Callable[[], tuple[str | None, dict[str, Any]]],
    *,
    targets: set[str],
    timeout_s: float,
    label: str,
) -> dict[str, Any]:
    """Call ``fetch`` until it returns one of ``targets`` or time runs out."""
    deadline = time.monotonic() + timeout_s
    last: str | None = None
    while True:
        status, data = fetch()
        if status != last:
            _detail(f"{label}: {status or 'not created yet'}")
            last = status
        if status in targets:
            return data

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            expected = " or ".join(sorted(targets))
            actual = status or "not found"
            raise DemoError(
                f"timed out after {timeout_s:.0f}s waiting for {label} "
                f"to become {expected} (last status: {actual})"
            )
        time.sleep(min(POLL_INTERVAL_S, remaining))


def _run_seed(database_url: str) -> None:
    print("\n[seed] demo users and products")
    _detail("seeding demo users/products (idempotent)")
    try:
        report = asyncio.run(seed_from_url(database_url))
    except Exception as exc:
        raise DemoError(f"seed failed: {exc}") from exc
    _detail(
        "inserted "
        f"{len(report.created_users)} user(s), "
        f"{len(report.created_products)} product(s)"
    )


def _check_health(
    client: httpx.Client,
    services: list[tuple[str, str]],
) -> None:
    for name, base_url in services:
        response = _request(client, "GET", f"{base_url}/health")
        _detail(f"{name}: HTTP {response.status_code}")


def _find_product(catalog: dict[str, Any], product_id: UUID) -> dict[str, Any]:
    items = catalog.get("items")
    if not isinstance(items, list):
        raise DemoError("catalog response has no 'items' list")
    for item in items:
        if isinstance(item, dict) and str(item.get("productId")) == str(product_id):
            return item
    raise DemoError(
        f"product {product_id} is not in the catalog; run `python scripts/seed_demo.py`"
    )


def _fetch_order(
    client: httpx.Client,
    url: str,
    order_id: UUID,
    headers: dict[str, str],
) -> tuple[str | None, dict[str, Any]]:
    response = _request(
        client,
        "GET",
        f"{url}/orders/{order_id}",
        headers=headers,
        allow=frozenset({404}),
    )
    if response.status_code == 404:
        return None, {}
    order = _json(response)
    status = order.get("status")
    return (str(status) if status is not None else None), order


def run(args: argparse.Namespace) -> int:
    customer_headers = _identity_headers(CUSTOMER_ID, "customer")
    seller_headers = _identity_headers(SELLER_ID, "seller")
    courier_headers = _identity_headers(COURIER_ID, "courier")

    with httpx.Client(timeout=args.timeout) as client:
        _step(1, "BFF health checks")
        _check_health(
            client,
            [
                ("customer-bff", args.customer_url),
                ("seller-bff", args.seller_url),
                ("courier-bff", args.courier_url),
            ],
        )

        _step(2, "customer catalog")
        catalog = _json(
            _request(
                client,
                "GET",
                f"{args.customer_url}/customer/catalog",
                headers=customer_headers,
                params={"page": 1, "pageSize": 100},
            )
        )
        product = _find_product(catalog, args.product_id)
        available = int(product.get("availableQuantity", 0))
        if available < args.quantity:
            raise DemoError(
                f"product {args.product_id} has only {available} item(s) "
                f"available, requested {args.quantity}"
            )
        _detail(f"{product.get('name')}: {available} available")

        _step(3, "customer checkout")
        created = _json(
            _request(
                client,
                "POST",
                f"{args.customer_url}/customer/orders",
                headers={**customer_headers, "Idempotency-Key": str(uuid4())},
                json_body={
                    "items": [
                        {"productId": str(args.product_id), "quantity": args.quantity}
                    ],
                    "deliveryAddress": DELIVERY_ADDRESS,
                    "recipient": RECIPIENT,
                },
            )
        )
        order_id = UUID(str(created["orderId"]))
        _detail(f"orderId: {order_id}")

        _step(4, "wait for order creation")
        order = _poll(
            lambda: _fetch_order(
                client, args.customer_url + "/customer", order_id, customer_headers
            ),
            targets={"new"},
            timeout_s=args.timeout,
            label="customer order",
        )

        _step(5, "seller ships the order")
        _request(
            client,
            "POST",
            f"{args.seller_url}/seller/orders/{order_id}/ship",
            headers={**seller_headers, "Idempotency-Key": str(uuid4())},
        )
        _poll(
            lambda: _fetch_order(
                client, args.seller_url + "/seller", order_id, seller_headers
            ),
            targets={"shipped"},
            timeout_s=args.timeout,
            label="seller order",
        )

        _step(6, "courier delivers the order")

        def fetch_assigned_delivery() -> tuple[str | None, dict[str, Any]]:
            page = _json(
                _request(
                    client,
                    "GET",
                    f"{args.courier_url}/courier/deliveries",
                    headers=courier_headers,
                    params={"status": "assigned", "page": 1, "pageSize": 100},
                )
            )
            items = page.get("items")
            if not isinstance(items, list):
                return None, {}
            for delivery in items:
                if (
                    isinstance(delivery, dict)
                    and str(delivery.get("orderId")) == str(order_id)
                ):
                    status = delivery.get("status")
                    return (str(status) if status is not None else None), delivery
            return None, {}

        delivery = _poll(
            fetch_assigned_delivery,
            targets={"assigned"},
            timeout_s=args.timeout,
            label="courier delivery",
        )
        delivery_id = UUID(str(delivery["deliveryId"]))
        _detail(f"deliveryId: {delivery_id}")

        _request(
            client,
            "POST",
            f"{args.courier_url}/courier/deliveries/{delivery_id}/delivered",
            headers={**courier_headers, "Idempotency-Key": str(uuid4())},
        )

        def fetch_delivery() -> tuple[str | None, dict[str, Any]]:
            response = _request(
                client,
                "GET",
                f"{args.courier_url}/courier/deliveries/{delivery_id}",
                headers=courier_headers,
                allow=frozenset({404}),
            )
            if response.status_code == 404:
                return None, {}
            data = _json(response)
            status = data.get("status")
            return (str(status) if status is not None else None), data

        _poll(
            fetch_delivery,
            targets={"delivered"},
            timeout_s=args.timeout,
            label="courier delivery",
        )

        _step(7, "final customer order")
        final = _json(
            _request(
                client,
                "GET",
                f"{args.customer_url}/customer/orders/{order_id}",
                headers=customer_headers,
            )
        )
        if final.get("status") != "delivered":
            raise DemoError(
                f"expected final status 'delivered', got {final.get('status')!r}"
            )

        print("\nOrder summary")
        print(f"  orderId      {order_id}")
        print("  transitions  new -> shipped -> delivered")
        for label, key in (
            ("new", "createdAt"),
            ("shipped", "shippedAt"),
            ("delivered", "deliveredAt"),
        ):
            print(f"  {label:<12} {final.get(key) or order.get(key) or '-'}")
        print("\nDemo finished successfully.")
        return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the PythonEE end-to-end demo (checkout -> ship -> deliver).",
    )
    parser.add_argument(
        "--customer-url",
        default=DEFAULT_CUSTOMER_URL,
        help=f"customer BFF base URL (default: {DEFAULT_CUSTOMER_URL})",
    )
    parser.add_argument(
        "--seller-url",
        default=DEFAULT_SELLER_URL,
        help=f"seller BFF base URL (default: {DEFAULT_SELLER_URL})",
    )
    parser.add_argument(
        "--courier-url",
        default=DEFAULT_COURIER_URL,
        help=f"courier BFF base URL (default: {DEFAULT_COURIER_URL})",
    )
    parser.add_argument(
        "--product-id",
        type=UUID,
        default=PRODUCT_IDS[0],
        help=f"product to order (default: {PRODUCT_IDS[0]})",
    )
    parser.add_argument(
        "--quantity",
        type=_positive_int,
        default=1,
        help="quantity per order item (default: 1)",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_float,
        default=60.0,
        help="HTTP and polling timeout in seconds (default: 60)",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="seed demo users/products before running",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        help="database URL used by --seed (default: DATABASE_URL or the local compose DB)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.seed:
            _run_seed(args.database_url)
        return run(args)
    except DemoError as exc:
        print(f"\ndemo failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ndemo interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
