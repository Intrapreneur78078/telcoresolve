#!/bin/sh
# One image, two roles. Render sets PORT; APP_ROLE picks which program to run.
set -e
PORT="${PORT:-8000}"
if [ "$APP_ROLE" = "console" ]; then
  exec streamlit run console/app.py --server.port "$PORT" --server.address 0.0.0.0 \
       --server.headless true --browser.gatherUsageStats false
else
  exec uvicorn app.api.main:app_factory --factory --host 0.0.0.0 --port "$PORT" --proxy-headers
fi
