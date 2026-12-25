FROM python:3.12-slim

WORKDIR /app

RUN useradd --create-home --shell /bin/bash appuser
COPY pyproject.toml requirements.lock alembic.ini ./
COPY app ./app

RUN pip install --no-cache-dir -r requirements.lock && mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=\"${PSE_FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
