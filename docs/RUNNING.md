# Running the Auth Service

## Prerequisites

- Python 3.10+
- Redis (via Docker or native)

## Setup

**1. Install dependencies**
```
pip install -e .
```

**2. Configure environment**
```
copy .env.example .env
```
The defaults in `.env.example` work for local development — no changes needed unless you use a non-standard Redis port.

**3. Apply database migrations**
```
alembic upgrade head
```
This creates `auth.db` at the project root with the `users` table.

**4. Start Redis**

Docker (recommended):
```
docker run -d -p 6379:6379 redis:latest
```

WSL:
```
sudo apt install redis-server && redis-server
```

## Run

```
uvicorn app.main:app --reload
```

The server starts on `http://127.0.0.1:8000`.

On startup the server benchmarks Argon2id (3 samples, ~180ms). If it raises a `RuntimeError` about timing, the hardware is outside the 40–100ms target — contact the team.

## Verify

```
curl http://127.0.0.1:8000/health
```

Expected response when both services are up:
```json
{"status": "ok", "db": "ok", "redis": "ok"}
```

If Redis is not running:
```json
{"status": "degraded", "db": "ok", "redis": "error: ..."}
```

## Interactive docs

```
http://127.0.0.1:8000/docs
```
