# Docker 部署：MediaLink + OpenList + Emby

本方案用仓库根目录的 [docker-compose.yml](../docker-compose.yml) 启动 **三个应用**。OpenList 自带 Strm 驱动，不需要另加 STRM 应用。Compose 默认从 [Docker Hub](https://hub.docker.com/r/viol1n/medialink) 拉取已构建的镜像，管理网络与持久化。115 授权、挂载、媒体库和 API Key 仍需首次手动配置。

## 快速开始

**已有 OpenList 和 Emby 时，直接看[独立部署](#已有-openlist-和-emby)。** 新装三个应用只需一份配置文件。默认项目名为 `medialink`，已有同名安装时会复用原数据卷。初次安装请在未部署过此项目的环境执行。

```sh
mkdir medialink && cd medialink &&
curl -fsSL https://raw.githubusercontent.com/VioL1n/medialink-public/main/docker-compose.yml -o docker-compose.yml &&
docker compose up -d --wait &&
docker compose exec medialink python -m medialink.cli init-password --if-unset
```

按提示输入两次访问密码，打开 <http://127.0.0.1:8766>。需要 NAS 访问时请看[端口转发](#三应用版端口)。登录后可直接从[第 5 节](#5-配置-openlist115-与-strm)配置入库。

### 用 ZIP 里的启动脚本

安装并启动 Docker 后，[下载最新版 ZIP](https://github.com/VioL1n/medialink-public/archive/refs/heads/main.zip) 并完整解压。若已拿到 `MediaLink-Compose.zip`，直接解压即可。进入含有 `docker-compose.yml` 和 `start.sh` 的目录。新装一整套用下列命令。已有 OpenList 和 Emby 请直接看 [独立部署](#已有-openlist-和-emby)。

```sh
sh start.sh
```

Mac 也可双击 `start.command`。Windows 使用 Docker Desktop 的 Linux 容器模式，双击 `start.cmd` 或在 PowerShell 中运行 `.\start.cmd`。

脚本会检查 Compose 配置，拉取镜像并启动容器，等 MediaLink 健康后检查网页、未登录接口保护、OpenList 数据库结构、STRM 目录权限和同组服务的公开接口。随后按提示设置 MediaLink 密码，打开终端列出的地址。已有密码会保留。无交互终端时按[第 4 节](#4-初始化-medialink-密码)另行初始化。配置入库请继续[第 5 节](#5-配置-openlist115-与-strm)。

**已有同名项目时请先确认数据归属。** 默认 Compose 项目名为 `medialink`，即使换目录也会复用同名容器和卷。若要并行安装另一套，先复制 `.env.example` 为 `.env`，设置不同的 `COMPOSE_PROJECT_NAME` 和三个宿主机端口。升级原部署则保留原项目名。脚本不覆盖现有配置文件。

容器和原有 Mac 安装使用不同的数据位置，本方案不会自动读取宿主机钥匙串、OpenList 数据库或个人媒体目录。不要把现有真实数据目录直接覆盖到新卷。

## 1. 安装条件与支持范围

先按 [Docker 官方安装说明](https://docs.docker.com/get-started/get-docker/) 安装并启动 Docker，自行完成安装界面的协议或权限操作。在终端检查：

```sh
docker version
docker compose version
```

需要能运行 Linux 容器的 Docker 引擎和支持 `docker compose up --wait --wait-timeout` 的 Compose。支持 Linux `amd64` 和 `arm64`。拿到 Compose 文件后，默认安装只需要联网拉取 Docker Hub 镜像，无需安装 Python、uv 或 Node.js。

容器版支持影视发现、资源搜索、Telegram 频道、115 入库、命名及 STRM/Emby 流程。镜像无需桌面环境。

默认不映射 GPU、DLNA/Wake-on-LAN 端口，不使用 host 网络、privileged 或 Docker socket。Emby 硬件转码与外部播放器直链需要另外配置，本教程不把它们算作默认可用能力。

## 2. 获取文件并检查配置

已解压 ZIP 的用户可以跳过克隆步骤。也可以在[公开仓库](https://github.com/VioL1n/medialink-public)点击 **Code → Download ZIP**，或用 Git 获取源码。

```sh
git clone https://github.com/VioL1n/medialink-public.git
cd medialink-public
```

默认参数无需创建 `.env`。需要自定义时，可在安装目录新建 `.env`，或复制 [.env.example](../.env.example) 为 `.env` 后编辑。默认镜像为 `viol1n/medialink:latest`。要固定本次版本，可填写 `MEDIALINK_IMAGE=viol1n/medialink:sha-eff60c7`。独立版在 `.env.existing` 中设置同一变量。运行 `docker compose config --quiet` 检查配置。此文件由 Docker Compose 读取，Mac 原生安装不读取它。不要在此文件填写 Cookie、API Key 或密码。

### 已有 OpenList 和 Emby

只启动 [MediaLink 独立版](../docker-compose.existing.yml)，不启动另外两个服务。默认使用单独的项目 `medialink-existing` 和数据卷。若已下载 ZIP，先复制 `.env.existing.example` 为 `.env.existing`，替换全部四个示例值。只想下载配置时，在新目录里分别保存 [docker-compose.existing.yml](https://raw.githubusercontent.com/VioL1n/medialink-public/main/docker-compose.existing.yml) 和 [.env.existing.example](https://raw.githubusercontent.com/VioL1n/medialink-public/main/.env.existing.example)，再按同样方式填写。

| 参数 | 填写说明 |
| --- | --- |
| `OPENLIST_URL`、`EMBY_URL` | 容器能访问的已有服务地址，包含协议和端口。Docker Desktop 可按实际网络使用 `host.docker.internal`，Linux 可使用宿主机的可信局域网地址。容器内的 `127.0.0.1` 指向自身 |
| `OPENLIST_DATA_DIR` | Docker 宿主机上含有 `data.db` 的现有目录绝对路径，整目录只读挂到 `/openlist-data`，包含运行中的 WAL/SHM |
| `STRM_DIR` | OpenList 本地 STRM 输出根目录的宿主机绝对路径，读写挂到 `/strm`。默认布局为该目录下有 `infuse` 文件夹 |

要求同机 SQLite，只有远程 Token 或使用 MySQL 的 OpenList 无法使用这套整合。确认容器用户 `1001:1001` 对上述目录分别有读取和读写权限。两个挂载源必须已存在，模板禁止自动创建。若你的服务使用 Docker 命名卷，需调整为实际的外部卷映射，不能把卷名当成本机路径。

```sh
sh start.sh --existing
```

Windows 运行 `.\start.cmd --existing`。如果只下载了独立版配置文件，请改用以下命令。

```sh
docker compose --env-file .env.existing -f docker-compose.existing.yml up -d --wait
docker compose --env-file .env.existing -f docker-compose.existing.yml exec medialink python -m medialink.cli init-password --if-unset
```

独立版脚本检查挂载及本机 MediaLink，外部服务连接需在网页中另行检查。若已有 8766 服务，请先修改 `.env.existing` 的 `MEDIALINK_PORT`。首次登录后对照第 5、6 节核对挂载、配置 Emby API Key，保留自己已有的服务地址及路径。

独立版的所有管理命令都要指定同一份配置。例如下列命令只查看独立版的状态。

```sh
docker compose --env-file .env.existing -f docker-compose.existing.yml ps
```

若使用手动启动和密码初始化，将下面三应用版命令里的 `docker compose` 换成上方带两个参数的前缀。第 8 节四卷备份仅供三应用版使用。

### 三应用版端口

默认仅绑定本机 `127.0.0.1`：

| 应用 | 宿主机浏览器地址 | 容器间地址 |
| --- | --- | --- |
| MediaLink | `http://127.0.0.1:8766` | 其他应用无需回调；自身健康检查使用 `127.0.0.1:8766` |
| OpenList | `http://127.0.0.1:5244` | `http://openlist:5244` |
| Emby | `http://127.0.0.1:8096` | `http://emby:8096` |

如果原生服务已占用端口，先在 `.env` 修改对应宿主机端口，例如把 `MEDIALINK_PORT` 改成 `18766`。容器间地址保持不变。**浏览器不能使用 `openlist`、`emby` 这类 Compose 服务名；容器中的 `127.0.0.1` 也不代表另一个容器。**

在 NAS 上部署时，可以在自己的电脑用 SSH 转发端口，保留默认回环绑定。把 `user@nas` 替换为已有的 SSH 登录目标，保持终端打开，然后在电脑上访问表中地址。若已改端口，请同步调整。

```sh
ssh -N -L 8766:127.0.0.1:8766 -L 5244:127.0.0.1:5244 -L 8096:127.0.0.1:8096 user@nas
```

## 3. 拉取并启动三个应用

已完成快速开始的用户可以跳过第 3、4 节。已有配置文件时，在文件所在目录运行以下命令。

```sh
docker compose up -d --wait
docker compose ps -a
docker compose exec -T medialink python -m medialink.deployment --stack
```

默认使用官方 `openlistteam/openlist:v4.2.6` 的多架构镜像摘要。`openlist-init` 使用同一镜像，初始化空卷后显示 `Exited (0)` 属于正常情况。Emby 固定为官方 4.10.3.0 的多架构镜像摘要。容器自带的 s6 需要运行在 PID 1，保留 `init: false`。已有 `.env` 的 `EMBY_IMAGE` 会覆盖默认值，升级时请核对。

`ps` 应显示三个服务运行，MediaLink 稍后进入 `healthy`。`depends_on` 只保证启动顺序，不代表另两个应用已经配置完成。

健康检查：

```sh
curl --fail --silent --show-error http://127.0.0.1:8766/api/v1/health
```

如果改过端口，这里也改成相同宿主机端口。预期包含 `"status":"ok"`。仅这一项通过，还不能证明 115 入库或 Emby 播放可用。

### 可选的本地构建

需要测试源码改动时，使用包含 Dockerfile 的完整项目，加上 [docker-compose.build.yml](../docker-compose.build.yml)。本地构建需要 BuildKit，并能访问 Docker Hub、GHCR、Debian 软件源、PyPI 和 npm。OpenList 和 Emby 仍由 Docker Hub 提供。三应用版执行以下命令。

```sh
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build --wait
```

独立版使用 `docker compose --env-file .env.existing -f docker-compose.existing.yml -f docker-compose.build.yml up -d --build --wait`。后续重新创建服务时也要保留这组参数。双击启动脚本会使用默认的远程镜像配置。

## 4. 初始化 MediaLink 密码

在项目根目录执行交互命令：

```sh
docker compose exec medialink python -m medialink.cli init-password
```

按提示输入两次 **8–200 字符**的个人密码，输入不会显示出来。成功后打开 MediaLink 网页并登录。若网页提前打开，命令成功后刷新页面即可。

该命令不启动入库工作线程、不请求外部服务，并拒绝覆盖已经设置的密码。网页初始化入口在此部署中关闭，避免把 Docker 网桥来源当成本机放宽认证；后续修改密码使用登录后的“安全与访问”页面。没有默认密码，也不要求把密码放进环境变量、Compose 或 shell 参数。

## 5. 配置 OpenList、115 与 Strm

1. 打开宿主机的 OpenList 页面。保留默认 SQLite 数据库与 `x_` 表前缀；此共享读取方案不支持改成 MySQL/PostgreSQL。首次管理员密码按 [OpenList 官方 Docker 文档](https://doc.oplist.org/guide/installation/docker#first-run) 从本机启动日志取得，登录后修改；不要把启动日志原样贴到公开 Issue。本方案不内置管理员弱密码。
2. 按 [115 Open 驱动说明](https://doc.oplist.org/guide/drivers/115_open) 用你自己的账号完成授权。存储挂载为 `/115`，根文件夹 ID 使用网盘根目录 `0`。不要只挂载网盘某个子目录。
3. 在自己的网盘根目录创建 `infuse` 和 `MediaLinkStaging`，对应 OpenList 的 `/115/infuse` 与 `/115/MediaLinkStaging`。
4. 在 OpenList 添加 **Strm** 驱动，挂载点示例 `/115Strm`，来源路径 `/115/infuse`。开启本地保存，**三应用版在 OpenList 里填写 `/opt/openlist/strm`**，保留来源目录结构。独立版沿用自己的输出位置。推荐选择「更新」模式 `update`，避免「同步」模式删除只在本地存在的 NFO 和图片。参见 [Strm 官方说明](https://doc.oplist.org/guide/drivers/strm)。
5. 若 STRM 由 Emby 服务器读取并代理播放，Strm 的站点 URL 可先使用 `http://openlist:5244`，它在本 Compose 网络内可达。不要填 `http://127.0.0.1:5244`，因为 Emby 容器中的这个地址指向 Emby 自己。
6. **勾选 Strm 的链接签名（WithSign）**。全新 OpenList 4.2.6 启用全局签名时，无签名的链接可能返回 401。若修改已有配置，选择更新模式并重新扫描。签名地址应妥善保管，有有效期的签名需在过期前重新生成。
7. **在原有过滤文件类型列表末尾追加 `,mov,m2ts,mpg,m4v`**。这四种格式在 [4.2.6 默认列表](https://github.com/OpenListTeam/OpenList/blob/v4.2.6/drivers/strm/meta.go#L18) 中缺失。核对最小文件大小过滤，避免部分视频始终无法生成 STRM。

只有播放器能实际访问 STRM 内的 URL 才能播放。如果你的播放方式让电视/手机直接打开该 URL，它无法解析 `openlist` 服务名；需自行配置受保护的局域网/反向代理入口、更新 OpenList 站点 URL 并重新生成 STRM。默认只绑定宿主机回环地址，不能把此模式误认为已支持局域网直链播放。

## 6. 配置 Emby 与 MediaLink

### 6.1 Emby

打开宿主机的 Emby 页面，按照 [Emby 初始化说明](https://emby.media/support/articles/Installation.html) 完成你自己的设置与协议操作。添加媒体库时选择 **Emby 容器里的 `/mnt/strm/infuse`**，可在其下按电影、剧集划分。刚安装且没有资源时，该子目录可能要等 OpenList 首次生成 STRM 才出现。

MediaLink 需要在 STRM 卷中写入 NFO 和图片，旧容器升级时需更新 Compose 并重建 MediaLink 容器。Emby 对 STRM 卷是只读的，元数据与缓存保存在 `/config`；不要要求它把 NFO、下载字幕等写入这个只读媒体目录。创建供 MediaLink 使用的独立 Emby API Key。

### 6.2 MediaLink

登录 MediaLink，“服务连接 → OpenList 与 Emby”中确认：

| 字段 | Compose 配置值 |
| --- | --- |
| OpenList 地址 | `http://openlist:5244` |
| OpenList 配置数据库 | `/openlist-data/data.db` |
| OpenList Token | 可填写自己的 Token；否则尝试只读获取共享数据库中的令牌 |
| Emby 地址 | `http://emby:8096` |
| Emby API Key | 你刚创建的密钥，没有自动复用宿主机钥匙串 |

“目录与网络”中确认：

| 字段 | Compose 配置值 |
| --- | --- |
| 媒体根目录 | `/115/infuse` |
| STRM 挂载目录 | `/115Strm/infuse` |
| 任务暂存目录 | `/115/MediaLinkStaging` |
| **本地 STRM 输出目录** | **`/strm`**，不是 OpenList 容器里的路径 |

分别保存各组设置后再检测连接。环境变量仅提供未保存字段的默认值，不会覆盖已有数据库设置；修改 `.env` 或 Compose 后，已经在页面保存的设置仍以数据库为准。

115 磁力下载使用 OpenList 已有授权，115 分享转存仍需在 MediaLink 的 115 区域由你扫码登录同一个账号。TMDB、Telegram、大模型按需在设置中配置。未配置 TMDB 时，手工入库请取消「自动规范命名」。代理应填写容器能访问的地址，`127.0.0.1` 指向容器自己。

首次用一份自己有权使用的小媒体完成验证：任务状态、115 中的目标文件、实际 `.strm` 文件、Emby 刷新、最终播放分别核对。Emby 服务信息检测通过不代表 API Key 有效；“已通知 Emby”也不代表已经刮削或播放成功。

## 7. 数据共享、权限与凭据

Compose 使用命名卷，默认卷名以项目名 `medialink_` 开头，位于 Docker 的 Linux 文件系统中：

| 命名卷 | MediaLink | OpenList | Emby |
| --- | --- | --- | --- |
| `medialink-data` | `/data`，读写 | 无 | 无 |
| `openlist-data` | `/openlist-data`，**只读** | `/opt/openlist/data`，读写 | 无 |
| `strm-data` | `/strm`，读写本地元数据 | `/opt/openlist/strm`，生成文件 | `/mnt/strm`，**只读** |
| `emby-data` | 无 | 无 | `/config`，读写 |

MediaLink 和 OpenList 使用 UID/GID `1001:1001`，Emby 按官方镜像的 `UID/GID/GIDLIST` 参数以相同业务身份运行。OpenList 的新版镜像使用 Compose `user`，不是已经弃用的 `PUID/PGID`；见 [官方权限说明](https://doc.oplist.org/guide/installation/docker)。本项目的 OpenList 构建阶段只修正镜像内空目录，使新卷拥有正确权限，不会递归修改已有数据。

共享的是 **整个 OpenList 数据目录**，不是单独 `data.db`。SQLite 的 `data.db-wal`、`data.db-shm` 必须随同可见且可读，所有进程处在同一 Docker 引擎的本地文件系统。MediaLink 以 `mode=ro` 打开，不写库，也不使用会忽略实时 WAL 的 `immutable=1`。不要把活跃 SQLite 放在 NFS/SMB 上，也不要只复制一个正在写入的 `.db` 来代替实时共享；参照 [SQLite WAL 说明](https://sqlite.org/wal.html#read_only_databases)。

容器凭据不是 macOS 钥匙串：

- 使用 `/data/vault/credentials.enc` 保存 Fernet 加密的凭据，主密钥是 `/data/vault/master.key`。目录权限 `0700`，文件和锁 `0600`；写入经过文件锁、临时文件和原子替换。
- **主密钥与密文在同一个持久化卷中**。这不能保护已经获得整个卷、备份或 Docker 管理权限的人；仍依赖宿主机与卷访问控制，不能称作硬件密钥保护。
- 仅剩密文而主密钥丢失、仅剩主密钥而密文丢失，或文件损坏时安全停止读取，不静默创建一套新凭据覆盖；恢复时必须一起保留数据库、密文和主密钥。
- 不自动迁移真实钥匙串，不内置 115、TMDB、Telegram 或 Emby 凭据。Mac 原生默认继续使用钥匙串。

## 8. 停止、更新和备份

按需单独运行：

| 命令 | 作用 |
| --- | --- |
| `docker compose stop` | 停止三个应用，保留容器和卷 |
| `docker compose start` | 启动已创建的容器 |
| `docker compose restart medialink` | 重启 MediaLink，可能恢复未完成任务 |
| `docker compose down` | 移除本项目容器和网络，保留命名卷 |
| `docker compose logs --tail=80 medialink` | 只在本机查看必要日志，分享前脱敏 |

**不要在有数据的安装上使用 `down -v`、`volume prune` 或删除持久化卷。** 容器部署不会自动运行 Mac 的 `scripts/backup.sh`，需要另行备份。

三应用版冷备份前先停止新增任务，等待当前写入完成。在安装目录执行 `docker compose volumes -q` 并核对卷名。以下示例仅适用于默认项目名 `medialink`。若使用自定义项目名，请先替换四个卷名的 `medialink_` 前缀，避免备份到错误的卷。

```sh
mkdir -p backups
backup_image="$(docker compose images -q medialink)"
docker compose stop
docker run --rm --network none --user 0:0 \
  -v medialink_medialink-data:/snapshot/medialink:ro \
  -v medialink_openlist-data:/snapshot/openlist:ro \
  -v medialink_strm-data:/snapshot/strm:ro \
  -v medialink_emby-data:/snapshot/emby:ro \
  -v "$PWD/backups:/backup" \
  "$backup_image" sh -c 'umask 077; tar -czf /backup/medialink-stack-$(date +%Y%m%d-%H%M%S).tar.gz -C /snapshot .'
docker compose start
```

这会产生含账号与主密钥的私人备份，保存在本机 `backups/`，不要上传 GitHub。请检查归档是否完整，另行保留部署参数文件。云盘中的媒体不在此备份内。

恢复时先保留现有卷，优先恢复到另一组空卷，再核对目录拥有者为 `1001:1001`、凭据目录/文件权限及应用状态。不要把归档直接覆盖到运行中的数据库；恢复数据库不会回滚云盘的移动或下载操作。

**仅更新 MediaLink 镜像**时，在安装目录执行以下命令。若旧配置仍包含 `build:` 或 `pull_policy: build`，先保存旧文件并换成新版本的 Compose 配置。保持项目名和数据卷名一致。如果固定了版本，先按需修改 `MEDIALINK_IMAGE`。独立版每条命令都要加上第 2 节的参数。

```sh
docker compose pull medialink
docker compose up -d --wait
docker compose ps
```

**ZIP 更新**先备份，在新目录解压新版，把原有 `.env` 或 `.env.existing` 复制到新目录，确认项目名、端口和外部路径一致，用原来的启动方式运行新版。不要覆盖安装目录中的私人备份。保留旧包和备份，确认可登录且任务、目录正常后再处理旧目录。

**Git 三应用版更新**前完成备份并检查 `git status --short`，保留本地修改。状态干净后逐条执行，任一步失败先停下来处理。

```sh
git pull --ff-only
docker compose pull
docker compose up -d --wait
docker compose ps
```

随后重新检查健康、登录和相关任务。更新 OpenList 版本应先更改 `.env` 的明确标签并核对兼容性，尤其是数据库和 Strm 布局；避免让不受控的上游变更直接进入生产数据卷。

## 9. 常见问题

| 现象 | 处理 |
| --- | --- |
| Docker API permission denied / cannot connect | 先确认引擎运行及当前用户有访问权限，按 Docker 官方安装方式处理；不要挂载 socket 到应用中 |
| 下载镜像或安装依赖失败 | 查看报错中下载失败的站点，按[安装条件](#1-安装条件与支持范围)检查 Docker 的网络连接和代理。恢复连接后在原目录重新运行启动脚本，无需删除数据卷 |
| 宿主机端口占用 | 在 `.env` 改宿主机端口，重建容器；容器间地址仍用服务名和内部端口 |
| 网页提示先初始化密码 | 执行第 4 节交互命令后刷新，不开放远程 `/auth/setup` |
| OpenList 数据库不可读 | 检查服务已初始化、整个卷共享、UID/GID、实际文件名与 sidecar 权限；不要改成 `immutable=1` 规避问题 |
| 容器互联失败 | MediaLink 里使用 `http://openlist:5244` / `http://emby:8096`，不是宿主机回环地址 |
| 等待 STRM 不结束 | 检查 Strm 过滤列表、最小文件大小、本地保存及路径。对应文件应位于 `/strm/infuse/.../*.strm` |
| Emby 看到影片但播放失败 | 检查 STRM URL 是否能从实际播放器访问。401 时检查签名及有效期，更新并重新扫描。不要公开带签名的地址 |
| 切换凭据存储后旧任务无法解密 | 容器不自动读取 Mac 钥匙串；保留原安装，不把旧数据库孤立复制过去，使用完整迁移方案 |

局域网访问是可选后续步骤：只把需要的 `*_BIND_IP` 改为宿主机可信局域网 IP，重建对应容器，再确认访问控制；不要把默认值直接改成公网监听。本教程未包含公网/HTTPS、硬件转码或电视直链的完整部署验收。

## 10. 验证范围

在 Linux ARM64 引擎中使用单份 Compose 文件和 Docker Hub 镜像启动三应用版，验证了 OpenList 与 Emby 公开接口、未登录设置接口返回 401、交互初始化、登录及重建容器后保留密码。独立版通过临时 SQLite 与 STRM 目录验证，未连接个人媒体库。

实际部署还需用自己的测试媒体确认 115 授权和入库、Strm 文件生成、Emby 刷新和播放。AMD64 镜像通过了模拟环境中的启动、登录和来源检查。AMD64 实机、Windows 双击入口、硬件转码和公网入口尚未在这次测试中验证。
