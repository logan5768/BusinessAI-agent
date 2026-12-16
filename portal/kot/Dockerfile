# ИИ помощник портала. Один образ — два контейнера (уровень 1 и уровень 2), у каждого свой домик /house.
FROM python:3.11-slim

# Команда установки CLI-агента для AI_ENGINE=subscription (пусто — не ставить).
ARG AGENT_CLI_INSTALL=""

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git tzdata fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 kot \
 && mkdir -p /house && chown kot:kot /house
USER kot
WORKDIR /app
ENV PATH="/home/kot/.local/bin:${PATH}" PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 HOUSE_DIR=/house
RUN if [ -n "$AGENT_CLI_INSTALL" ]; then sh -c "$AGENT_CLI_INSTALL"; fi
COPY --chown=kot:kot requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt
COPY --chown=kot:kot kot ./kot
CMD ["python", "-m", "kot"]
