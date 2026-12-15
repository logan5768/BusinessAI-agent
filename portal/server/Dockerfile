# Сервер портала вместе с собранным веб-интерфейсом. Собирается из папки portal/:
#   docker compose -f deploy/docker-compose.yml build server
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.11-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app \
 && mkdir -p /data/files/level1 /data/files/level2 /config && chown -R app:app /data
WORKDIR /app
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server/app ./app
COPY config/company.example.yaml /config/company.example.yaml
COPY --from=web /web/dist ./web
USER app
ENV PORTAL_DATA_DIR=/data \
    PORTAL_WEB_DIR=/app/web \
    COMPANY_CONFIG=/config/company.yaml \
    PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
