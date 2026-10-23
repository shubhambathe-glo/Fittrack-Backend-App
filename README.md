# Fitness Tracking Backend

Multi-tenant fitness tracking API built with FastAPI, SQLAlchemy 2.0, and Pydantic v2. Provides JWT-based authentication, workout logging (strength + cardio), goal tracking with milestones, body measurements, and admin/tenant management — with strict per-tenant data isolation.

## Tech Stack

| Component | Technology |
|---|---|
| Framework | FastAPI 0.109 |
| ORM | SQLAlchemy 2.0 |
| Validation | Pydantic v2 + pydantic-settings |
| Database | SQLite (default; switchable via `DATABASE_URL`) |
| Auth | JWT via python-jose, password hashing via argon2 |
| Server | Uvicorn |
| Docs | OpenAPI 3.0 — Swagger UI (`/docs`) and ReDoc (`/redoc`) |

See `requirements.txt` for pinned versions.

## Features

- **JWT authentication** with role-based access (regular user vs. admin)
- **Workout management** — CRUD workouts with nested strength exercises and cardio activities
- **Goal system** — CRUD goals with milestone tracking
- **Body measurements** — record and list body measurement entries
- **Multi-tenant architecture** — every query is scoped to the user's tenant
- **Admin dashboard API** — user management (list, activate/deactivate, delete, stats)
- **Tenant management** — create tenants, list, and configure tenant settings (admin only)
- **Health check** — `/health` endpoint for monitoring

## Project Structure

```
fitness-backend/
├── run.py                  # Dev server entrypoint (uvicorn, port 8000, auto-reload)
├── requirements.txt        # Pinned dependencies
├── .env.example            # Environment variable template
└── app/
    ├── main.py             # FastAPI app: middleware, exception handlers, router mounting
    ├── api/
    │   ├── deps.py         # Auth dependencies (get_current_user, get_current_admin_user)
    │   ├── responses.py    # ResponseModel[T] / PaginatedResponse[T] envelope
    │   └── v1/routes/      # Active routers: auth, users, workouts, goals,
    │                       # measurements, admin, tenants
    ├── core/
    │   ├── config.py       # Settings (env-driven)
    │   └── security.py     # Password hashing (argon2) + token helpers
    ├── db/
    │   ├── session.py      # Engine, SessionLocal, get_db (canonical)
    │   ├── base.py         # Declarative Base
    │   └── init_db.py      # create_all + default tenant seeding
    ├── models/             # SQLAlchemy models (auth/, workout_management/, goals/)
    └── schemas/            # Pydantic request/response schemas
```

> **Note:** `app/routers/` and `app/core/auth.py` are legacy duplicates kept only for
> reference — do not use or extend them. Active routes live in `app/api/v1/routes/`.

## Getting Started

```bash
git clone https://github.com/shubhambathe-glo/Fittrack-Backend-App.git
cd fitness-backend

# 1. Create and activate a virtualenv
python3 -m venv venv
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env

# 4. Create tables + seed default tenants (idempotent — safe to re-run)
python -m app.db.init_db

# 5. Start the dev server
python run.py
```

- API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/health

**Production:**

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Environment Variables

Copy `.env.example` to `.env` and adjust. All variables are read by `app/core/config.py`.

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | No | `sqlite:///./fitness_tracking.db` | SQLAlchemy connection string (SQLite default; PostgreSQL-ready) |
| `SECRET_KEY` | **Yes in production** | `dev-secret-change-me` | JWT signing key — must be changed before deploying |
| `ENVIRONMENT` | No | `development` | `development` or `production` |
| `DEBUG` | No | `True` | Enable debug behavior |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` | No | — | Email notifications (future use) |
| `AZURE_STORAGE_CONNECTION_STRING` | No | — | Azure Blob storage for workout media (future use) |

## API Overview

Base URL prefix: `/api/v1` (configured via `API_V1_PREFIX` in `app/core/config.py`).

| Route group | Prefix | Auth | Endpoints |
|---|---|---|---|
| Auth | `/api/v1/auth` | Public | `POST /register`, `POST /login` |
| Users | `/api/v1/users` | JWT | `GET /me`, `PUT /me/profile`, `PUT /me/notifications`, `POST /me/consents` |
| Workouts | `/api/v1/workouts` | JWT | `POST ""`, `GET ""`, `GET /{id}`, `PUT /{id}`, `DELETE /{id}`, plus sub-resources: `POST/PUT/DELETE /{id}/strength-exercises[/{exercise_id}]` and `POST/PUT/DELETE /{id}/cardio-activities[/{activity_id}]` |
| Goals | `/api/v1/goals` | JWT | `POST ""`, `GET ""`, `GET /{id}`, `PUT /{id}`, `DELETE /{id}`, `POST /{id}/milestones`, `PUT /{id}/milestones/{milestone_id}` |
| Measurements | `/api/v1/measurements` | JWT | `POST ""`, `GET ""` |
| Admin | `/api/v1/admin` | **Admin JWT** | `GET /users`, `GET /users/{id}`, `PATCH /users/{id}/activate`, `PATCH /users/{id}/deactivate`, `DELETE /users/{id}`, `GET /users/stats/summary` |
| Tenants | `/api/v1/tenants` | **Admin JWT** | `POST ""`, `GET ""`, `PUT /{id}/config` |

Interactive documentation is auto-generated from the code:

- Swagger UI: `/docs`
- ReDoc: `/redoc`
- OpenAPI schema: `/openapi.json`

## Authentication

1. Register a user: `POST /api/v1/auth/register`
2. Obtain a token: `POST /api/v1/auth/login`
3. Send it as a Bearer token on every subsequent request:

```bash
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v1/users/me
```

- Tokens expire after `ACCESS_TOKEN_EXPIRE_MINUTES` (default 60).
- Admin-only endpoints require a user with `is_admin=True` (enforced by the `get_current_admin_user` dependency in `app/api/deps.py`).

## Response Envelope

All endpoints return a consistent JSON envelope via `ResponseModel[T]` / `PaginatedResponse[T]` (`app/api/responses.py`):

```json
{
  "success": true,
  "data": { "...": "resource payload" },
  "message": "Workout created successfully"
}
```

List endpoints return `PaginatedResponse[T]`, which adds pagination metadata (`page`, `page_size`, `total`, `pages`).

## Database

- **Default is SQLite** (`sqlite:///./fitness_tracking.db`) — the `DATABASE_URL` in `.env` switches to PostgreSQL or any other SQLAlchemy-supported database.
- SQLite runs with WAL mode and tuned session settings in `app/db/session.py` (deliberate — do not remove).
- **No Alembic migrations yet**: schema is created via `Base.metadata.create_all` in `python -m app.db.init_db`. Changing a model will **not** alter an existing SQLite DB — delete `fitness_tracking.db*` (including `-shm`/`-wal` files) and re-run init, or add migrations deliberately.
- Tenant seeding is idempotent: re-running `python -m app.db.init_db` skips seeding if tenants already exist.

## Testing

`pytest` and `httpx` are declared in `requirements.txt`, but no test suite exists yet. Tests should live in a top-level `tests/` directory and run with:

```bash
pytest
```

## Roadmap

**Done**
- Core workout tracking (strength + cardio), goals with milestones, body measurements
- JWT auth with role-based access
- Multi-tenant isolation
- Admin user & tenant management APIs

**Planned**
- Multi-factor authentication
- Email notification infrastructure (SMTP settings already scaffolded)
- Advanced analytics engine
- Workout templates & media uploads (models exist, endpoints pending)
- Alembic migrations
- Test suite coverage
