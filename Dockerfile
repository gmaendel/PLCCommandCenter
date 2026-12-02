# PLC Command Center in Docker (Linux, or Windows/macOS via Docker Desktop).
# iMessage is macOS-only and is switched off in the container: alarms go out by Web Push and/or Telegram.
# Use docker-compose.yml (one image, two containers: poller + web, sharing ./data).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLCCC_ENV_FILE=/app/.env
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data/pump_config.example.json ./data/pump_config.example.json
COPY scripts/check_imports.py scripts/docker-entrypoint.sh ./scripts/
RUN chmod +x scripts/docker-entrypoint.sh && mkdir -p /app/logs && DASHBOARD_PASSWORD=x python scripts/check_imports.py
# Runs as root inside the container so the ./data bind mount is writable on any host without chown.
EXPOSE 8085
ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
CMD ["web"]
