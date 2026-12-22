FROM node:22-slim AS web-builder
WORKDIR /app/web
COPY web/package.json web/package-lock.json* ./
RUN npm install
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY data/ ./data/
COPY evals/ ./evals/
COPY docs/ ./docs/
COPY --from=web-builder /app/web/dist ./web/dist

EXPOSE 8000
CMD ["sh", "-c", "python backend/scripts/seed.py && uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
