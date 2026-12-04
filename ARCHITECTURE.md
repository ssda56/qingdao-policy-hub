# Architecture

## Four-Stage Decoupled Pipeline

1. **Collectors & Multimodal Extraction (`app/collectors/`, `app/extractors/`)**: scrapes official Qingdao HRSS and Housing Bureau pages with per-domain warmup and URL/title deduplication. Policies with `< 150` chars of HTML text and valid images route through an OpenAI-compatible VLM API; `.pdf`/`.docx` attachments are parsed locally (scanned PDFs fall back to VLM).
2. **DeepSeek Pre-Interpretation (`app/ai/`)**: converts unified plain text into 5 fixed user-facing interpretation sections and 8 structured matching constraints in one JSON-mode call, validated by Pydantic v2 (up to 2 retries on validation error).
3. **Admin Review State Machine (`app/api/admin/`)**: `DISCOVERED -> AI_PROCESSING -> PENDING_REVIEW -> PUBLISHED / REJECTED / EXPIRED` (with `AI_FAILED` for retryable failures), plus explicit withdrawal `PUBLISHED -> PENDING_REVIEW` via `POST /api/admin/policies/{id}/unpublish`. Every decision and withdrawal writes to `policy_audit_logs`; withdrawal clears `published_at` and invalidates the public cache.
4. **Zero-Login Deterministic Matching & Email Dispatch (`app/matching/`, `app/notifiers/`)**: public queries read only `PUBLISHED` + `is_active = 1` records using a single MySQL 8.4 query backed by an in-process TTL cache; transitioning to `PUBLISHED` enqueues `email_dispatch_logs`. The `UNIQUE(policy_id, subscription_id)` constraint prevents duplicate notifications after an unpublish/republish cycle.

## Cloud Topology

- **Compute**: South Korea Azure Linux VM (2C4G) running stateless Docker Compose (`FastAPI` + `Caddy` automatic HTTPS for Name.com domain).
- **Database**: Single Hong Kong managed MySQL 8.4 LTS instance (2C8G, `UTC+08:00`) isolated into logical schemas (`qingdao_policy_prod`, `qingdao_policy_dev`, `qingdao_policy_test`).
