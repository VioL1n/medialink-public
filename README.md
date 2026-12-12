# MediaLink

在一个网页里浏览豆瓣榜单、搜索影视资源，把选中的影片整理到自己的 115 网盘，再用 Emby 播放。支持磁力链接、115 分享和本地种子文件，也可以按字幕组追番。

**[下载最新版 ZIP](https://github.com/VioL1n/medialink-public/archive/refs/heads/main.zip)** · [Docker Hub](https://hub.docker.com/r/viol1n/medialink) · [已有 OpenList 和 Emby](docs/DOCKER.md#已有-openlist-和-emby) · [Mac 原生安装](docs/DEPLOYMENT.md) · [使用手册](docs/USAGE.md)

## 第一次安装

默认从 Docker Hub 拉取 `viol1n/medialink:latest`、OpenList 和 Emby，支持 Linux AMD64 和 ARM64。**熟悉终端可以直接复制下方命令，也可以下载 ZIP 双击启动。** 两种方式都无需编译。等你想把影片存进媒体库，再连接自己的 115 账号。搜索无需开通 AI 服务。

> 已经在用 OpenList 和 Emby？请先看[只安装 MediaLink](docs/DOCKER.md#已有-openlist-和-emby)，跳过下面的三应用安装步骤。已有 MediaLink 的用户请先看[更新与备份](docs/DOCKER.md#8-停止更新和备份)。

### 只下载一份 Compose 文件

已安装 Docker 和 Compose 的用户可以在 Mac、Linux 或 NAS 终端执行以下命令。它会新建安装目录，下载[三应用配置](https://raw.githubusercontent.com/VioL1n/medialink-public/main/docker-compose.yml)，启动服务并提示设置密码。已在使用同名项目时请先看[更新与备份](docs/DOCKER.md#8-停止更新和备份)。

```sh
mkdir medialink && cd medialink &&
curl -fsSL https://raw.githubusercontent.com/VioL1n/medialink-public/main/docker-compose.yml -o docker-compose.yml &&
docker compose up -d --wait &&
docker compose exec medialink python -m medialink.cli init-password --if-unset
```

输入两次 8–200 个字符的密码，输入时不显示字符。完成后打开 **[MediaLink](http://127.0.0.1:8766)**。默认仅限部署电脑访问，NAS 用户请看[端口转发](docs/DOCKER.md#三应用版端口)。成功后跳到下方的“第三步”，无需再下载 ZIP。

### 第一步　安装 Docker，解压项目

1. Windows 和 Mac 用户先[安装 Docker Desktop](https://docs.docker.com/get-started/get-docker/)，打开应用，等它启动完成。Windows 请选择 Linux 容器。Linux 或 NAS 需要装好 Docker 和 Docker Compose。
2. [点击下载 ZIP](https://github.com/VioL1n/medialink-public/archive/refs/heads/main.zip)，也可以在本页上方点绿色的 **Code → Download ZIP**。
3. **完整解压**，打开能同时看到 `docker-compose.yml` 和 `start.sh` 的文件夹。请保留整个文件夹，方便以后双击脚本和管理服务。默认配置无须修改。

### 第二步　启动并设置密码

按自己的系统选一行操作。第一次运行会从 Docker Hub 下载镜像，请保持窗口打开。

| 系统 | 怎么启动 |
| --- | --- |
| Windows | 双击 `start.cmd`。也可以在该文件夹打开 PowerShell，输入 `.\start.cmd` |
| Mac | 双击 `start.command`。如果打不开，在终端输入 `cd `，保留末尾空格，把解压后的文件夹拖进终端并按回车，再运行 `sh start.sh` |
| Linux / NAS | 在终端或 SSH 里进入解压目录，运行 `sh start.sh`。NAS 用户还需按[远程访问说明](docs/DOCKER.md#三应用版端口)连接网页 |

看到 **“基础部署自检通过”** 后，在启动窗口输入两次自己设定的 MediaLink 密码，每次输入后按回车。密码为 8–200 个字符，**输入时屏幕不显示字符或星号**。没有默认密码。再次运行脚本会保留已有密码。

### 第三步　登录并试一次搜索

在安装 Docker 的电脑上打开 **[MediaLink](http://127.0.0.1:8766)**，用刚才设置的密码登录。

1. 先到 **设置 → 搜索偏好** 选择来源并保存。默认启用 TorBT、Knaben、LimeTorrents、Nyaa 和 Telegram 频道。**TorBT 可能公开最近搜索的关键词**，包括打开详情页时自动查询的片名。介意的话，先取消勾选 TorBT。
2. 打开 **资源搜索**，输入片名和年份，点击 **搜索资源**。也可以在 **发现** 里浏览豆瓣榜单和最近更新。
3. 只想体验搜索，到这里就可以了。要用自己的链接，可在 **资源搜索** 点 **粘贴链接**。第一次入库前，请先完成下方配置。

## 想把影片放进 Emby 播放

三个应用各有自己的登录方式。在部署电脑上打开下表中的地址，按顺序设置。**如果只想浏览和搜索，可以跳过这一节。**

| 应用 | 第一次需要做什么 |
| --- | --- |
| [OpenList](http://127.0.0.1:5244) | 在安装目录运行 `docker compose logs openlist` 查看初始管理员密码，登录后改密。连接自己的 115，设置 Strm 本地保存和链接签名。[逐项填写教程](docs/DOCKER.md#5-配置-openlist115-与-strm) |
| [Emby](http://127.0.0.1:8096) | 在网页完成初始化，创建 API Key。添加媒体库时选 `/mnt/strm/infuse`。这个目录可能要等 OpenList 生成第一个播放文件后才出现。[配置教程](docs/DOCKER.md#61-emby) |
| [MediaLink](http://127.0.0.1:8766) | 打开 **设置 → 服务连接 → OpenList 与 Emby**，填入 Emby API Key，保存并检测。再核对 **目录与网络**。[查看默认值](docs/DOCKER.md#62-medialink) |

OpenList 生成的 `.strm` 是指向网盘视频的播放文件。三个应用看到的文件夹路径各不相同。**请保留 MediaLink 设置里的 `http://openlist:5244` 和 `http://emby:8096`**，上表的 `127.0.0.1` 地址只供这台电脑的浏览器使用。

第一次请用一份有权使用的小视频测试。使用 115 分享转存时，还需在 MediaLink 中扫码登录同一账号。没配置 TMDB 时，手动入库可取消“自动规范命名”。确认文件和目标目录后再提交，最后到 Emby 实际播放一次。

## 常见问题

<details>
<summary><strong>网页让我回到终端设置密码，怎么办？</strong></summary>

先检查启动窗口是否正在等你输入。若窗口已经关闭，在安装目录打开终端，运行下面的命令，输入两次密码后刷新网页。此命令仅用于三应用版首次设置，不能重置已有密码。

```sh
docker compose exec medialink python -m medialink.cli init-password
```

</details>

<details>
<summary><strong>启动失败或网页打不开，先查哪里？</strong></summary>

确认 Docker 已启动，在安装目录运行 `docker compose ps -a`。正常时三个应用都在运行，MediaLink 显示 `healthy`。`openlist-init` 完成后显示 `Exited (0)` 属于正常情况。仅下载了单个配置文件时，可以自行新建 `.env`。使用 ZIP 时，可复制 `.env.example` 为 `.env`。端口被占用时，把被占用的端口改成空闲端口，重新运行启动脚本。例如将 `MEDIALINK_PORT` 改为 `18766` 后，打开 <http://127.0.0.1:18766>。

下载失败、权限不足或其他错误见[排查表](docs/DOCKER.md#9-常见问题)。需要反馈时请遮挡密码、Cookie、API Key 和带签名的链接，尤其不要公开 OpenList 的完整启动日志。

</details>

<details>
<summary><strong>电脑能打开，手机或另一台电脑打不开？</strong></summary>

默认只允许安装 Docker 的电脑访问。`127.0.0.1` 在手机上指手机自己。NAS 用户可用 [SSH 端口转发](docs/DOCKER.md#三应用版端口)。手机访问请参考[可信局域网设置](docs/DOCKER.md#9-常见问题)，只开放需要的服务，避免直接暴露到公网。

</details>

<details>
<summary><strong>关闭窗口后怎么停用、重启或更新？</strong></summary>

启动完成后可以关闭终端。Docker 保持运行时，应用会在后台继续工作。三应用版可在安装目录运行以下命令。

| 操作 | 命令 |
| --- | --- |
| 暂停全部服务 | `docker compose stop` |
| 恢复已停止的服务 | `docker compose start` |
| 查看运行状态 | `docker compose ps` |

更新前请先[备份数据卷](docs/DOCKER.md#8-停止更新和备份)。仅更新镜像时，在安装目录运行 `docker compose pull medialink && docker compose up -d --wait`。如果使用了旧版源码构建配置，请先换成新版 Compose 文件。ZIP 用户可把新版解压到新文件夹，复制旧目录中自己创建的 `.env`，保持项目名和端口一致，再运行启动脚本。同名项目会复用原数据。**不要执行 `docker compose down -v`，它会删除项目的数据卷。**

</details>

## 更多用法

<details>
<summary><strong>让 AI Agent 帮你部署</strong></summary>

如果你使用能操作本机终端的助手，可以在解压后的项目目录里把下面这段话发给它。安装 MediaLink 本身不需要模型密钥。

```text
请阅读当前目录的 README.md 和 docs/DOCKER.md，按项目自带的脚本帮我安装 MediaLink。
先检查 Docker、Compose、现有服务、项目名、端口和数据卷。发现已有安装时先说明如何保留数据，避免重复安装。
新装时只绑定本机地址。不要覆盖配置、删除数据卷或停止其他服务。已有 OpenList 和 Emby 时，请先核对独立部署条件。
密码、扫码授权和密钥由我在本机完成。不要读取或转发凭据、完整日志，也不要替我提交真实入库任务。
完成后检查服务状态和登录页面，给我实际访问地址、剩余配置步骤和日常启停命令。单独标明尚未验证的入库和播放步骤。
```

</details>

- [首页入库助手](docs/USAGE.md#首页入库助手)可以按自然语言筛选版本。助手和辅助命名默认关闭，启用后会向所选模型服务发送相关请求或文件名等信息，可能产生费用。
- [追番订阅](docs/USAGE.md#每日番剧与追番订阅)可以按字幕组、清晰度和关键词检查更新。[本地元数据](docs/USAGE.md#本地元数据)可为规范入库的影片补充简介和图片。
- [Docker 部署详解](docs/DOCKER.md) · [Mac 原生安装](docs/DEPLOYMENT.md) · [操作示例与截图](docs/verification.md#早期界面示例) · [开发测试与打包](docs/PUBLISHING.md)

请只处理自己拥有权利或已获授权的内容。入库会在云盘上下载、转存、移动或重命名文件，取消任务不会自动撤销已完成的操作。请保护账号凭据、频道索引和数据卷备份。项目及第三方资料的使用、修改和分发范围以相应许可或授权为准。

热门榜单来自[豆瓣电影](https://movie.douban.com/)，影视资料来自 [TMDB](https://www.themoviedb.org)。This product uses the TMDB API but is not endorsed or certified by TMDB.
