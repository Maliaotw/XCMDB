# Common commands. Install `just` (brew install just) or copy the lines by hand.

set dotenv-load := false

default:
    @just --list

# Whole stack in Docker: http://localhost:8080
up:
    docker compose up --build -d
    @echo "→ http://localhost:8080  （示範帳號 admin / ops / viewer，密碼 xcmdb-demo）"

down:
    docker compose down

# Wipe the database volume and start over with fresh seed data
reset:
    docker compose down -v
    just up

# Local dev: Postgres in Docker, Django and Vite on your machine
dev-db:
    docker compose up -d db

backend:
    cd backend && uv run python manage.py migrate && uv run python manage.py seed_demo && uv run python manage.py runserver

frontend:
    cd frontend && pnpm dev

# Regenerate the OpenAPI schema and the typed client after changing the API
schema:
    cd backend && uv run python manage.py spectacular --file openapi.yaml --validate --fail-on-warn

api: schema
    cd frontend && pnpm api:gen

test:
    cd backend && uv run pytest
    cd frontend && pnpm vitest run && pnpm type-check

lint:
    cd backend && uv run ruff check . && uv run ruff format --check .
    cd frontend && pnpm ci:lint

e2e:
    cd frontend && pnpm test:e2e

# Prove it works end to end on a fresh, isolated stack; evidence in verify-evidence/<run>/
verify:
    scripts/verify.sh all

# The public demo image on free-host limits (0.1 CPU, 512 MB): cold start, the story, memory
verify-demo:
    scripts/verify_demo.sh all
