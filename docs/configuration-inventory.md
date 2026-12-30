# 配置盘点与迁移映射（WebUI Phase 0）

> 本文是 Issue #44 的 Phase 0 交付物。只记录现状、配置归属和目标数据模型，不改变运行时行为，也不在本阶段删除任何旧配置。

## 1. 范围边界

本次重构的目标是：**插件自身的配置在 WebUI 中统一查看和管理，不再要求用户编辑插件专属的 `AAWARFRAME_*` 环境变量。**

以下内容不属于插件配置迁移范围，仍由宿主或适配器管理：

- NoneBot 自身的 Driver、HTTP 监听端口、插件加载列表、命令前缀等宿主配置，例如 `DRIVER`、`PORT`、`command_start`。
- QQ 官方适配器的 AppID、Secret、WebSocket/Webhook 地址及平台凭据。
- 灰机 Wiki 账号密码（`aawarframe_wiki_username` / `aawarframe_wiki_password`）：由用户在 NoneBot 配置文件中维护，每次启动从 `get_plugin_config(Config)` 读取并直接注入 Wiki 客户端；不写入 SQLite `app_config`，不在 WebUI 返回。未同时配置两项时 Wiki 走匿名模式（不携带会话 Cookie）。
- Python 解释器、虚拟环境、系统字体、Playwright 浏览器和容器挂载等部署环境。
- 测试联调专用的 `NAPCAT_*`、`TEST_QQ`、`TEST_GROUP`、`FONTCONFIG_FILE` 和 `PLAYWRIGHT_BROWSERS_PATH`。这些变量只服务于 `tests/napcat`，不应进入生产 WebUI。
- `AAWARFRAME_WORLDSTATE_PROXY` 是历史版本的插件配置名；升级时只捕获并在迁移报告中提示，不会自动应用为全局代理。

**不要将宿主环境变量或适配器凭据复制到插件配置中心。** WebUI 继续只允许本机访问；远程访问应使用 SSH 本地端口转发。

## 2. 当前配置入口与启动时序

### 2.1 当前事实

1. 插件入口通过 `get_plugin_config(Config)` 读取 NoneBot 配置，但只在尚未创建 `data/aawarframe/bootstrap.json` 时读取。
2. 首次启动时，`Config` 作为旧环境配置/默认值来源，`load_runtime_config()` 将其转换为 `RuntimeConfig`，写入 `registry.sqlite3` 的 `settings` 表 `app_config` 项，并创建数据目录定位文件。
3. 定位文件存在后，启动过程根据其中的 `data_dir` 找回数据目录，不再读取插件环境变量；SQLite 中的 `app_config` 成为运行时权威配置。
4. WebUI 通过 `/api/config` 读取设置，通过带 revision 的 `PUT /api/config` 保存设置。服务端使用 Pydantic 模型校验，并返回需要重启的字段。
5. 旧版持久化配置会自动升级到当前 schema：迁移前快照、新配置与逐字段迁移报告通过同一 SQLite 事务写入；保留可识别设置、列出采用默认值和忽略的旧字段，并将已固定的缓存 TTL 规范化为当前策略。旧版仅供世界状态使用的代理不会自动扩大为全局代理，WebUI 会展示需要人工确认的提示。高于当前版本的 schema 会明确拒绝启动，但不会修改或删除原数据。

### 2.2 当前数据文件

| 位置 | 当前用途 | 目标处理方式 |
|---|---|---|
| `data/aawarframe/bootstrap.json` | 数据目录定位指针；保存 `data_dir` | 保留为启动引导元数据；在 UI 展示实际数据目录，默认只读 |
| `<data_dir>/registry.sqlite3` | GRQ 资源注册表及带 revision 的 `settings` 表 | 继续作为配置仓库；统一通过配置服务读写 |
| `<data_dir>/subscriptions.sqlite3` | 订阅、轮询状态、事件去重和通知发件箱 | 保持关系型表结构；由 WebUI 订阅中心调用服务 API，不将事件表塞入单个 JSON 配置 |
| `<data_dir>/wiki.sqlite3` | 本地 Wiki 页面索引 | 作为业务缓存数据，不属于用户配置 |
| 包内 `assets/`、`resources/` | 离线资源、OCR 模型和字典 | 作为随包资源；OCR 页面只展示状态与校验结果 |

## 3. 插件运行配置字段清单

下表同时列出旧的 `Config` 首次启动输入和当前 `RuntimeConfig` 持久化字段。默认值及范围以当前 Pydantic 定义为准。

| 字段 | 默认值 / 校验 | 当前状态 | 目标归属 |
|---|---|---|---|
| `aawarframe_cache_dir` | `data/aawarframe`；Path | 首次启动确定数据目录，随后由 bootstrap 指针定位；WebUI 只读展示 | 系统 / 数据目录；迁移或更改目录必须有独立、可验证的搬迁流程 |
| `aawarframe_network_proxy` | `None`；HttpUrl 或空值 | WebUI 可修改；普通 HTTP、市场、世界状态、图片等使用；Wiki 未单独设置 `aawarframe_wiki_proxy` 时回退使用 | 网络设置；若 URL 含用户名/密码，必须脱敏显示，读取接口不得回显凭据 |
| `aawarframe_wiki_proxy` | `None`；字符串（支持 `socks5h://`） | 宿主配置；Wiki 客户端专用代理，不迁入 SQLite，不在 WebUI 返回 | 宿主配置；机房直连 IP 触发 Cloudflare 挑战时配合本机 WARP 等出口使用 |
| `aawarframe_worldstate_proxy` | 旧版可选 URL | 仅作为迁移识别字段；不自动迁入全局代理，避免改变旧配置的代理作用范围 | 迁移报告中提示用户人工确认后重新配置 |
| `aawarframe_http_timeout` | `30`；大于 0 且不超过 60 秒 | WebUI 可修改并立即应用；同时还存在 `Control.Settings.options.http_timeout` 的重复副本 | 网络设置；合并为唯一权威字段，删除重复存储 |
| `aawarframe_render_theme` | `lacuna`（月瓷）；另支持 `relay`、`slice` | WebUI 可修改；立即生效 | 渲染主题 |
| `aawarframe_weekly_prewarm_enabled` | `True` | WebUI 可修改；关闭即时取消后台预热，不影响命令查询 | 渲染设置 |
| `aawarframe_weekly_prewarm_themes` | `[]`（跟随当前主题）；可选三套主题，按顺序去重 | WebUI 可修改；即时补齐未完成的主题 | 渲染设置 |
| `aawarframe_qq_native_keyboard` | `false` | 仅在机器人已获 QQ 官方权限后启用；立即生效 | QQ 原生交互 |
| `aawarframe_render_concurrency` | `2`；范围 1–2 | WebUI 可修改；当前变更需要重启渲染器 | 性能 / 渲染设置；明确标记生效方式 |
| `aawarframe_ocr_python` | `None`；可选解释器路径 | 不在设置表单中编辑；OCR 状态页展示实际使用的解释器，未指定时使用当前 Python | OCR 状态信息；保持只读，不扩展为模型下载、导入或切换功能 |
| `aawarframe_riven_passive` | `False` | WebUI 可修改；控制被动紫卡识别开关 | 紫卡识别设置 |
| `aawarframe_riven_passive_threshold` | `0.72`；范围 0–1 | WebUI 可修改 | 紫卡识别设置 |
| `aawarframe_riven_passive_cooldown` | `60` 秒；范围 0–3600 | WebUI 可修改 | 紫卡识别设置 |
| `aawarframe_worldstate_ttl` | `300` 秒；范围大于 0 且不超过 300 | 存在于 RuntimeConfig，但运行时固定使用 300 秒；API 也返回固定值 | 内部缓存策略，不作为用户设置 |
| `aawarframe_market_ttl` | `60` 秒；范围大于 0 且不超过 60 | 存在于 RuntimeConfig，但运行时固定使用 60 秒；API 也返回固定值 | 内部缓存策略，不作为用户设置 |
| `aawarframe_network_policy_version` | `1` | 配置 schema / 网络策略迁移标记，不是运行参数 | 内部 schema 元数据，不在 UI 展示 |
| `aawarframe_config_schema_version` | `1` | RuntimeConfig 配置结构版本；旧版本自动迁移并保留快照 | 内部 schema 元数据，不在 UI 展示 |
| `aawarframe_admin_enabled` | `True` | 仅存在于旧 `Config`；当前 WebUI 无独立启停配置 | 已过时字段；确认兼容窗口后从旧 Config 移除 |
| `aawarframe_admin_host` | `127.0.0.1` | 仅存在于旧 `Config`；WebUI 实际挂载在 NoneBot FastAPI Driver 上 | 已过时字段；不迁入 WebUI |
| `aawarframe_admin_port` | `8443`；旧模型范围 1024–65535 | 仅存在于旧 `Config`；实际端口由 NoneBot Driver 的 `PORT` 决定 | 宿主端口配置，不属于插件；从旧 Config 移除 |

### 3.1 当前 WebUI 暴露情况

当前设置表单可编辑 HTTP 超时、网络代理、渲染并发与主题、公共周常预热及其主题、QQ 原生交互、被动紫卡识别开关、识别阈值和冷却时间。数据目录只读显示。OCR 页面只展示解释器、依赖导入、模型完整性和工作进程状态。

当前仍需在后续阶段处理的差异：

- `aawarframe_ocr_python` 没有编辑入口；目标是只读显示实际解释器，不增加模型管理功能。
- `aawarframe_cache_dir` 只读；修改数据目录不能作为普通热更新设置。
- `http_timeout` 以 `app_config` 中的 RuntimeConfig 为权威来源；Control 中只保留同步的运行时兼容镜像，不再单独作为配置来源。
- `network_proxy` 已改为脱敏展示 scheme/host/port；用户名、密码、路径和查询参数不通过 GET API 返回。未提交新值时保留原代理，清除操作需要显式勾选。
- TTL 字段在 schema 中存在，但运行时实际固定为 300 / 60 秒；不应把“显示字段”误当作可调配置。

## 4. 控制、群组与订阅数据

这些数据不是普通运行参数，但同样需要纳入统一 WebUI 管理工作流。

| 当前存储键 / 数据库 | 数据内容 | 当前能力 | 目标页面 |
|---|---|---|---|
| `settings.control` | 全局 ACL、命令清单、命令启用状态、命令名/别名、前缀、命令级 ACL，以及重复的 `options.http_timeout` | 消息路由即时读取；保存使用 revision 校验 | 功能设置 / 权限管理 |
| `settings.qq_groups` | `bot_id/group_id -> enabled` 的群消息开关 | WebUI 可查看群列表并启停；群资料按需查询并缓存 | QQ 群管理 |
| `settings.command_scheme` | 命令配置迁移版本 | 内部迁移标记 | 不展示 |
| `subscriptions.sqlite3` | 订阅规则、用户可见编号、事件基线、去重记录、通知发件箱、重试状态 | 目前主要通过聊天命令管理；WebUI 订阅中心尚未实现 | 订阅中心 |
| `wiki.sqlite3` | Wiki 页面索引 | 自动维护本地索引 | 不作为配置页面 |

命令与 ACL 的现有字段：

- 全局 ACL：`allow_users`、`allow_groups`、`deny_users`、`deny_groups`。
- 每条命令：`feature`、`name`、`aliases`、`enabled`、`prefix`、命令级 ACL。
- 群开关当前只保存启用状态；群备注、群级默认权限、订阅数量和订阅矩阵尚未实现。

## 5. 宿主配置与插件配置的边界

| 配置类别 | 示例 | 是否迁入 AaWarframe WebUI | 原因 |
|---|---|---|---|
| NoneBot 服务 | `DRIVER`、`PORT`、HTTP 服务绑定 | 否 | 决定宿主 HTTP 服务及 Driver；WebUI 复用宿主服务 |
| 适配器连接 | QQ AppID / Secret、官方适配器配置 | 否 | 由 NoneBot 适配器负责；避免插件重复保存凭据 |
| 插件运行参数 | 网络代理、HTTP 超时、渲染并发、紫卡被动识别 | 是 | 由插件 RuntimeConfig 管理 |
| 插件命令和权限 | 命令开关、别名、前缀、全局/命令 ACL | 是 | 由插件 Control 管理 |
| 群和订阅 | QQ 群启停、订阅规则与推送状态 | 是 | 属于插件管理能力 |
| 测试/部署工具 | 官方适配器沙盒配置、字体配置、Playwright 浏览器路径 | 否 | 仅供开发或部署环境使用 |

## 6. 目标配置服务与数据模型

不把所有数据强行塞进一个 JSON 大字段。目标是在现有 SQLite 仓库之上提供一个统一的配置服务，统一 schema、默认值、校验、revision、迁移和运行时应用；高频订阅事件继续使用规范化关系表。

建议的逻辑分区：

| 分区 | 内容 | 数据性质 |
|---|---|---|
| `runtime.network` | 代理、HTTP 超时 | 普通配置；代理凭据需脱敏 |
| `runtime.performance` | 渲染并发、固定缓存策略 | 可调配置与内部常量分离 |
| `runtime.riven` | 被动识别开关、阈值、冷却 | 普通配置 |
| `runtime.storage` | 数据目录、资源版本 | 主要只读；搬迁必须使用专门流程 |
| `access.global` | 全局 ACL | 普通配置 |
| `access.commands[]` | 命令开关、名称、别名、前缀、命令级 ACL | 普通配置 |
| `groups[]` | Bot、群标识、启用状态、备注和群级策略 | 管理数据 |
| `subscriptions` | 订阅对象、目标、规则、状态和投递记录 | 关系型业务数据 |
| `meta` | schema_version、revision、更新时间和迁移记录 | 内部元数据 |

约束：

1. 服务端 schema 是唯一校验来源；前端控件范围不能替代服务端校验。
2. 配置写入必须带 revision，冲突时拒绝覆盖并提示刷新。
3. 每项配置必须声明默认值、合法范围、敏感级别、生效方式和是否可恢复默认。
4. 密钥/带凭据 URL 不得明文回显；日志不得输出凭据。若采用加密，密钥生成、保存和恢复策略必须独立设计，禁止硬编码密钥。
5. 修改配置后返回明确的 `saved`、`restart_required` 或失败状态；运行时热更新和重启要求由字段元数据驱动。
6. 数据目录、宿主 Driver、端口、适配器凭据不作为普通设置项。

## 7. 迁移策略与不可破坏的数据

最终移除插件专属环境变量前，必须完成以下迁移路径：

1. 旧 `Config` 环境值只在首次初始化时导入；之后 SQLite 是唯一运行时来源。
2. 已有配置按 `aawarframe_config_schema_version` 与 `aawarframe_network_policy_version` 自动迁移。
3. 迁移前的完整快照使用独立 setting key 备份；新 `app_config`、备份和 `config_migration_report` 通过单次 SQLite 事务提交。
4. 旧版世界状态专用代理不会自动扩大为全局代理；迁移报告会说明需要重新配置的项目。废弃的独立 admin 字段会被忽略并给出提示。
5. 不支持高于当前版本的 schema 时明确停止启动并保护现有数据；绝不要求用户删除 `app_config` 或整个 `registry.sqlite3`。
6. 迁移完成后，插件自己的 `AAWARFRAME_*` 环境变量不再是配置来源；NoneBot / 适配器 / 部署环境变量仍保留。

## 8. 后续实施顺序

按已确定的渐进顺序推进，避免同时重写业务服务：

1. 配置系统：统一配置服务、schema、revision、迁移报告与持久化。
2. 功能设置：将插件可调运行参数接入统一设置服务，处理敏感值脱敏和生效反馈。
3. 模板：恢复独立完整 HTML/CSS/JS 模板工作流，预览、选择和编辑同一流程完成。
4. 管理功能：群管理、订阅中心、权限管理和备份/恢复入口。
5. 测试：覆盖新旧配置迁移、冲突、回滚、权限、热更新/重启和 UI 状态反馈。

OCR 按只读状态监控处理：显示解释器、依赖导入、模型校验和工作进程状态；不增加模型下载、导入、替换或切换功能。

## 9. Phase 0 验收

- [x] 已列出插件 Config / RuntimeConfig 的全部字段及默认值、校验范围和当前用途。
- [x] 已区分插件配置、Control/ACL、群开关、订阅数据和宿主环境变量。
- [x] 已记录首次启动导入、SQLite 权威配置、bootstrap 指针和当前旧 schema 拒绝行为。
- [x] 已定义后续统一配置服务的数据分区、迁移约束和实施顺序。
- [ ] 后续 Phase 1–6 完成后，才能关闭总目标 Issue #44。
