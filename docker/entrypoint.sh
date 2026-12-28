#!/bin/sh
# One image, several roles: init-secrets | api | worker | any manage.py command.
set -eu

SECRETS_DIR="${SECRETS_DIR:-/run/courses}"

load_secrets() {
  if [ -z "${DJANGO_SECRET_KEY:-}" ] && [ -f "$SECRETS_DIR/django_secret_key" ]; then
    DJANGO_SECRET_KEY="$(cat "$SECRETS_DIR/django_secret_key")"
    export DJANGO_SECRET_KEY
  fi
  if [ -z "${DATABASE_URL:-}" ] && [ -f "$SECRETS_DIR/db_password" ]; then
    DATABASE_URL="postgres://courses:$(cat "$SECRETS_DIR/db_password")@${DB_HOST:-db}:5432/courses"
    export DATABASE_URL
  fi
}

case "${1:-api}" in
  init-secrets)
    # Runs once per server. Existing values are never replaced.
    umask 022
    for name in django_secret_key db_password; do
      if [ ! -s "$SECRETS_DIR/$name" ]; then
        python -c "import secrets; print(secrets.token_hex(32), end='')" > "$SECRETS_DIR/$name"
        echo "Generated $name"
      fi
    done
    ;;
  api)
    load_secrets
    python manage.py migrate --noinput
    python manage.py ensure_admin
    if [ "${SEED_DEMO:-false}" = "true" ]; then python manage.py seed_demo; fi
    exec gunicorn config.wsgi:application -c docker/gunicorn.conf.py
    ;;
  worker)
    load_secrets
    exec celery -A config worker --beat --schedule /tmp/celerybeat-schedule \
      --loglevel INFO --concurrency "${WORKER_CONCURRENCY:-2}"
    ;;
  worker-health)
    load_secrets
    exec celery -A config inspect ping --destination "celery@$(hostname)" --timeout 8
    ;;
  *)
    load_secrets
    exec python manage.py "$@"
    ;;
esac
