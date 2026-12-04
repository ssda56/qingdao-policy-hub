# AGENTS.md

Standing operating orders for AI coding assistants in `qingdao-policy-hub`. Keep changes scoped, preserve unrelated work, and load supporting docs only as needed:

* [README.md](https://www.google.com/search?q=README.md): product scope, Qingdao policy coverage, local setup, and deployment overview.

* [CONTRIBUTING.md](https://www.google.com/search?q=CONTRIBUTING.md): `uv` environment setup, verification matrix, coding standards, and release workflow.

* [ARCHITECTURE.md](https://www.google.com/search?q=ARCHITECTURE.md): four-stage decoupled pipeline, policy state machine, MySQL 8.4 schema, and Korea/Hong Kong cloud topology (read before broad backend or worker changes).

* [docs/policy-sources.md](https://www.google.com/search?q=docs%2Fpolicy-sources.md): Qingdao official source registry, CSS selector rules, and multimodal extraction thresholds.

## Before Editing

1. Run `git status --short` and preserve unrelated working-tree changes.

2. Before non-trivial changes to an existing subsystem or feature, search `.agents/notes/implemented/` for the **Owning Note** to review past constraints, rationale, and rejected alternatives.

3. Use targeted searches instead of dumping the entire repository tree.

## Local Environment Baseline

* **Host OS & Shell**: Windows with PowerShell 7 (`pwsh.exe`) as the primary agent shell and Windows PowerShell 5.1 as the default Windows Terminal profile. Write verification commands as standalone lines (or guard `&&` for PowerShell 7 only) so they run cleanly without relying on POSIX-only shell syntax (`export`, `rm -rf`, `cat <<'EOF'`).

* **Python & `uv`**: Target Python `3.12` (`requires-python = ">=3.12,<3.13"`). Always invoke project tools through `uv run ...` (backed by `uv.lock` and the project `.venv`) rather than bare `python`, `py`, or `pip`, to avoid version drift between host Python installations.

* **Git & Line Endings**: Develop on Windows (Git for Windows) and deploy to Linux (Azure Korea 2C4G). Enforce `LF` line endings via `.gitattributes` for all Python, Markdown, YAML, `Dockerfile`, `Caddyfile`, and `.sh` files so Linux container builds never fail on `CRLF`.

## Core Rules

* **Scope & reuse**: limit changes to the requested behavior; reuse existing helpers (`app/collectors/requester.py`, `app/collectors/dedup.py`, `app/db/session.py`, `app/ai/schemas.py`) instead of adding parallel abstractions. Keep URL normalization and title fingerprinting inside `app/collectors/dedup.py`.

* **Errors & bounds**: use structured logging (`structlog` / configured logger, never bare `print()`); bound in-process caches (TTL + maxsize) and HTTP/LLM concurrency; enforce explicit timeouts and retry caps on every external HTTP, VLM, DeepSeek, and SMTP call.

* **Boundary safety**: treat scraped HTML, PDF/DOCX attachments, VLM transcripts, DeepSeek JSON outputs, and user questionnaire payloads as untrusted input—validate strictly with Pydantic v2 models rather than raw dicts or unchecked casts. Never interpolate user inputs into SQL or render unescaped HTML.

* **State machine & idempotency**: enforce valid policy transitions (`DISCOVERED` -> `AI_PROCESSING` -> `PENDING_REVIEW` -> `PUBLISHED` / `REJECTED` / `EXPIRED`, with `AI_FAILED` for retryable errors). An explicit admin unpublish transition is allowed only as `PUBLISHED` -> `PENDING_REVIEW`, must write an audit log, and must invalidate the public cache. Never auto-publish scraped policies without admin review, never allow manual policy creation endpoints, and preserve `url_hash`, `dedup_key`, `content_hash`, and `UNIQUE(policy_id, subscription_id)` idempotency invariants.

* **One home per fact**: product behavior -> `README.md`; architecture, schema & cloud topology -> `ARCHITECTURE.md`; standing AI rules -> `AGENTS.md`; design rationales, trade-offs, and rejected alternatives -> `.agents/notes/`. Link across tiers instead of duplicating.

* **Agent Notes**: record or update a Simplified Chinese note in `.agents/notes/` for every non-trivial change within the same change, following the taxonomy and Owning Note rules in [.agents/notes/README.md](https://www.google.com/search?q=.agents%2Fnotes%2FREADME.md) and [.agents/notes/implemented/AGENTS.md](https://www.google.com/search?q=.agents%2Fnotes%2Fimplemented%2FAGENTS.md).

* **Regression tests**: add or update a targeted `pytest` test for observable behavior changes, matching-rule edge cases, or bug fixes (test both happy paths and failure/fallback paths).

## Docs And Code Conventions

* Keep `AGENTS.md` in concise English; write `.agents/notes/` design notes, user-facing Qingdao policy UI copy, and email templates in Simplified Chinese.

* Never hardcode secrets, API keys, SMTP passwords, MySQL credentials, or admin tokens—load all configuration through `app/core/config.py` (`pydantic-settings`) from `.env`, and keep `.env.example` synchronized whenever settings change.

* Keep comments concise (explain non-obvious constraints, anti-scraping workarounds, Windows/Linux portability notes, or MySQL cross-region trade-offs only).

## Subsystem Constraints

* **Collectors & Multimodal Extraction (`app/collectors/`, `app/extractors/`)**: preserve per-domain session warmup, polite rate limiting, encoding repair, and proxy support from `requester.py`. Trigger VLM image-to-text only when cleaned HTML text falls below the configured length threshold (`< 150` chars) and valid policy images exist (filter QR codes, logos, and icons); extract `.pdf`/`.docx` attachments via `pdfplumber`/`python-docx` and route scanned PDFs to VLM. Always persist `content_type` (`TEXT` / `IMAGE` / `ATTACHMENT`) and `media_urls`.

* **AI Pre-Interpretation Pipeline (`app/ai/`)**: keep VLM behind an OpenAI-compatible client abstraction (`VLM_BASE_URL`, `VLM_API_KEY`, `VLM_MODEL`—no vendor-locked SDKs). Feed unified plain text into DeepSeek (`deepseek-chat` JSON mode) to produce both the 5 fixed interpretation sections and the 8-dimension matching rules in one validated call. Validate every output with Pydantic v2; retry up to 2 times with validation-error feedback before marking `AI_FAILED`. Skip re-inference when `content_hash` is unchanged unless `prompt_version` is explicitly bumped.

* **Matching Engine & Public API (`app/matching/`, `app/api/public/`)**: keep public questionnaire matching strictly login-free, deterministic, and LLM-free. Query only `status = 'PUBLISHED'` policies with `is_active = 1` and unexpired `deadline_at` using a single parameterized MySQL 8.4 query (`JSON_CONTAINS` / `JSON_LENGTH`—no N+1 queries across Korea–Hong Kong RTT). Serve reads through the bounded in-process TTL cache and invalidate it immediately on publish/unpublish/edit.

* **Admin Review & Auth (`app/api/admin/`)**: protect all review, source-management, and retry endpoints with JWT authentication; never expose plaintext credentials in responses. Support side-by-side verification (raw text or original `media_urls` images vs. AI interpretation), editing of matching tags, and mandatory audit entries in `policy_audit_logs` on every state change.

* **Frontend Web (`web/templates/`, `web/static/`)**: use native HTML + Tailwind CSS only (no SPA bundler or heavy JS framework). Keep the public flow focused on the 8-question form, matched-policy cards with the 5 fixed interpretation blocks plus official source links, and optional email subscription; keep admin pages minimal and functional.

* **Database & Migrations (`app/db/`, `alembic/`)**: target MySQL 8.4 LTS (`InnoDB`, `utf8mb4_0900_ai_ci`, `UTC+08:00`) via SQLAlchemy 2.0 Async (`asyncmy` + `cryptography` for `caching_sha2_password`) with `pool_pre_ping=True`. Construct connection URLs with `sqlalchemy.engine.URL.create()` from separate `DB_HOST`/`DB_PORT`/`DB_USER`/`DB_PASSWORD`/`DB_NAME` env vars (never raw string interpolation, so special characters in passwords never break parsing). Isolate environments via logical schemas on the Hong Kong instance (`qingdao_policy_dev` / `qingdao_policy_test` vs. `qingdao_policy_prod`). Never use PostgreSQL-only types or syntax (`JSONB`, `BIGSERIAL`, `TEXT[]`, `ANY()`). Every schema change must ship with a reversible Alembic migration and be tested against `qingdao_policy_dev` before touching `qingdao_policy_prod`.

* **Email Dispatch & Deployment (`app/notifiers/`, `deploy/`)**: enqueue `email_dispatch_logs` only when a policy transitions to `PUBLISHED` (never on raw scrape); enforce retry caps (`MAX_NOTIFY_ATTEMPTS = 5`) and signed one-click unsubscribe tokens. Keep `deploy/docker-compose.yml` and `deploy/Caddyfile` scoped to stateless compute on the Korea Azure 2C4G host (no local MySQL container in production compose).

## Verification

Run the narrowest check covering your change, then broader by risk (full table in [CONTRIBUTING.md](https://www.google.com/search?q=CONTRIBUTING.md)). Run each command separately if using Windows PowerShell 5.1; `&&` chaining requires PowerShell 7 (`pwsh`):

* Environment sync: `uv sync`

* Lint & format: `uv run ruff check .` and `uv run ruff format --check .`

* Type check: `uv run mypy app`

* Unit & matching tests: `uv run pytest tests/unit -q` (or targeted `uv run pytest tests/unit/test_matching.py -q`)

* Collector & AI contract tests (mocked HTTP/VLM/DeepSeek fixtures): `uv run pytest tests/contracts -q`

* Database migrations (against `qingdao_policy_dev` on MySQL 8.4): `uv run alembic upgrade head`, then `uv run alembic downgrade -1` and `uv run alembic upgrade head`

* Pre-release gate (PowerShell 7): `uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest -q`

Report explicitly if a relevant check cannot run; never silently skip it.
