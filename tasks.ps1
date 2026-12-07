# tasks.ps1 - Windows helper for the repository Makefile.
# Usage: .\tasks.ps1 <task>

param([Parameter(Position = 0)][string]$Task = "help")

$ErrorActionPreference = "Stop"

function Show-Help {
    Write-Host "Usage: .\tasks.ps1 <task>"
    Write-Host ""
    Write-Host "Tasks:"
    Write-Host "  install           uv sync --all-packages"
    Write-Host "  up                docker compose up -d --build"
    Write-Host "  down              docker compose down -v"
    Write-Host "  logs              docker compose logs -f"
    Write-Host "  ps                docker compose ps"
    Write-Host "  topics            create/verify Kafka topics"
    Write-Host "  topics-list       list Kafka topics"
    Write-Host "  contracts         validate JSON Schema/OpenAPI/manifests/topics"
    Write-Host "  seed              seed demo users/products"
    Write-Host "  demo              run the end-to-end demo via BFFs"
    Write-Host "  migrate           alembic upgrade head"
    Write-Host "  lint              ruff + import-linter"
    Write-Host "  fmt               ruff format/fix"
    Write-Host "  typecheck         mypy"
    Write-Host "  test              run all tests"
    Write-Host "  test-unit         core unit tests"
    Write-Host "  test-integration  core integration tests"
    Write-Host "  test-e2e          core e2e tests"
    Write-Host "  test-bff          bff-kit and client tests"
    Write-Host "  check             lint + typecheck + test"
    Write-Host "  clean             remove caches"
}

switch ($Task) {
    "install"   { uv sync --all-packages }
    "up"        {
        docker compose up -d --build
        docker compose ps
        Write-Host ""
        Write-Host "Endpoints:"
        Write-Host "  core         http://localhost:8000"
        Write-Host "  customer-bff http://localhost:8001"
        Write-Host "  seller-bff   http://localhost:8002"
        Write-Host "  courier-bff  http://localhost:8003"
        Write-Host "  kafka        localhost:9094"
        Write-Host "  kafka-ui     http://localhost:8090"
        Write-Host "  postgres     localhost:5432"
    }
    "down"      { docker compose down -v }
    "logs"      { docker compose logs -f }
    "ps"        { docker compose ps }
    "topics"    { docker compose run --rm kafka-init }
    "topics-list" {
        docker compose exec -T kafka /opt/kafka/bin/kafka-topics.sh `
            --bootstrap-server localhost:9092 --list
    }
    "contracts" { uv run python scripts/check_contracts.py }
    "seed"      { uv run python scripts/seed_demo.py }
    "demo"      { uv run python scripts/demo_flow.py }
    "migrate"   { Push-Location core; try { uv run alembic -c alembic.ini upgrade head } finally { Pop-Location } }
    "lint"      {
        Push-Location core
        try {
            uv run ruff check src tests
            uv run lint-imports
        }
        finally { Pop-Location }
        uv run ruff check packages/bff-kit clients scripts
    }
    "fmt"       {
        Push-Location core
        try {
            uv run ruff format src tests
            uv run ruff check --fix src tests
        }
        finally { Pop-Location }
        uv run ruff format packages/bff-kit clients scripts
        uv run ruff check --fix packages/bff-kit clients scripts
    }
    "typecheck" {
        Push-Location core
        try { uv run mypy src } finally { Pop-Location }
        uv run mypy packages/bff-kit/src clients/customer-bff/src `
            clients/seller-bff/src clients/courier-bff/src
    }
    "test"              { uv run pytest }
    "test-unit"         { Push-Location core; try { uv run pytest -m unit -v } finally { Pop-Location } }
    "test-integration"  { Push-Location core; try { uv run pytest -m integration -v } finally { Pop-Location } }
    "test-e2e"          { Push-Location core; try { uv run pytest -m e2e -v } finally { Pop-Location } }
    "test-bff"          { uv run pytest packages/bff-kit/tests clients -v }
    "check"     {
        & $PSCommandPath lint
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $PSCommandPath typecheck
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $PSCommandPath test
    }
    "clean"     {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue `
            .pytest_cache, .mypy_cache, .ruff_cache,
            core\.pytest_cache, core\.mypy_cache, core\.ruff_cache, core\.coverage, core\htmlcov
    }
    default     { Show-Help }
}
