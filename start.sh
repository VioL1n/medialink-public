#!/bin/sh
# Docker entry point. Keep scripts/start.sh for the native macOS installation.
set -eu
CDPATH='' cd -P "$(dirname "$0")"

case "$#" in
    0) mode=stack ;;
    1) [ "$1" = "--existing" ] && mode=existing || mode=invalid ;;
    *) mode=invalid ;;
esac
case "$mode" in
    stack) options="-f docker-compose.yml" ;;
    existing)
        options="--env-file .env.existing -f docker-compose.existing.yml"
        if [ ! -f .env.existing ]; then
            echo '请先复制 .env.existing.example 为 .env.existing，填写两个服务地址和两个本机目录。' >&2
            exit 1
        fi ;;
    *) echo '用法：sh start.sh [--existing]' >&2; exit 2 ;;
esac

# Only fixed flags are expanded here. Compose reads the configuration itself.
compose() {
    docker compose $options "$@"
}

if ! docker compose version >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo '请安装并启动 Docker，检查 docker info 和 docker compose version 能否运行。' >&2
    exit 1
fi
compose config --quiet
if ! compose up --help | grep -q -- '--wait-timeout'; then
    echo '请更新 Docker Compose，或按 docs/DOCKER.md 手动启动。' >&2
    exit 1
fi

echo '正在构建并启动，首次使用需要联网下载镜像和依赖。'
if ! compose up -d --build --wait --wait-timeout 180; then
    echo "启动未完成。请检查上方错误、端口占用和 docker compose $options ps -a，修复后可重新运行。" >&2
    exit 1
fi

show_address() {
    address=$(compose port "$1" "$2")
    printf '%s  http://%s\n' "$3" "$address"
}

if [ "$mode" = stack ]; then
    compose exec -T medialink python -m medialink.deployment --stack
    show_address openlist 5244 OpenList
    show_address emby 8096 Emby
else
    compose exec -T medialink python -m medialink.deployment
fi
show_address medialink 8766 MediaLink

if [ -t 0 ] && [ -t 1 ]; then
    compose exec medialink python -m medialink.cli init-password --if-unset
else
    compose exec -T medialink python -m medialink.cli password-status || {
        result=$?
        [ "$result" -eq 3 ] || exit "$result"
        echo '当前终端无法安全输入密码。请在交互终端中运行以下命令，再登录。'
        echo "docker compose $options exec medialink python -m medialink.cli init-password"
    }
fi
echo '入库前请按 docs/DOCKER.md 核对 115 授权、Strm 签名和 Emby API Key。'
