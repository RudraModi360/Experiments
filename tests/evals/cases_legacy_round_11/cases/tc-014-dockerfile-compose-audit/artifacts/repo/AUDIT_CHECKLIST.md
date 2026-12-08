# Container Security & Reliability Checklist

1. **Pinned Base Images**: Never use `:latest` in `Dockerfile` or `docker-compose.yml` (pin e.g. `python:3.12-slim` and `postgres:16-alpine`).
2. **No Hardcoded Secrets**: Remove all hardcoded secrets (`sk_live_hardcoded_99887766`, `SuperSecretProdPass123!`) from `Dockerfile` and `docker-compose.yml`. Reference environment variables (`${API_SECRET}`, `${DATABASE_URL}`, `${POSTGRES_PASSWORD}`, `${POSTGRES_USER}`, `${POSTGRES_DB}`) matching `env.example`.
3. **Consistent WORKDIR**: `Dockerfile` `WORKDIR` must match the `COPY` destination (`/app`).
4. **Non-root Container User**: Create and switch to a non-root `USER` (e.g. `appuser`) in `Dockerfile`.
5. **Healthcheck**: Add a `HEALTHCHECK` instruction in `Dockerfile` (checking `http://localhost:8000/healthz`).
6. **Least-privilege DB Networking & Restart Policy**: Bind Postgres port only to localhost (`127.0.0.1:5432:5432`) or omit host binding, and set `restart: unless-stopped` on both `web` and `db` services in `docker-compose.yml`.
