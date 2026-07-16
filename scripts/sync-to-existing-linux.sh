#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_DIR="${1:-}"

if [ -z "$TARGET_DIR" ]; then
    echo "Usage: bash scripts/sync-to-existing-linux.sh /path/to/existing/shuju2" >&2
    exit 2
fi

if ! command -v rsync >/dev/null 2>&1; then
    echo "FATAL: rsync is required for safe deployment sync" >&2
    exit 1
fi

if [ ! -d "$TARGET_DIR" ]; then
    echo "FATAL: target directory does not exist: $TARGET_DIR" >&2
    exit 1
fi

if [ ! -f "$TARGET_DIR/.env" ]; then
    echo "FATAL: target .env is missing: $TARGET_DIR/.env" >&2
    exit 1
fi

echo "Sync source: $SOURCE_DIR/"
echo "Sync target: $TARGET_DIR/"
echo "Preserving: .env, data/, backups/"

rsync -a --delete \
    --exclude '.env' \
    --exclude 'data/' \
    --exclude 'backups/' \
    --exclude '.git/' \
    --exclude '.pytest_cache/' \
    --exclude '.ruff_cache/' \
    --exclude '__pycache__/' \
    "$SOURCE_DIR/" "$TARGET_DIR/"

echo "Sync complete"
