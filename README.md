# Ecommerce FastAPI

An async **FastAPI + Jinja2 + HTMX + SQLAlchemy 2.0** recreation of `ecommerce_django`, featuring LKR-based pricing, a faceted product catalog, custom accounts & profiles, guest-and-user carts with login merging, multi-payment checkout (Cash on Delivery + PayPal with live LKR→USD conversion), branded HTML invoice emails, media orphan cleanup, and a custom HTMX Admin Panel.

## Tech Stack

- **Web framework**: `fastapi[standard]` (async routes, Starlette sessions, Uvicorn)
- **Templates & interactivity**: Jinja2 + HTMX 2.x (live faceted filters, pagination, live variation stock/price, cart quantity controls, inline admin configuration editing)
- **ORM & migrations**: Async SQLAlchemy 2.0 (`aiosqlite` for dev, `asyncpg` for PostgreSQL) + Alembic
- **Auth & security**: Argon2id password hashing + transparent verification & auto-rehash for migrated Django `pbkdf2_sha256` hashes, `itsdangerous` signed tokens, CSRF validation, and 1-hour idle session expiry
- **Email & HTTP**: `aiosmtplib` (async SMTP with inline CID logo invoices) and `httpx` (cached LKR→USD rate)
- **Media**: Pillow validation + automatic old-file deletion on replace/delete + CLI orphan sweep

## Project Layout

```text
ecommerce_fastapi/
├── alembic/                 # Async Alembic migrations
├── app/
│   ├── main.py              # FastAPI app factory, middleware, static/media mounts
│   ├── config.py            # pydantic-settings (.env)
│   ├── database.py          # Async engine & session dependency
│   ├── security.py          # Argon2 + Django PBKDF2 verify, tokens, CSRF
│   ├── middleware.py        # 1-hour idle session timeout + CSRF bootstrap
│   ├── templating.py        # Jinja2 setup, flashes, pagination, shared context
│   ├── dependencies.py      # Current user, login/admin guards, CSRF assertion
│   ├── models/              # 12 async SQLAlchemy models + SoftDeleteMixin
│   ├── services/            # Media, async email, LKR->USD currency, cart, orders
│   ├── routers/             # pages, store, accounts, carts, orders, admin
│   ├── static/              # Storefront CSS, JS, fonts, images
│   └── templates/           # Jinja2 pages, HTMX partials, emails, admin UI
├── scripts/
│   ├── create_superuser.py  # Create an active superadmin account
│   ├── cleanup_orphan_media.py # Sweep unreferenced files in media/ (--dry-run)
│   └── migrate_from_django.py  # Import ecommerce_django SQLite data & media/
└── tests/                   # Async pytest + httpx test suite
```

## Getting Started

1. Create and activate a virtual environment:

   ```bash
   python -m venv .venv
   # Windows
   .venv\Scripts\activate
   # macOS / Linux
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   # Local development (SQLite + pytest)
   pip install -e ".[dev]"

   # Production with PostgreSQL
   pip install -e ".[postgres]"
   ```

3. Configure `.env`:

   ```bash
   cp .env-sample .env
   ```

4. Run Alembic migrations:

   ```bash
   alembic upgrade head
   ```

5. Seed catalog data (Company, Categories, Attributes, Products, Configurations, Gallery) and create a superuser:

   ```bash
   python -m app.seed
   python scripts/create_superuser.py
   ```

   *(Alternatively, migrate full legacy data & media from `ecommerce_django` with `python scripts/migrate_from_django.py --reset`.)*

6. Start the development server:

   ```bash
   uvicorn app.main:app --reload
   ```

   *(Alternatively, `fastapi dev app/main.py` also works for local development.)*

   - Storefront: `http://127.0.0.1:8000/`
   - Admin panel: `http://127.0.0.1:8000/admin/`

## Useful Commands

- **Run test suite**:

  ```bash
  pytest
  ```

- **Sweep orphaned media files**:

  ```bash
  python scripts/cleanup_orphan_media.py --dry-run
  python scripts/cleanup_orphan_media.py
  ```

- **Production run (behind a reverse proxy such as Nginx)**:

  ```bash
  # With PostgreSQL (DB_ENGINE=postgresql)
  uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 4 --proxy-headers --forwarded-allow-ips="*"

  # With SQLite (keep --workers 1 to avoid SQLite write-lock contention)
  uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips="*"
  ```
