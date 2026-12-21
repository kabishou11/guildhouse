# ---- stage 1: build the WebUI
FROM node:24-alpine AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- stage 2: runtime (non-root, token-gated, loopback-friendly)
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GUILDHOUSE_DATA=/data
WORKDIR /app

RUN useradd --create-home --uid 10001 guildhouse \
    && mkdir -p /data \
    && chown -R guildhouse:guildhouse /data

COPY pyproject.toml README.md README.zh-CN.md LICENSE ./
COPY src ./src
COPY --from=web /app/src/guildhouse/static ./src/guildhouse/static

RUN pip install --no-cache-dir . \
    && rm -rf /root/.cache

USER guildhouse
VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8787/api/v1/health', timeout=2).status == 200 else 1)"

# Inside the container we must listen on all interfaces; publish it to loopback only (see docker-compose.yml).
ENV GUILDHOUSE_HOST=0.0.0.0 \
    GUILDHOUSE_ALLOW_REMOTE=1

CMD ["guild", "serve"]
