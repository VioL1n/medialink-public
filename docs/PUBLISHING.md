# 发布检查清单

## 代码与隐私

- 确认仓库的许可范围，检查依赖、图片、字体、TMDB 标识和第三方资料的使用条件。
- 核对新提交、历史记录与截图中是否包含账号、提取码、二维码、访问链接、私人路径或真实媒体清单。发现已泄露的凭据时，先撤销或轮换。
- 只提交示例配置 `.env.example` 和 `.env.existing.example`。排除实际环境文件、Cookie、会话、密钥、数据库及其 WAL、SHM、备份、日志、STRM 和本地元数据缓存。
- 检查容器构建上下文。特别注意 `vault/` 下的 `master.key` 和 `credentials.enc`，两者都应保留在受保护的数据卷内。
- Mac 的启动配置由 `scripts/start.sh` 按当前用户生成。请勿提交个人启动配置。

在项目根目录核对本次变更。忽略规则对已跟踪的文件无效。

```sh
git status --short
git diff --cached --stat
git ls-files --others --exclude-standard
git diff --check
git diff --cached --check
```

## 构建与回归

在独立目录构建前端，避免替换运行中的页面。下列命令需要 Python 3.12、uv、Node.js 和 npm。Playwright 属于开发依赖，只有浏览器集成测试需要安装 Chromium。

```sh
uv sync --frozen
.venv/bin/ruff check backend tests
.venv/bin/python -m playwright install chromium
preview="$(mktemp -d)"
(cd frontend && npm ci && npm test && npm run build -- --outDir "$preview")
MEDIALINK_BROWSER_TESTS=1 MEDIALINK_TEST_FRONTEND_DIST="$preview" .venv/bin/python -m pytest -q
docker compose --env-file .env.example config --quiet
docker compose --env-file .env.existing.example -f docker-compose.existing.yml config --quiet
```

## 发布 Docker Hub 镜像

只从干净的公开仓库构建。先核对 `git remote -v`、`git status --short`、当前提交和 `.dockerignore`，再用有推送权限的 Docker Hub 账号登录。请勿把口令或访问令牌写进脚本或仓库。GitHub 推送与镜像发布是两个独立操作。

以下示例要求 Buildx 支持两种架构，且本机镜像存储支持多平台镜像。先确认新标签没有被使用。

```sh
revision="$(git rev-parse HEAD)"
image="viol1n/medialink:sha-$(git rev-parse --short=7 HEAD)"
docker buildx build --platform linux/amd64,linux/arm64 --target medialink \
  --label "org.opencontainers.image.revision=$revision" \
  --label org.opencontainers.image.source=https://github.com/VioL1n/medialink-public \
  --load -t "$image" .
```

分别在两种架构验证启动、登录、搜索来源。使用独立项目名、端口和空卷，用 `MEDIALINK_IMAGE` 指定候选镜像测试三应用版。通过后先推送版本标签，再更新 `latest`。

```sh
docker push "$image"
docker buildx imagetools inspect "$image"
docker tag "$image" viol1n/medialink:latest
docker push viol1n/medialink:latest
docker buildx imagetools inspect viol1n/medialink:latest
```

核对两个标签的多架构摘要和平台列表，并用未登录的 Docker 环境验证单份 Compose 配置可直接拉取和启动。

## 生成可交付的 Compose 压缩包

在 Git 工作区运行 `python3 scripts/package_compose.py`，得到 `dist/MediaLink-Compose.zip` 和 SHA256。打包器使用当前工作区的文件内容，前后端源码按 Git 已跟踪路径和文件类型筛选，部署入口、配置样例与构建清单单独列出。新增模块时先确认它们进入清单。请核对压缩包中包含的源码和自定义地址是否适合交付，并确认分发范围。

在全新目录解压 ZIP，确保不依赖本机的 `.env`、镜像标签或私有仓库。使用独立的 `COMPOSE_PROJECT_NAME` 和端口，测试 `sh start.sh`、重复启动和独立部署入口 `sh start.sh --existing`。验证后仅分发原 ZIP。不要重压缩装有真实参数和备份的安装目录。

## 部署验收

- 按 [Mac 原生部署](DEPLOYMENT.md) 在独立账号下验证首次设置密码、登录、重启和恢复备份。检查 OpenList 数据库位置与 STRM 输出路径。
- 按 [Docker 部署](DOCKER.md) 使用独立项目名和新卷，确认容器内用户权限、终端初始化、网页初始化限制，以及重启后的凭据读取。
- 验证 MediaLink 能只读访问 OpenList 的 SQLite 数据库及 WAL、SHM，能在共享 STRM 目录写入本地资料，Emby 对该目录只有读取权限。
- 确认健康接口返回 200，未登录访问设置接口返回 401。用模拟来源验证搜索、预览和命名，避免向第三方发送私人关键词。
- 实际入库验收需要经授权的测试账号和媒体。检查 115 入库、文件选择与命名、OpenList 生成 STRM、NFO 和图片恢复、Emby 刷新和播放。记录测试平台、版本及尚未覆盖的环节。
