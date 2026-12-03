# Contributing Guide

## Local Environment

- OS: Windows (PowerShell 7 `pwsh` recommended; avoid POSIX-only shell syntax).
- Python: `3.12` managed via `uv` (`uv sync` creates `.venv`).
- Line endings: enforced as `LF` via `.gitattributes` for Linux container compatibility.

## Database Setup (Hong Kong MySQL 8.4 LTS)

1. Run `scripts/init_mysql_databases.sql` once with an admin connection to create `qingdao_policy_prod`, `qingdao_policy_dev`, and `qingdao_policy_test` plus least-privilege users.
2. Point `.env` (`DB_NAME=qingdao_policy_dev`) at the development schema.
3. Run `uv run alembic upgrade head` to apply migrations.

## Verification Matrix

| Scope | Command |
| :--- | :--- |
| Dependency sync | `uv sync` |
| Lint | `uv run ruff check .` |
| Format check | `uv run ruff format --check .` |
| Static types | `uv run mypy app` |
| Unit tests | `uv run pytest tests/unit -q` |
| Contract tests | `uv run pytest tests/contracts -q` |
| Migrations (dev schema) | `uv run alembic upgrade head` |
| Full pre-release gate (PowerShell 7) | `uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest -q` |
