# Stage 1: Build mco_curator_x64.so (exact Debian Bookworm ABI) & pack mco_curator.pbo
FROM debian:bookworm-slim AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ python3 binutils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY ext/ /src/ext/
COPY addon/ /src/addon/
COPY tools/ /src/tools/

RUN chmod +x /src/ext/build_linux.sh /src/tools/pack_pbo.py \
    && /src/ext/build_linux.sh

# Stage 2: Slim Python runtime for sidecar + Zeus web dashboard
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY sidecar/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY sidecar/ /app/sidecar/
COPY maps/ /app/maps/
COPY data/ /app/data/
COPY --from=builder /src/out/@mco_curator /staged/@mco_curator
COPY docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh

ENTRYPOINT ["/app/docker-entrypoint.sh"]
