# Money Tracker

Personal web app that replaces Notion daily notes. FastAPI + Neon Postgres + Jinja/Tailwind. Installable PWA.

## Run locally (Windows PowerShell)
```powershell
.\venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env      # then edit .env: DATABASE_URL, APP_PASSWORD, SECRET_KEY
pytest                      # all tests should pass
uvicorn main:app --reload
```
Open http://127.0.0.1:8000 and log in with APP_PASSWORD. Tables and the three accounts are created on startup.

## Deploy on Render
- Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
- Also set PYTHON_VERSION=3.12.8 (or use render.yaml)
- Environment: DATABASE_URL, APP_PASSWORD, SECRET_KEY, HTTPS_ONLY=1

## How the daily check works
computed = last saved actual balance before the day + all IN since then - all OUT since then.
Compare with the actual balance you type for that day. A mismatch means a missing or wrong entry.
"Paid for me" entries never touch the balance.

## Files
- models.py: tables | crud.py: all reads/writes | balance.py: the daily check
- main.py: routes and login | templates/: screens | tests/: pytest (built from real January data)
