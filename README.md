# Document Management & Processing System

A modular backend application built with **FastAPI** and **PostgreSQL** for multi-user PDF document management, asynchronous text extraction, full-text search, RBAC authorization, and scoped external API key integrations.

---
 
## Quickstart

### 1. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configure Environment Variables
In `.env`, update `DATABASE_URL` and `JWT_SECRET_KEY`:


### 3. Apply Database Migrations
Ensure your target PostgreSQL database exists (e.g. `doc_processor`), then run:
```powershell
alembic upgrade head
```

### 4. Run the Development Server
```powershell
uvicorn app.main:app --reload
```
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **Health Check:** `GET http://127.0.0.1:8000/api/v1/health`

### 5. Run the Automated Test Suite
```powershell
pytest -v
```

---

## Project Architecture

The application follows a layered architecture (`API -> Service -> Repository -> Database`):

```text
doc_processor/
├── alembic/                    # Database migrations (4326b22137d6, ad75ffe287d9)
├── app/
│   ├── main.py                 # App factory, CORS, request-ID & security headers, error handlers
│   ├── core/
│   │   ├── config.py           # Typed settings via pydantic-settings
│   │   ├── security.py         # Argon2id password hashing, JWT, SHA-256 & HMAC-SHA256 helpers
│   │   ├── logging.py          # ContextVar request-ID correlation filter & logging setup
│   │   ├── rate_limit.py       # Thread-safe sliding-window rate limiter
│   │   └── exceptions.py       # Domain exceptions and uniform JSON error handlers
│   ├── db/
│   │   ├── base.py             # Declarative Base, PostgreSQL naming conventions, mixins
│   │   └── session.py          # Connection pool, SessionLocal, get_db dependency
│   ├── models/                 # SQLAlchemy 2.0 ORM models (User, Document, DocumentPage, RefreshToken, ApiKey)
│   ├── schemas/                # Strict Pydantic v2 request/response contracts
│   ├── repositories/           # Data access, column projection, eager loading, FTS queries
│   ├── services/               # Auth, User, Document, Storage, PDFParser, ApiKey services
│   ├── tasks/                  # Isolated BackgroundTasks worker for async PDF extraction
│   └── api/
│       ├── deps.py             # get_db, get_current_user, require_roles, verify_api_key
│       └── v1/                 # health, auth, users, documents, api_keys, external routers
├── storage/uploads/            # UUID-named local PDF storage
├── tests/                      # Unit & PostgreSQL integration tests (38 passing tests)
├── .env.example
├── alembic.ini
├── pyproject.toml
└── requirements.txt
```

---

## Implementation Updates & Reasoning (Phases 1–9)

### Phase 1: Project Foundation, Configuration & PostgreSQL Connectivity
- **Updates:** Created the modular folder skeleton, `.env.example`, `app/core/config.py`, `app/db/base.py`, `app/db/session.py`, Alembic configuration (`alembic/`), and `GET /api/v1/health` (`app/api/v1/health.py`).
- **Reasoning:**
  - Separating layers into dedicated packages keeps HTTP routing, business logic, and SQL persistence decoupled.
  - Validating `DATABASE_URL` and `JWT_SECRET_KEY` (min 32 chars) via `pydantic-settings` fails fast at startup on missing or invalid configuration.
  - Explicit SQLAlchemy pool configuration (`pool_size`, `max_overflow`, `pool_pre_ping`) and `get_db()` (`commit` / `rollback` / `close`) guarantee safe connection reuse under concurrent traffic.
  - Standardized constraint naming conventions (`POSTGRES_NAMING_CONVENTION`) ensure Alembic migrations can cleanly modify or drop constraints later.

### Phase 2: Database Modeling, Validation & Error Handling
- **Updates:** Implemented `User`, `Document`, `DocumentPage`, `RefreshToken`, and `ApiKey` models (`app/models/`), generated and applied initial migration `4326b22137d6`, created separate Pydantic schemas (`app/schemas/`), and added `AppException` + global handlers (`app/core/exceptions.py`, `app/main.py`).
- **Reasoning:**
  - **UUID primary keys** prevent ID enumeration and avoid exposing record counts.
  - **`StrEnum` with `native_enum=False`** enforces valid role/status values via `CHECK` constraints without PostgreSQL `ALTER TYPE` migration friction.
  - **`ON DELETE CASCADE` + `passive_deletes=True`** lets PostgreSQL cascade user deletions efficiently at the DB level.
  - **Separate input/output schemas + `extra="forbid"`** prevent mass-assignment attacks (e.g. injecting `"role": "admin"` during registration) and ensure `hashed_password`, `stored_path`, and `key_hash` never leak in responses.
  - **Centralized exception handlers** keep business services independent of HTTP and suppress internal tracebacks on `500` responses while attaching `request_id`.

### Phase 3: JWT Authentication (Access & Refresh Tokens)
- **Updates:** Implemented `app/core/security.py`, `app/repositories/user_repo.py`, `app/repositories/token_repo.py`, `app/services/auth_service.py`, `get_current_user` (`app/api/deps.py`), and `/auth/register`, `/auth/login`, `/auth/token`, `/auth/refresh`, `/auth/logout` (`app/api/v1/auth.py`).
- **Reasoning:**
  - **Argon2id (`argon2-cffi`)** provides memory-hard password hashing.
  - **Short-lived stateless access JWT + DB-backed refresh token** balances fast signature verification with server-side session revocation.
  - **`type` (`access` vs `refresh`) and `jti` claims** prevent refresh tokens from being accepted on bearer endpoints and guarantee unique hashes per issued token.
  - **Refresh rotation with replay detection** revokes all active refresh tokens for a user if an already-revoked token is replayed.

### Phase 4: Authorization & Role-Based Access Control (RBAC)
- **Updates:** Added `require_roles(*allowed_roles)` and `AdminUser` (`app/api/deps.py`), `UserService` (`app/services/user_service.py`), object-level ownership checks in `DocumentService` (`app/services/document_service.py`), and `/users/me`, `/users`, `/users/{user_id}/role` (`app/api/v1/users.py`).
- **Reasoning:**
  - Combining **role checks** (blocking `viewer` from writes) with **ownership checks** (`document.owner_id == current_user.id or role == admin`) prevents Broken Object Level Authorization (IDOR).
  - Blocking admin self-demotion prevents accidental lockout of administrative privileges.

### Phase 5: Document CRUD, Secure PDF Uploads & Synchronous Parsing
- **Updates:** Built `StorageService` (`app/services/storage_service.py`), `PDFParser` wrapping `pypdf` (`app/services/pdf_parser.py`), `DocumentRepository` (`app/repositories/document_repo.py`), and `/documents` CRUD routes (`app/api/v1/documents.py`).
- **Reasoning:**
  - Multi-layer upload validation (`.pdf` extension, `Content-Type`, `%PDF-` magic bytes, chunked max-size check, and UUID storage filenames) protects against spoofed files, path traversal, and oversized payloads.
  - Stripping NUL (`\x00`) bytes from extracted PDF text prevents PostgreSQL `TEXT` insertion errors.
  - Physical files are deleted only after DB deletion commits to avoid orphan states on rollback.

### Phase 6: Asynchronous Background Processing
- **Updates:** Implemented `process_document_task` (`app/tasks/document_tasks.py`), updated `POST /documents` to return `202 Accepted` (`status="pending"`), and added `GET /documents/{id}/status` and `POST /documents/{id}/reprocess`.
- **Reasoning:**
  - Offloading PDF parsing via `BackgroundTasks` prevents slow uploads from blocking HTTP clients.
  - Committing the `pending` row before scheduling the task and opening a fresh `SessionLocal()` inside the worker prevents race conditions and closed-session errors.
  - Enforcing `409 Conflict` on invalid reprocess states prevents duplicate concurrent extraction jobs.

### Phase 7: Database Indexing, Query Optimization, Pagination & Filtering
- **Updates:** Added composite B-Tree index `(owner_id, status, created_at DESC)` and persisted `TSVECTOR` column `search_vector` with a `GIN` index (`alembic/versions/ad75ffe287d9_add_document_indexes_and_fts.py`), `load_only()` column projection, `selectinload`/`joinedload`, pagination, sorting, and `websearch_to_tsquery` filtering.
- **Reasoning:**
  - Normalizing `_`, `-`, and `.` in `original_filename` inside `search_vector` ensures natural keyword matching across both filenames and extracted PDF content.
  - Excluding `extracted_text` and `search_vector` from list queries keeps list responses fast and small.
  - Verified index usage via PostgreSQL `EXPLAIN ANALYZE` and constant query counts to avoid N+1 patterns.

### Phase 8: API Key Authentication for External Applications
- **Updates:** Added keyed HMAC-SHA256 helpers (`app/core/security.py`), `ApiKeyScope` (`documents:read`, `documents:ingest`), `ApiKeyRepository`, `ApiKeyService`, `verify_api_key` (`X-API-Key` header in `app/api/deps.py`), `/api-keys` CRUD (`app/api/v1/api_keys.py`), and `/external/documents/ingest` & `/external/documents/search` (`app/api/v1/external.py`).
- **Reasoning:**
  - Prefix indexing (`dmp_live_<prefix>_<secret>`) + constant-time HMAC verification enables fast lookup without storing plaintext secrets.
  - Stateful, scoped API keys allow external integrations to run long-lived automated workflows with granular scopes (`documents:ingest`, `documents:read`), `last_used_at` auditing, and instant revocation.

### Phase 9: Security Hardening, Testing & API Documentation
- **Updates:** Added `contextvars` request-ID log tracing across HTTP and background tasks (`app/core/logging.py`), `CORSMiddleware` (production wildcard block), security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), `SlidingWindowRateLimiter` (`429` + `Retry-After`) on `/auth/login`, `/auth/token`, and `/external/*`, OpenAPI tags/error schemas, and expanded the automated test suite to **38 passing tests**.
- **Reasoning:**
  - `contextvars` carries the originating `request_id` into background worker logs for end-to-end debugging.
  - Rate limiting, strict CORS allowlists, security headers, and documented `ErrorResponse` contracts harden the API perimeter and simplify client integration.

---

