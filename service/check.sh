#!/bin/sh
set -eu
cd "$(dirname "$0")"
uname -srm
[ "$(uname -m)" = x86_64 ] || { echo "仅面向 Linux x64"; exit 1; }
if [ -e /etc/centos-release ]; then cat /etc/centos-release; echo "CentOS 7 已停止维护。仅限隔离测试，长期建议换受支持系统。"; fi
df -h .
awk '/MemAvailable/{print "可用内存 MB",int($2/1024)}' /proc/meminfo
for p in openssl docker; do command -v "$p" >/dev/null || { echo "缺少 $p，先按安装说明处理，未修改系统"; exit 1; }; done
docker info >/dev/null || { echo "Docker 未启动或当前用户无权访问"; exit 1; }
docker version --format 'Docker {{.Server.Version}}'
docker compose version || { echo "需要 Docker Compose v2 插件"; exit 1; }
GL_PASSWORD=check_environment_only docker compose config --quiet
if command -v ss >/dev/null && ss -lnt | grep -q ':18761 '; then echo "18761 端口已占用，检查是否已安装"; exit 1; fi
echo "基本条件已检查。请核实 Docker 所在分区空间、流量额度和旧内核兼容性。"
