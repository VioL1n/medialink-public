# 功能验证指南

在独立环境中使用测试数据。先按[发布检查清单](PUBLISHING.md#构建与回归)安装开发依赖、运行自动化测试和浏览器回归。记录本次验证的版本、平台及没有覆盖的步骤。不要公开账号、个人路径、资源链接、日志原文或配置数据。

## 安装和登录

- 新装时使用临时目录或全新 Compose 项目。参考 [Mac 原生部署](DEPLOYMENT.md) 和 [Docker 部署](DOCKER.md) 完成首次密码设置。
- 访问 `/api/v1/health` 应返回 HTTP 200。未登录访问 `/api/v1/settings` 和 `/api/v1/sources` 应返回 HTTP 401。
- 登录后修改访问密码，检查旧会话失效。重启应用后，使用新密码登录并核对已保存的设置。容器部署还要测试保留卷重建容器，确认密码和配置仍可用。

## 首页和搜索

1. 在模拟数据中分别检查豆瓣榜单和本地最近更新。让单个来源临时失败，确认其他内容仍然可用。再次刷新时检查缓存、更新时间和错误提示。
2. 检查 `GET /api/v1/sources` 返回的实时来源目录，包括 TorBT、Knaben、LimeTorrents、Nyaa 和 Telegram 频道。在“搜索偏好”部分启用后保存，重开页面确认选择不变。
3. 用公开测试片名验证关键词搜索、TMDB 片名辅助、分批返回、去重及清晰度排序。检查空结果与访问异常的提示能否区分，单个来源超时时应保留其他结果。
4. 在影片详情页查询“首页已收录”，验证本地索引可单独使用。取消全部实时来源后，检查手动粘贴资源和导入种子的入口仍可用。
5. 使用桌面和手机宽度检查海报、筛选、详情、文件选择及设置页，确认没有横向溢出或页面错误。

## 预览与入库

- 用模拟服务测试磁力文件勾选、115 分享预览、同名冲突及命名修正。检查未确认的助手方案不会创建入库任务。
- 确认任务状态和文件清单在重启后保留。下载或移动结果不确定时先核对远端，避免重复提交。
- 仅在获得授权的测试账号上执行真实入库。逐项核对 115 目录和文件、STRM 生成与链接可访问性、本地 NFO 和图片、Emby 刷新及客户端播放。记录每项结果。健康接口和连接检测无法覆盖这些步骤。
- 备份并在隔离目录中验证恢复，确认数据库、凭据、主密钥和本地元数据缓存完整。

## 早期界面示例

下列截图用于说明常见操作。当前布局、来源列表和可用设置以所安装版本为准。

| 操作 | 示例 |
| --- | --- |
| 资源搜索与排序 | [关键词](search-preview.png) · [来源选择](sources-preview.png) · [桌面排序](resource-order-desktop.png) · [手机排序](resource-order-mobile.png) |
| 搜索异常 | [空结果](lime-empty-preview.png) · [来源要求验证](lime-challenge-mobile.png) |
| 频道索引 | [桌面](channels-web-preview.png) · [手机](channels-web-mobile.png) |
| 影视发现 | [桌面海报墙](tmdb-discover-desktop.png) · [手机海报墙](tmdb-discover-mobile.png) · [剧集详情](tmdb-detail-mobile.png) · [未配置时](tmdb-setup-mobile.png) |
| 分类筛选 | [桌面](discover-filters-desktop.png) · [手机](discover-filters-mobile.png) |
| 入库位置和文件 | [目录选择](folders-preview.png) · [桌面勾选](magnet-selection-desktop.png) · [手机勾选](magnet-selection-mobile.png) |
| 命名预览 | [桌面](naming-preview-desktop.png) · [手机](naming-preview-mobile.png) |
| 辅助命名 | [桌面](llm-naming-desktop.png) · [手机](llm-naming-mobile.png) |
