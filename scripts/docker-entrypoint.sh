#!/bin/sh
# docker-entrypoint.sh web|poller : first-run defaults, then the service in the foreground.
set -e
cd /app
mkdir -p data logs
[ -f data/pump_config.json ] || cp data/pump_config.example.json data/pump_config.json
case "${1:-web}" in
  web)    python -c 'import sys; sys.path.insert(0, "app"); from plccc import web; web.init_db()'
          exec python -u app/plccc_web.py --host 0.0.0.0 ;;
  poller) exec python -u app/plccc_poller.py ;;
  *)      exec "$@" ;;
esac
