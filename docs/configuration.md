# 配置

完整字段清单、宿主配置边界和迁移映射见[配置盘点与迁移映射](configuration-inventory.md)。

插件运行配置统一保存在数据目录的 SQLite 数据库中，并通过 WebUI 修改。首次启动会自动创建数据目录、SQLite 注册表和默认配置，不需要预先创建配置文件或设置 `AAWARFRAME_*` 环境变量。

## 首次安装与升级

首次启动会从当前 NoneBot 插件配置导入一次可识别设置，并将其写入 SQLite；「功能设置」会显示导入字段、默认字段和忽略的旧字段。之后以 SQLite 中的 `app_config` 为唯一运行时来源，环境变量变化不会覆盖 WebUI 保存的设置。

升级旧版本时，插件会自动迁移旧的 `app_config` 结构，并在同一 SQLite 事务中保存迁移前快照与迁移报告。不会要求手动删除 `app_config`，更不能删除整个 `registry.sqlite3`。旧版仅供世界状态使用的代理不会自动扩大为全局代理；如 WebUI 显示迁移提示，请在「功能设置」中重新确认网络代理。高于当前插件版本的配置 schema 会被安全拒绝，原数据保持不变。

## WebUI 访问

WebUI 注册在 NoneBot2 的 FastAPI Driver 上，与 NoneBot 共用 HTTP 服务，不会单独监听端口。请安装并启用 FastAPI Driver：

```bash
nb driver install fastapi
```

```dotenv
DRIVER=~fastapi+~httpx+~websockets
```

默认访问地址为 `http://127.0.0.1:8080/aawarframe/`，其中端口使用 NoneBot 的 `PORT` 配置（默认 8080）。WebUI 无需口令，但会同时校验客户端连接地址和 Host，只允许本机访问。远程管理请通过 SSH 本地端口转发。

在「设置」中修改网络、渲染和紫卡识别选项。卡片主题默认月瓷（`lacuna`），也可切换至轨道中继（`relay`）或切片（`slice`），保存后立即作用于后续渲染；总览可独立预览任一主题，无需修改已保存设置。已有配置自动补齐默认主题。

周常图片预热默认开启，设置中可以关闭或选择多套预热主题；不选时跟随当前卡片主题，修改即时生效。预热只产生公共查询缓存，不发送 QQ 消息，详见[周常图片预热](weekly-prewarm.md)。

QQ 动态按钮默认关闭；仅在当前机器人已获得 QQ 开放平台相应权限时才启用。使用 WebSocket 接收回调时，还需在宿主的 `QQ_BOTS` 中为该机器人的 `intent` 开启 `interaction: true`（保留其余原有配置），重启宿主连接。使用 Webhook 时需在平台配置相应互动事件并保持签名验证开启。部分设置需要重启后生效，界面会明确标记。QQ 群消息开关独立位于「QQ群配置」。

配置保存使用 revision 乐观锁；多个页面同时编辑时，过期提交会被拒绝而不会覆盖新值。网络代理只展示脱敏后的主机信息，代理凭据不会从配置读取 API 返回。

「OCR 状态监控」会定期检查实际使用的 Python 解释器、OCR 依赖、模型文件及识别工作进程。OCR 依赖随插件正常安装一并安装；如果升级后仍显示缺失，请在运行 NoneBot 的同一 Python 环境重新执行 `python -m pip install -U nonebot-plugin-aawarframe`。

## 数据与备份

配置、订阅及资源数据均保存在数据目录。迁移机器人或更换部署目录时，请完整备份该目录。数据目录位于部署目录内时，定位文件使用相对路径，整体搬迁后可以继续定位；如果自定义数据目录位于部署目录外，也必须一并迁移，并按新位置更新 `data/aawarframe/bootstrap.json` 中的 `data_dir`。

## QQ 群资料显示

「QQ群配置」会按适配器能力获取群名称和头像，并缓存查询结果，避免每次打开页面都重复请求平台接口。QQ 官方适配器使用平台提供的 `group_openid`，不会将 OpenID 冒充成 QQ 群号。旧版数字群号仅保留为历史记录，不会再用于发送消息。

QQ 官方群资料接口可返回群名称等基本资料，但当前接口资料不包含群头像和普通 QQ 群号；因此在官方适配器下，如果适配器没有额外提供头像 URL，页面会使用默认头像占位，不会猜测或伪造群头像/群号。群资料接口可能受 QQ 开放平台白名单和调用频率限制，查询失败时仍保留群消息开关，不影响群消息功能。


## 网络与缓存策略

- HTTP 请求超时默认 30 秒，可在 WebUI 调整。
- 网络代理对世界状态、Warframe Market、紫卡市场、图片及其他普通 HTTP 请求生效；Wiki API 使用独立客户端，优先使用 `AAWARFRAME_WIKI_PROXY`（支持 `socks5h://`），未配置时回退到网络代理，两者都未配置时直连。
- 世界状态快照固定缓存 300 秒。裂缝、赏金、周期、奸商和订阅等所有世界状态消费者均通过同一个 Provider 读取；缓存过期后会合并并发请求、获取新快照并更新缓存，再执行对应业务渲染。
- Warframe Market 订单、成交统计及紫卡市场搜索固定缓存 60 秒；物品目录按上游版本缓存。
- Wiki 搜索优先查询本地 SQLite 页面索引，命中直接返回；未命中才请求 Wiki API 并保存返回页面。Wiki API 请求间隔固定 1 秒，不提供用户配置入口。

### Wiki 灰机账号配置

灰机 Wiki 对匿名程序化访问启用了网关拦截（`huiji-gate-denied`），匿名查询只能命中少量已缓存的 CDN 响应。建议在 NoneBot 的配置文件（如 `.env` 或 `.env.prod`）中填写灰机 Wiki 账号和密码：

```dotenv
AAWARFRAME_WIKI_USERNAME=你的灰机用户名
AAWARFRAME_WIKI_PASSWORD=你的灰机密码
```

- **填写完整账号和密码**：插件每次启动读取这两项配置，首次查询时通过 MediaWiki `clientlogin` 登录并复用 `huiji_session` 会话；遇到会话失效或网关拒绝时自动重新登录一次。请求使用 Safari TLS 指纹模拟（`safari18_0`）通过 Cloudflare，遇偶发挑战自动退避重试。请求绝不伪造或发送空的 `__cf_bm` Cookie，未登录/未携带真实会话时不发送 `Cookie` 头。
- **未配置或只填了一项**：自动走不登录（纯匿名）模式，请求绝不携带任何 `huiji_session` Cookie，可返回 CDN 已缓存的公开搜索结果；若源站返回 `huiji-gate-denied` 或 `huiji-gate-rate`，机器人会提示在配置文件中配置账号密码或稍后重试。
- **机房 IP 或严格 Cloudflare 风控环境**：如果服务器直连 IP 仍返回 403 浏览器验证挑战，可为 Wiki 单独配置出口代理（推荐本机 Cloudflare WARP 的 SOCKS5 代理），不影响其他业务请求：

  ```dotenv
  AAWARFRAME_WIKI_PROXY=socks5h://127.0.0.1:40000
  ```

  未设置 `AAWARFRAME_WIKI_PROXY` 时回退使用全局 `AAWARFRAME_NETWORK_PROXY`；两者都未设置则直连。
- **凭据边界**：账号密码与 Wiki 独立代理只从 NoneBot 配置文件读取，每次启动生效（修改后需重启 NoneBot），不会写入 SQLite 数据库、迁移报告，也不会在 WebUI 接口中返回。
