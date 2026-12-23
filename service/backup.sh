#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
src=$(docker compose exec -T web python archive.py backup)
case "$src" in /data/backup-*.sqlite) ;; *) echo "备份检查失败"; exit 1;; esac
mkdir -p backups
docker compose cp "web:$src" backups/
f=backups/$(basename "$src")
sha256sum "$f" > "$f.sha256"
sha256sum -c "$f.sha256"
docker compose exec -T web python -c 'from pathlib import Path;import sys;Path(sys.argv[1]).unlink()' "$src"
echo "请将备份及摘要加密后转存到独立设备"
