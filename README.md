<<<<<<< HEAD
# Twiggy-Genie
=======
# Twiggy Genie

Twiggy Genie is a food ordering assistant backed by the Twiggy Commerce API. See the [architecture](ARCHITECTURE.md) and [implementation roadmap](ROADMAP.md).

## Run the backend locally

Install Python 3.12 or newer and Docker with Compose. Run the commands from the repository root in PowerShell.

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
docker compose up -d --wait db
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

On macOS or Linux, use `cp` to copy `.env.example` and `.venv/bin/python` for the virtual environment commands.

Open <http://127.0.0.1:8000/health>. It returns `{"status":"ok"}` once the app can connect to PostgreSQL. A database connection failure returns HTTP 503. The example settings use host port `5433` so the container can run alongside a local server on `5432`.
>>>>>>> a414e11 (chore: bootstrap FastAPI and local Postgres)
