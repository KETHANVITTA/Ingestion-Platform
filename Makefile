.PHONY: up down demo seed logs test test-backend test-frontend lint openapi e2e large-csv clean

up:            ## start the whole stack (UI on :8080)
	docker compose up --build -d --wait

down:
	docker compose down

demo: up seed  ## start the stack and load the demo data

seed:
	python3 scripts/seed_demo.py --base-url http://localhost:$${WEB_PORT:-8080}

logs:
	docker compose logs -f api worker scheduler

test: test-backend test-frontend

test-backend:  ## needs PostgreSQL + Redis (see README); OpenSearch tests run when OPENSEARCH_URL is set
	cd backend && pytest -q

test-frontend:
	cd frontend && npm test

lint:
	cd backend && ruff check . && ruff format --check .
	cd frontend && npm run lint && npm run typecheck

openapi:
	python3 scripts/export_openapi.py

e2e:           ## against a running stack
	cd backend && E2E_BASE_URL=http://localhost:8080 pytest tests/e2e -m e2e -q
	cd e2e && npm ci && npx playwright install --with-deps chromium && npx playwright test

large-csv:     ## 500k-row file to watch chunked progress
	python3 scripts/generate_large_csv.py 500000 sample-data/large.csv
