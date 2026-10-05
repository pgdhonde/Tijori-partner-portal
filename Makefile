# T-003 developer commands. On Windows without make, run the recipe lines directly.
.PHONY: up down reset migrate seed test lint fmt e2e openapi lock

up:
	docker compose up -d

down:
	docker compose down

reset:
	docker compose down -v && docker compose up -d

migrate:          ## available from T-007
	cd backend && alembic upgrade head

seed:             ## available from T-030/T-031
	cd backend && python -m app.tools.seed

test:
	cd backend && pytest
	cd frontend && flutter test

lint:
	cd backend && ruff check . && ruff format --check . && mypy app && lint-imports
	cd frontend && flutter analyze --fatal-infos

fmt:
	cd backend && ruff check --fix . && ruff format .
	cd frontend && dart format lib test

openapi:
	cd backend && python -m app.tools.export_openapi > ../frontend/openapi/partner.json

lock:            ## regenerate hash-locked requirements after editing pyproject.toml
	cd backend && uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.lock
	cd backend && uv pip compile pyproject.toml --universal --python-version 3.12 --extra dev --generate-hashes -o requirements-dev.lock

e2e:
	cd e2e && npx playwright test
