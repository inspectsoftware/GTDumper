FROM oven/bun:1 AS ui
WORKDIR /ui
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/ ./
RUN bun run build

FROM python:3.13-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=ui /ui/dist frontend/dist
ENV PYTHONPATH=/app/backend PYTHONUNBUFFERED=1
VOLUME /app/data
EXPOSE 8787
CMD ["python", "-m", "gtdumper", "serve", "--host", "0.0.0.0", "--port", "8787"]
