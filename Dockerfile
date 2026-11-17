FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd -m app && mkdir -p /app/var && chown -R app /app/var
USER app

CMD ["sh", "-c", "alembic upgrade head && python -m bot.main"]
