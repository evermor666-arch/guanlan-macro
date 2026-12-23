#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose ps
docker compose exec -T worker python - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(headless=True)
    print("浏览器可启动",b.version)
    b.close()
PY
docker compose exec -T web python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read())"
echo '后台已响应。下一步通过隧道登录并获取首张表。'
