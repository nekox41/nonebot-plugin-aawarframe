# 配置来源与旧管理数据保留

这是删除 WebUI 后的配置边界，不再存在网页配置中心、命令/群组编辑器或诊断管理接口。

## 当前权威来源

- 业务运行参数：`RuntimeConfig` 的代码默认值，见[默认设置](configuration.md)。
- 命令目录与默认权限：`commands/control.py` 的 `DEFAULT_COMMANDS`。不从数据库读取命令重命名、启停或名单。
- 数据目录与 OCR 解释器：NoneBot 宿主部署配置；已有目录仍由 `data/aawarframe/bootstrap.json` 定位。
- Wiki 账号密码及专用代理：每次启动从 NoneBot 配置读取，不写入 SQLite、日志或图卡。
- QQ AppID/Secret、Driver、监听地址、PORT 和 QQ 事件 intent：由宿主和适配器管理，不由本插件修改。

## 保留但不再应用的旧设置

`settings.app_config`、`settings.control`、`settings.qq_groups`、`settings.command_scheme`、旧迁移报告和备份原样保留，不会因默认值加载而被更新或删除。旧自定义名字、启停、ACL/群组禁用和网络/渲染/OCR选项不再生效；默认开放内置命令是本次有意的行为变更，部署时需核对平台与宿主权限。

物品目录、人工别名/节点映射、订阅规则、投递去重和缓存不属于已删除的管理设置，继续按原业务方式使用。

## 删除的管理能力

- 四页 WebUI（总览、群组、订阅管理、设置）及静态 HTML/CSS/JS。
- `/aawarframe/` 挂载及全部 WebUI `/api/*` 管理端点。
- 页面卡片预览、群资料获取/批量开关、管理员代建/删除订阅、配置保存/重置/报告、更新检查、OCR状态面板与资源/协议统计接口。
- 为 WebUI 强制 FastAPI Driver 的启动检查和依赖 extra。

开发用 `rendering/preview_data.py`、`rendering/live_preview.py` 及视觉验收脚本继续保留；它们不是在线 Web 管理服务。独立的进程内 Core API 继续保留，需要直接 FastAPI 依赖但不要求 NoneBot FastAPI Driver。
