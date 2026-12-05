#!/usr/bin/env bash
# Runs once, on first start of an empty Postgres volume.
# Creates the Langfuse database next to the app database and enables pgvector.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  CREATE EXTENSION IF NOT EXISTS vector;
  CREATE EXTENSION IF NOT EXISTS pgcrypto;
  SELECT 'CREATE DATABASE langfuse'
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'langfuse')\gexec
  SELECT 'CREATE DATABASE claimpilot_test'
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'claimpilot_test')\gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname claimpilot_test <<-SQL
  CREATE EXTENSION IF NOT EXISTS vector;
  CREATE EXTENSION IF NOT EXISTS pgcrypto;
SQL
