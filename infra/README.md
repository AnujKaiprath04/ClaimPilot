# Infra

- `postgres/init/` runs once on an empty Postgres volume: enables `vector` and
  `pgcrypto`, and creates the `langfuse` and `claimpilot_test` databases.
- The local stack is defined in the root `compose.yaml` so `docker compose up`
  works from the repository root.
- Production Dockerfiles and AWS deployment notes arrive in Phase 9.
