# MADAURE SYNOESIS - common tasks. Hybrid layout: data services in Docker, Python services
# and the front on the host (uv, pnpm). Requires Docker Compose v2, uv and pnpm.
COMPOSE := docker compose
UV      := uv run
FRONT   := pnpm --dir frontend

.PHONY: up up-obs up-graph up-app down migrate seed ingest-once health enrich geonames \ doctor
	graph-sync api worker front openapi demo test test-integration test-front test-e2e lint logs

.env:
	cp .env.example .env

up: .env  ## Data services only (Postgres, MinIO, Redis, Weaviate)
	$(COMPOSE) up -d --wait postgres minio redis weaviate

up-obs: .env  ## Plus Langfuse, ClickHouse, Prometheus and Grafana (profile observability)
	$(COMPOSE) --profile observability up -d --wait

up-graph: .env  ## Plus the optional Neo4j projection (profile graph)
	$(COMPOSE) --profile graph up -d --wait neo4j

up-app: .env  ## api and worker in Docker instead of the host (profile app)
	$(COMPOSE) --profile app up -d --build --wait

down:
	$(COMPOSE) --profile observability --profile graph --profile app down

migrate:
	$(UV) alembic upgrade head

seed:  ## Load the YAML registry into PostgreSQL (everything in probation)
	$(UV) synoesis-ingest seed

ingest-once:  ## Collect every source once, process, project to Weaviate
	$(UV) synoesis-ingest run

health:
	$(UV) synoesis-ingest health

geonames:  ## Download and load the GeoNames dump (cities15000, admin1, countryInfo)
	$(UV) synoesis-enrich geonames --download

enrich:  ## Entities, claims, events and graph for new documents (incremental)
	$(UV) synoesis-enrich run

graph-sync:  ## Project pending graph changes to Neo4j (profile graph)
	$(UV) synoesis-enrich neo4j-sync

api:
	$(UV) uvicorn synoesis.api.main:app --host 127.0.0.1 --port 28000

worker:
	$(UV) python -m synoesis.worker

openapi:  ## Export the OpenAPI schema and regenerate the TypeScript client
	$(UV) python scripts/export_openapi.py frontend/openapi.json
	$(FRONT) gen:api

front:  ## Next.js front in development mode (http://localhost:3000)
	$(FRONT) dev

demo:  ## Three prepared questions plus one out of scope
	$(UV) python scripts/demo.py

test:  ## Fast suite: no network, no Docker
	$(UV) pytest -q

test-integration:  ## End-to-end paths on the Docker services
	$(COMPOSE) up -d --wait postgres minio redis weaviate
	$(UV) pytest -m integration -q

test-front:  ## Front: types, lint, unit tests
	$(FRONT) typecheck
	$(FRONT) lint
	$(FRONT) test

test-e2e:  ## One Playwright smoke test (API and front must be running)
	$(FRONT) test:e2e

lint:
	$(UV) ruff check .
	$(UV) ruff format --check synoesis tests
	$(UV) mypy

logs:
	$(COMPOSE) logs -f --tail=100

doctor:  ## Check each credential with the cheapest call (values never shown)
	$(UV) synoesis doctor
