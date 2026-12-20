FROM oven/bun:1 AS ui
WORKDIR /ui
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/ ./
RUN bun run build

FROM python:3.13-slim
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends 7zip fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=ui /ui/dist frontend/dist
ENV PYTHONPATH=/app/backend PYTHONUNBUFFERED=1 AUTO_EXTRACT_CLIENTS=1
EXPOSE 8787
CMD ["sh", "-c", "python -m gtdumper serve --host 0.0.0.0 --port ${PORT:-8787}"]
