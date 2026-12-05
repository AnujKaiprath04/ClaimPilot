# syntax=docker/dockerfile:1.7
# One image for the API, the claim workers and one-off tasks (migrations, seeding).
#   docker build -t claimpilot .
#   docker run claimpilot                      # API on :8000
#   docker run claimpilot worker               # claim worker
#   docker run claimpilot migrate | seed-demo  # one-off tasks

FROM python:3.12-slim-bookworm AS build
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-group ml --no-install-project
COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY backend ./backend
COPY data/claimgen ./data/claimgen
COPY data/policy ./data/policy
COPY models/fraud ./models/fraud
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-group ml

FROM python:3.12-slim-bookworm AS runtime
# No system packages needed: the wheels (ONNX Runtime, headless OpenCV, XGBoost,
# PyMuPDF) bundle their libraries. Runs as an unprivileged user.
RUN useradd --system --uid 10001 --home /app claimpilot
WORKDIR /app
COPY --from=build --chown=claimpilot:claimpilot /app /app
COPY --chmod=755 infra/docker/entrypoint.sh /usr/local/bin/entrypoint
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 APP_ENV=production WORKER_MODE=external
USER claimpilot
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1
ENTRYPOINT ["entrypoint"]
CMD ["api"]
