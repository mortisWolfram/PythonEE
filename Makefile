.PHONY: help up down logs ps sync migrate topics topics-list contracts seed demo \
        test test-unit test-integration test-e2e test-bff lint fmt typecheck check clean

COMPOSE = docker compose
CORE    = cd core &&

help:
	@echo "up                start infrastructure + core + BFFs"
	@echo "down              stop and remove volumes"
	@echo "sync              uv sync --all-packages"
	@echo "migrate           alembic upgrade head"
	@echo "topics            create/verify Kafka topics"
	@echo "topics-list       list Kafka topics"
	@echo "contracts         validate JSON Schema/OpenAPI/manifests/topics"
	@echo "seed              seed demo users/products"
	@echo "demo              run the end-to-end demo via BFFs"
	@echo "test              run all tests"
	@echo "test-unit         core unit tests"
	@echo "test-integration  core integration tests"
	@echo "test-e2e          core e2e tests"
	@echo "test-bff          bff-kit and client tests"
	@echo "lint              ruff + import-linter"
	@echo "typecheck         mypy"
	@echo "check             lint + typecheck + test"

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down -v

logs:
	$(COMPOSE) logs -f

ps:
	$(COMPOSE) ps

sync:
	uv sync --all-packages

migrate:
	$(CORE) uv run alembic -c alembic.ini upgrade head

topics:
	$(COMPOSE) run --rm kafka-init

topics-list:
	$(COMPOSE) exec -T kafka /opt/kafka/bin/kafka-topics.sh \
		--bootstrap-server localhost:9092 --list

contracts:
	uv run python scripts/check_contracts.py

seed:
	uv run python scripts/seed_demo.py

demo:
	uv run python scripts/demo_flow.py

test:
	uv run pytest

test-unit:
	$(CORE) uv run pytest -m unit -v

test-integration:
	$(CORE) uv run pytest -m integration -v

test-e2e:
	$(CORE) uv run pytest -m e2e -v

test-bff:
	uv run pytest packages/bff-kit/tests clients -v

lint:
	$(CORE) uv run ruff check src tests
	$(CORE) uv run lint-imports
	uv run ruff check packages/bff-kit clients scripts

fmt:
	$(CORE) uv run ruff format src tests
	$(CORE) uv run ruff check --fix src tests
	uv run ruff format packages/bff-kit clients scripts
	uv run ruff check --fix packages/bff-kit clients scripts

typecheck:
	$(CORE) uv run mypy src
	uv run mypy packages/bff-kit/src clients/customer-bff/src \
		clients/seller-bff/src clients/courier-bff/src

check: lint typecheck test

clean:
	$(CORE) rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov
	rm -rf .pytest_cache .mypy_cache .ruff_cache
