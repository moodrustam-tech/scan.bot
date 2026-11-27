FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd -m app && mkdir -p /app/var && chown -R app /app/var
USER app

# Render passes PORT (10000 by default); exec lets the bot receive the stop signal and shut down cleanly.
CMD ["sh", "-c", "alembic upgrade head && exec python -m bot.main"]
