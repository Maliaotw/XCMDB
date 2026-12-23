FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

# openssh-client: Ansible (配置下發) talks to the hosts with the system ssh binary
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir uv==0.11.32 \
 && useradd --system --uid 1000 --home /app app \
 && install -d -o app -g app -m 700 /var/lib/xcmdb/ssh \
 && install -d -o app -g app -m 755 /var/lib/xcmdb/ssh-public \
 && install -d -o app -g app -m 755 /var/lib/xcmdb/agent-keys

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY --chown=app:app . .
# collectstatic needs settings to import, not a database or real secrets
RUN DJANGO_SECRET_KEY=collectstatic-only DATABASE_URL=sqlite:////tmp/build.db \
    DJANGO_SETTINGS_MODULE=config.settings.prod python manage.py collectstatic --noinput \
 && chown -R app:app /app/staticfiles && chown app:app /app

USER app
EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]
