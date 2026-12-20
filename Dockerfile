# The API, the worker and the tools for running them. The face model is not in here: its licence does
# not allow passing it on. See docs/how-to/run-in-production.md.

FROM pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30 AS database

# pg_dump has to fit the version of the database, so it comes from the same image.
RUN mkdir -p /tools/lib /tools/bin \
 && cp /usr/lib/postgresql/16/bin/pg_dump /usr/lib/postgresql/16/bin/pg_restore /tools/bin/ \
 && ldd /tools/bin/* | awk '$3 ~ /^\// {print $3}' | sort -u \
    | grep -vE '/(libc|libm|libresolv|libssl|libcrypto|libz)\.so' | xargs cp -Lt /tools/lib


FROM python:3.11-slim-trixie@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf AS build

WORKDIR /build
RUN python -m venv /app/venv
# Packages first: they change less often than the code, and then do not have to be installed again.
COPY pyproject.toml constraints.txt README.md LICENSE ./
RUN mkdir src && /app/venv/bin/pip install --no-cache-dir --only-binary :all: --no-binary face-recognition-pipeline \
      -c constraints.txt ".[ml,metrics]" \
 # insightface asks for the OpenCV that needs a screen; the other one is the same without windows.
 && /app/venv/bin/pip uninstall -y opencv-python opencv-python-headless face-recognition-pipeline \
 && /app/venv/bin/pip install --no-cache-dir --only-binary :all: --no-deps -c constraints.txt opencv-python-headless
COPY src src
RUN /app/venv/bin/pip install --no-cache-dir --no-deps . && /app/venv/bin/pip uninstall -y pip setuptools


FROM python:3.11-slim-trixie@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf

COPY --from=database /tools/bin /usr/local/bin
COPY --from=database /tools/lib /usr/local/lib/postgres
RUN echo /usr/local/lib/postgres > /etc/ld.so.conf.d/postgres.conf && ldconfig && pg_dump --version \
 && pip uninstall -y pip setuptools wheel \
 && mkdir -p /home/app && chmod 755 /home/app
COPY --from=build /app/venv /app/venv
WORKDIR /app
COPY alembic.ini ./
COPY alembic alembic
COPY infra/production/alertmanager.example.yml infra/production/

# MPLCONFIGDIR: a library of insightface wants to write there, and only /tmp is writable.
ENV PATH=/app/venv/bin:$PATH HOME=/home/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp
USER 1000:1000
CMD ["python", "-m", "fr_ingest"]
