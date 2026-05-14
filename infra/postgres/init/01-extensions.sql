-- Applied on first Postgres startup only (docker-entrypoint-initdb.d).
CREATE EXTENSION IF NOT EXISTS vector;
