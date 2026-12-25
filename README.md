# Twiggy Genie

Twiggy Genie is a food ordering assistant backed by the Twiggy Commerce API. See the [architecture](ARCHITECTURE.md) and [implementation roadmap](ROADMAP.md).

## Run the backend locally

Install Python 3.12 or newer and Docker with Compose if using containerized PostgreSQL.

Run the commands from the repository root in PowerShell.

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

If using Docker for PostgreSQL:

```powershell
docker compose up -d --wait db
```

If using local PostgreSQL, configure the existing database connection in `.env`.

## Apply database migrations

With PostgreSQL running, apply the current schema from the repository root.

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Seed the local catalogue

Place `restaurants.json` and `dishes.json` from the supplied dataset in `twiggy_genie_v1/`, or pass their directory with `--dataset-dir`.

Apply the migrations first, then run the importer from the repository root.

```powershell
.\.venv\Scripts\python.exe -m scripts.import_catalogue
```

The v1 files import 120 restaurants and 3,000 dishes. Running the command again updates rows by their source IDs. The importer preserves the `is_open` flags and allergen lists, stores prices in paise, and accepts spice level `0` because it appears in the v1 files.

## Start the backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

## API documentation

- Swagger UI: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

The health endpoint returns `{"status":"ok"}` once the application can connect to PostgreSQL. A database connection failure returns HTTP 503.

The example settings use host port `5433` for Docker PostgreSQL. Local PostgreSQL typically uses port `5432`.

On macOS or Linux, use `cp` to copy `.env.example` and `.venv/bin/python` for the virtual environment commands.