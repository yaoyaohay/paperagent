# PaperAgent backend

## Stack
- FastAPI (`app/`)
- **Dedicated** PostgreSQL database via SQLAlchemy + psycopg (`DATABASE_URL`)
- JWT auth (`/api/auth/register|login|me`)
- Per-user files under `PA_DATA_PATH/users/{user_id}/` (papers / index / reports)
- Model API keys: prefer `model_configs` per user; fallback root `.env` `OPENAI_*`

## Config
1. Copy `backend/.env.example` → `backend/.env`
2. Default DB name: `paperagent_app`（与其它产品的 `paperagent` 库隔离）
3. Keep root `.env` for LLM fallback / proxy / HF mirror

## Schema (owned)
- `users`
- `system_config`
- `model_configs`
- `papers`
- `comparisons`

## Init / smoke
```powershell
.\.venv\Scripts\python.exe scripts\init_postgres.py
.\.venv\Scripts\python.exe main.py
```

- Health: `GET /api/health` → `database: ok`
- UI: open `/` → register / login → upload & compare

## Optional: per-user model key
Users must configure API in the UI (「API 配置」). Credentials are stored in
`model_configs` and are **required** to run comparisons — project root `.env`
is no longer used as a product fallback for LLM calls.
