# MediaLink 一键部署

先[安装并启动 Docker](https://docs.docker.com/get-started/get-docker/)，再完整解压此 ZIP，打开同时含有 `start.sh` 和 `docker-compose.yml` 的文件夹。Windows 请选择 Linux 容器。首次启动会从 [Docker Hub](https://hub.docker.com/r/viol1n/medialink) 拉取镜像，无需编译，无需另装 Python、Node.js 或 Git。也可查看[新手教程与常见问题](https://github.com/VioL1n/medialink-public#readme)或[下载最新版](https://github.com/VioL1n/medialink-public/archive/refs/heads/main.zip)。

已有 OpenList 和 Emby 时，请先看[单独安装 MediaLink](#已有-openlist-和-emby)，跳过双击启动步骤。

## 新装 MediaLink、OpenList 和 Emby

- macOS 可双击 `start.command`，Windows 可双击 `start.cmd`。若系统不允许直接打开，请用下方终端命令。
- macOS、Linux 或 NAS 的 SSH 终端进入解压目录，运行 `sh start.sh`。Windows PowerShell 中运行 `.\start.cmd`。
- 看到“基础部署自检通过”后，在启动窗口输入两次自己设置的 MediaLink 密码（8–200 个字符）。输入时不会显示字符。重复运行会保留已设置的密码。请保留这份安装目录，日常启停用 `docker compose stop` 和 `docker compose start`。

| 服务 | 默认在部署机器上打开 | 首次操作 |
| --- | --- | --- |
| [MediaLink](http://127.0.0.1:8766) | 8766 | 用刚设置的密码登录 |
| [OpenList](http://127.0.0.1:5244) | 5244 | 在本机用 `docker compose logs openlist` 查初始管理员密码，登录后改密。不要转发日志 |
| [Emby](http://127.0.0.1:8096) | 8096 | 完成初始化并创建 API Key |

默认只允许本机访问。`openlist-init` 初始化空卷后正常退出。NAS 远程访问、端口冲突、自定义项目名和无交互终端初始化见 [部署说明](../docs/DOCKER.md)。默认项目名为 `medialink`，同名部署共用已有卷，换文件夹也一样。另装一套前请修改项目名和端口。

## 已有 OpenList 和 Emby

只需部署 MediaLink 时，复制 `.env.existing.example` 为 `.env.existing`，修改两个服务地址和两个本机目录，运行 `sh start.sh --existing` 或 `.\start.cmd --existing`。要求能只读挂载同机 OpenList 的整个 SQLite 目录，并能读写本地 STRM 输出目录。使用独立的 `medialink-existing` 项目。

## 入库准备

登录后可以先浏览和搜索。TorBT 可能公开最近搜索的关键词，包括打开详情页时自动查询的片名。介意的话，先在“设置 → 搜索偏好”取消勾选 TorBT 并保存。完整入库还需自己授权 115、配置 Strm 的签名和格式、添加 Emby 媒体库并填写 API Key。请按 [部署说明第 5、6 节](../docs/DOCKER.md#5-配置-openlist115-与-strm) 操作。请只处理有权使用的内容。

请只转发原始 ZIP。自己的配置、签名播放地址、日志和数据卷应妥善保管。
