FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Пользователь без прав root

RUN useradd --create-home --uid 1000 bot

WORKDIR /app

# Сначала зависимости: слой кэшируется, пока requirements.txt не менялся
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lib/lists/*
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Папка для БД и бэкапов. Владелец задан заранее,
# поэтому новый volume унаследует права бота
RUN mkdir -p /data/backups && chown -R bot:bot /data /app

USER bot

CMD ["python", "main.py"]