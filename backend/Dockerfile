FROM python:3.12-slim

WORKDIR /app

ARG INSTALL_PG_CLIENT=true
RUN if [ "$INSTALL_PG_CLIENT" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*; \
    fi \
 && groupadd --gid 10001 appuser \
 && useradd --uid 10001 --gid 10001 --create-home --shell /bin/bash appuser

COPY pyproject.toml requirements.lock alembic.ini ./
COPY app ./app

ARG INSTALL_DISTRIBUTED=true
RUN pip install --no-cache-dir -r requirements.lock \
 && if [ "$INSTALL_DISTRIBUTED" = "true" ]; then pip install --no-cache-dir "redis>=5.0.0" "psycopg[binary]>=3.2.0"; fi \
 && mkdir -p /app/data && chmod 700 /app/data && chown -R appuser:appuser /app

USER 10001:10001

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=\"${PSE_FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
