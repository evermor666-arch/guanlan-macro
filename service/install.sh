#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
sh check.sh
docker info >/dev/null
if [ ! -e .env ]; then
  command -v openssl >/dev/null
  if docker volume inspect guanlan03_store >/dev/null 2>&1; then echo "已有数据卷，请检查原安装目录，已停止"; exit 1; fi
  key=$(openssl rand -hex 24)
  printf 'GL_PASSWORD=%s\n' "$key" > .env
fi
docker compose config --quiet
docker compose build web
docker compose up -d --no-build --pull never
docker compose ps
echo '登录凭据仅保存在当前目录 .env，请私下查看。'
