# 配置

插件的配置项以 `AAWARFRAME_` 开头，放在 NoneBot 项目的环境文件中，例如 `.env.prod`。

下面列出插件启动时读取的配置。大多数情况下，默认值就够用。

## 常用配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AAWARFRAME_CACHE_DIR` | `data/aawarframe` | 数据、缓存和订阅数据库目录 |
| `AAWARFRAME_WORLDSTATE_PROXY` | 不设置 | 获取官方世界状态时使用的代理地址 |
| `AAWARFRAME_HTTP_TIMEOUT` | `12` | 普通 HTTP 请求超时秒数 |
| `AAWARFRAME_WORLDSTATE_TTL` | `45` | 世界状态缓存秒数 |
| `AAWARFRAME_MARKET_TTL` | `30` | 市场数据缓存秒数 |
| `AAWARFRAME_THEME` | `default` | 图片卡片主题名称 |
| `AAWARFRAME_RENDER_CONCURRENCY` | `2` | 同时渲染的图片数量，范围为 1–2 |
| `AAWARFRAME_OCR_PYTHON` | 自动选择 | OCR 子进程使用的 Python 可执行文件 |
| `AAWARFRAME_RIVEN_PASSIVE` | `false` | 是否开启群聊/私聊消息图片的紫卡被动匹配 |
| `AAWARFRAME_RIVEN_PASSIVE_THRESHOLD` | `0.72` | 32×32 缩略图疑似紫卡的置信度阈值（0–1） |
| `AAWARFRAME_RIVEN_PASSIVE_COOLDOWN` | `60` | 同一会话内同张图片被动匹配的去重冷却秒数 |

## 管理台

管理台默认关闭。确实需要网页管理功能时再开启：

```dotenv
AAWARFRAME_ADMIN_ENABLED=true
AAWARFRAME_ADMIN_HOST=127.0.0.1
AAWARFRAME_ADMIN_PORT=8443
AAWARFRAME_ADMIN_PASSWORD=请替换为自己的长随机密码
```

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AAWARFRAME_ADMIN_ENABLED` | `false` | 是否启动管理台 |
| `AAWARFRAME_ADMIN_HOST` | `127.0.0.1` | 管理台监听地址 |
| `AAWARFRAME_ADMIN_PORT` | `8443` | 管理台端口 |
| `AAWARFRAME_ADMIN_PASSWORD` | 自动生成 | 管理台登录口令 |

管理台使用 HTTP。建议保持监听地址为 `127.0.0.1`，通过 SSH 本地端口转发访问；不要直接暴露在公网。

管理台涉及本地配置与模板修改。通过 SSH 隧道访问时，浏览器使用 `http://localhost:本地端口`。HTTP 不提供传输加密，因此应保持回环地址监听，并通过 SSH 隧道远程访问。

登录后可以在 WebUI 中使用以下功能：

- **运行概览**：查看已注册协议、Bot 数量、资源索引、别名、订阅和图片渲染性能。
- **渲染预览**：使用本地示例数据生成各功能的 WebP 图片，不会为了预览额外请求上游接口。
- **资源别名**：搜索游戏物品并添加、删除自定义别名。
- **模板编辑器**：数据字段和渲染预览直接取自机器人最近一次真实命令生成的完整 `Card`，不是手工模拟数据。每次成功生成卡片后，管理台会自动保存该命令的完整数据；可查看实际 Jinja 字段、插入占位符、创建多个 HTML/Jinja 与 CSS 版本，并按功能选择启用版本。尚未执行过的功能会提示先运行对应命令，不会用假数据填充。
- **仲裁数据**：修改仲裁节点评级与每分钟生息精华记录。

WebUI 的 HTML 覆盖、全局 CSS 主题和功能到 HTML 的绑定配置保存在 `AAWARFRAME_CACHE_DIR/admin/overrides/`，升级插件时会保留。预览数据随源码维护在 `rendering/preview_data.py`，每个功能都有固定的完整 `Card` 数据；预览完全离线，不要求先执行机器人命令，也不会触发外部查询。

## 一个简单的环境文件

```dotenv
AAWARFRAME_CACHE_DIR=data/aawarframe
AAWARFRAME_HTTP_TIMEOUT=12
AAWARFRAME_WORLDSTATE_TTL=45
AAWARFRAME_MARKET_TTL=30
AAWARFRAME_THEME=default
AAWARFRAME_ADMIN_ENABLED=false
```

配置项不需要全部填写。没有写出的项目会使用默认值。

## 数据目录

`AAWARFRAME_CACHE_DIR` 不只是临时缓存目录。订阅、资源索引和用户调整的数据也会保存在这里。迁移机器人或更换部署目录时，记得一并迁移这个目录。


## 模板与主题结构

- 完整 HTML 页面统一放在 `rendering/html/`，每个功能在 WebUI 中独立绑定一个 HTML 文件；HTML 文件不使用 `base.html` 继承。
- 完整 CSS 主题统一放在 `rendering/css/`。每次渲染只加载一份 CSS；WebUI 的全局主题选择对所有功能生效。
- 固定预览数据统一放在 `rendering/preview_data.py`，可直接通过正式的 `CardRenderer` 生成原始模板、填充后的 HTML 和最终图片。
- 自定义 HTML 版本位于缓存目录的 `overrides/html/versions/<feature>/`；自定义 CSS 主题位于 `overrides/css/`。删除自定义 HTML 时会清理所有指向该文件的功能绑定。
