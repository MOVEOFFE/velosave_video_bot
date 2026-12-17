FROM aiogram/telegram-bot-api:latest

USER root
ENTRYPOINT []

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    DATA_DIR=/app/data \
    PATH="/opt/venv/bin:$PATH"

RUN apk add --no-cache python3 py3-pip ffmpeg ca-certificates \
    && python3 -m venv /opt/venv

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/data /tmp/tg-bot-api && chmod -R 777 /app/data /tmp/tg-bot-api

CMD ["python", "bot.py"]
