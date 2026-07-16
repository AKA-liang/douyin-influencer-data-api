#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

timestamp="$(date +%Y%m%d-%H%M%S)"
backup_dir="${BACKUP_DIR:-backups/deploy-$timestamp}"

if ! command -v docker >/dev/null 2>&1; then
    echo "FATAL: docker is not installed or not in PATH" >&2
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "FATAL: docker compose plugin is not available" >&2
    exit 1
fi

if [ ! -f .env ]; then
    echo "FATAL: .env is missing. Create it from .env.example before deployment." >&2
    exit 1
fi

echo "==> Validating compose config"
docker compose config >/dev/null

echo "==> Starting database dependencies"
docker compose up -d postgres redis

echo "==> Waiting for postgres"
for _ in $(seq 1 60); do
    if docker compose exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
        break
    fi
    sleep 2
done

if ! docker compose exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
    echo "FATAL: postgres did not become ready" >&2
    docker compose logs --tail=100 postgres >&2 || true
    exit 1
fi

mkdir -p "$backup_dir"
echo "==> Backing up postgres to $backup_dir/postgres-before-deploy.sql"
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup_dir/postgres-before-deploy.sql"

echo "==> Building images"
docker compose build --pull migrate api douyin-worker browser

echo "==> Running database migrations"
docker compose up --force-recreate --build migrate

echo "==> Recreating runtime services"
docker compose up -d --force-recreate --build api browser douyin-worker

echo "==> Current service status"
docker compose ps

echo "==> Deployment complete"
echo "Backup: $backup_dir/postgres-before-deploy.sql"
echo "Check API: curl http://127.0.0.1:${API_PORT:-8000}/health"
echo "Check browser: docker compose logs --tail=100 browser"
