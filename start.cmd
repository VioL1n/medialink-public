@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "options=-f docker-compose.yml"
set "check=--stack"
if "%~1"=="--existing" (
    set "options=--env-file .env.existing -f docker-compose.existing.yml"
    set "check="
) else if not "%~1"=="" (
    echo Usage: start.cmd [--existing]
    goto failed
)
docker compose %options% config --quiet || goto failed
docker compose %options% up -d --build --wait --wait-timeout 180 || goto failed
docker compose %options% exec -T medialink python -m medialink.deployment %check% || goto failed
docker compose %options% ps
docker compose %options% exec medialink python -m medialink.cli init-password --if-unset || goto failed
echo See docs/DOCKER.md for 115, OpenList and Emby setup.
popd
pause
exit /b 0

:failed
echo Check Docker, Compose, ports and docs/DOCKER.md, then run this script again.
popd
pause
exit /b 1
