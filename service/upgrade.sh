#!/bin/sh
set -eu
umask 077
old=$(cd "${1:?请提供原 guanlan-0.2 目录}" && pwd)
cd "$(dirname "$0")"
test -f "$old/.env" && test -f "$old/compose.yaml" || { echo "原安装目录不完整"; exit 1; }
grep -q 'guanlan-local:0.2' "$old/compose.yaml" || exit 1
docker volume inspect guanlan02_store >/dev/null
if docker volume inspect guanlan03_store >/dev/null 2>&1; then echo "已有新版卷，为保护记录已停止"; exit 1; fi
test ! -f .env || cmp -s "$old/.env" .env || exit 1
cp "$old/.env" .env
chmod 600 .env
docker compose config --quiet
oldweb=$(cd "$old" && docker compose ps -q web)
test -n "$oldweb" || { echo "旧版未运行，先核对旧版目录"; exit 1; }
mounted=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$oldweb")
test "$mounted" = guanlan02_store || { echo "旧版卷与预期不符，停止"; exit 1; }
docker compose build web
(cd "$old" && docker compose stop)
echo "旧版已停止，原卷保留。若失败，先在此目录执行 docker compose down 再启动旧版。"
docker run --rm --network none -v guanlan02_store:/old -v guanlan03_store:/data guanlan-local:0.3 python migrate.py
docker compose up -d --no-build --pull never
docker compose ps
echo "请稍后执行 sh smoke.sh，再通过原隧道登录。"
