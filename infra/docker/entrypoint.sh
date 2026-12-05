#!/bin/sh
# Container entrypoint: one image, several roles.
set -eu
role="${1:-api}"
shift || true
case "$role" in
  api)
    # Behind the load balancer: trust its X-Forwarded-* headers for client addresses.
    exec uvicorn claimpilot.app.main:app --host 0.0.0.0 --port 8000 \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}" "$@"
    ;;
  worker)
    exec python -m claimpilot.worker "$@"
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  seed-demo)
    # Demo data for a fresh deployment: synthetic policies, policy wording, demo users.
    claimgen generate --n "${SEED_CLAIMS:-300}" --seed 42 --no-render --out /tmp/synthetic
    python -m claimpilot.rag.ingest
    exec python -m claimpilot.app.seed --data-dir /tmp/synthetic
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
