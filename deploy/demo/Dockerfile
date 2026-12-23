# The public demo in ONE container (build context: repository root).
#
#   gunicorn  → the API and the built SPA on $PORT (one origin: the refresh cookie needs no CORS)
#   celery    → worker with embedded beat (--pool solo): collection replays, VM 申請, 配置下發,
#               the simulated agents, the reaper and the nightly reset
#
# Free hosts give 512 MB and a fraction of a CPU, so the simulator containers of the local stack
# (vcsim, moto, the Redfish mockup, the fake hosts) are replaced by recorded snapshots and in-memory
# hosts (DEMO_LITE). Postgres and Redis are the host's managed services. See docs/deploy.md.

FROM node:22-alpine AS spa
RUN corepack enable
WORKDIR /app
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# The public demo's 試用 buttons: the seeded demo accounts share this password, and anyone may use it.
ARG VITE_DEMO_PASSWORD=xcmdb-demo
ARG VITE_PUBLIC_DEMO=true
ENV VITE_DEMO_PASSWORD=$VITE_DEMO_PASSWORD VITE_PUBLIC_DEMO=$VITE_PUBLIC_DEMO
RUN pnpm build-only

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    DJANGO_SETTINGS_MODULE=config.settings.prod \
    DEMO_LITE=true \
    DEMO_SPA_DIR=/app/spa \
    PORT=10000
RUN pip install --no-cache-dir uv==0.11.32 && useradd --system --uid 1000 --home /app app
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=app:app backend/ ./
COPY --from=spa --chown=app:app /app/dist /app/spa
COPY --chown=app:app deploy/demo/start.sh /app/start.sh
# collectstatic needs settings to import, not a database or real secrets
# collectstatic compresses Django's static files; the SPA gets the same .gz / .br next to each file
RUN DJANGO_SECRET_KEY=collectstatic-only DATABASE_URL=sqlite:////tmp/build.db DEMO_SPA_DIR= \
    python manage.py collectstatic --noinput \
 && python -m whitenoise.compress /app/spa \
 && chown -R app:app /app/staticfiles && chown app:app /app && chmod 755 /app/start.sh
USER app
EXPOSE 10000
CMD ["/app/start.sh"]
