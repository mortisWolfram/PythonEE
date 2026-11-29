"""Seed deterministic demo users and products.

Usage (from the repository root):

    uv run python scripts/seed_demo.py
    uv run python scripts/seed_demo.py --database-url postgresql+asyncpg://...

The script is idempotent: running it again inserts nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from shared.demo.seed import (
    COURIER_ID,
    CUSTOMER_ID,
    SELLER_ID,
    seed_from_url,
)

DEFAULT_DATABASE_URL = (
    "postgresql+asyncpg://python-ee:python-ee@localhost:5432/python-ee"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed PythonEE demo data")
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        help="SQLAlchemy async database URL",
    )
    args = parser.parse_args(argv)

    report = asyncio.run(seed_from_url(args.database_url))

    print("Demo identities (paste into X-User-Id):")
    print(f"  seller   {SELLER_ID}")
    print(f"  customer {CUSTOMER_ID}")
    print(f"  courier  {COURIER_ID}")
    print(
        "Inserted: "
        f"{len(report.created_users)} user(s), "
        f"{len(report.created_products)} product(s)"
    )
    if report.created_users:
        print("  users:    " + ", ".join(report.created_users))
    if report.created_products:
        print("  products: " + ", ".join(report.created_products))
    return 0


if __name__ == "__main__":
    sys.exit(main())
