# MADAURE SYNOESIS - common tasks. Hybrid layout: data services in Docker, Python services
# and the front on the host (uv, pnpm). Requires Docker Compose v2, uv and pnpm.
COMPOSE := docker compose
OPS     := uv run python -m synoesis.ops
UV      := uv run
# The scripts of scripts/ import the package from the repository root.
export PYTHONPATH := .
FRONT   := pnpm --dir frontend

.PHONY: up down status up-data up-obs up-graph up-app down-app restore-test env-check migrate seed ingest-once health enrich geonames doctor \
	graph-sync api worker front openapi demo soak test test-integration test-front test-e2e lint logs

.env:
	cp .env.example .env

up: .env  ## Everything: data containers, models, api, worker, front
	$(OPS) up

down:  ## Stop the programs of SYNOESIS, then its data containers. No other project is touched
	$(OPS) down --data

status:  ## Services, queues, memory, disk, last backup
	$(OPS) status

restore-test:  ## Restore the last backup beside the database, count its rows, drop the copy
	$(OPS) restore-test

env-check:  ## Every variable of .env: present, absent or invalid. Never its value
	$(OPS) env-check

up-data: .env  ## Data services only (Postgres, MinIO, Redis, Weaviate)
	$(COMPOSE) up -d --wait postgres minio redis weaviate

up-obs: .env  ## Plus Langfuse, ClickHouse, Prometheus and Grafana (profile observability)
	$(COMPOSE) --profile observability up -d --wait

up-graph: .env  ## Plus the optional Neo4j projection (profile graph)
	$(COMPOSE) --profile graph up -d --wait neo4j

up-app: .env  ## api and worker in Docker instead of the host (profile app)
	$(COMPOSE) --profile app up -d --build --wait

down-app:  ## Containers of every profile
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

front:  ## Next.js front in development mode (http://127.0.0.1:3200)
	$(FRONT) dev

HOURS ?= 24
soak:  ## Endurance test of the running platform: make soak HOURS=24. Watches, restarts nothing
	$(OPS) soak --hours $(HOURS)

demo:  ## Three scenarios on the real data, each step checked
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

test-e2e:  ## Playwright browser tests (API and front must be running)
	$(FRONT) test:e2e

lint:
	$(UV) python scripts/lint_baseline.py

gate:  ## Fast suites (routing, cache, search, injections, extraction) against eval/gate.json
	$(UV) python scripts/gate.py

hooks:  ## Install the pre-commit hook that runs the gate
	git config core.hooksPath .githooks

logs:
	$(COMPOSE) logs -f --tail=100

doctor:  ## Check each credential with the cheapest call (values never shown)
	$(UV) synoesis doctor
