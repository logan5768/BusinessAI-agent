# Telegram-бот с ИИ помощником. Собирается из корня репозитория: docker compose build bot
FROM python:3.11-slim

# Команда установки CLI-агента для AI_ENGINE=subscription (пусто — не ставить). См. .env.example.
ARG AGENT_CLI_INSTALL=""

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app

USER app
WORKDIR /app
ENV PATH="/home/app/.local/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

RUN if [ -n "$AGENT_CLI_INSTALL" ]; then sh -c "$AGENT_CLI_INSTALL"; fi

COPY --chown=app:app requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt

COPY --chown=app:app bot ./bot
COPY --chown=app:app config/company.example.yaml ./config/company.example.yaml

# data/, logs/ и config/company.yaml подключаются томами (см. docker-compose.yml)
CMD ["python", "-m", "bot"]
