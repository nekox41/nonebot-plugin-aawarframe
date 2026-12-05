# 配置

插件运行配置统一保存在数据目录的 SQLite 数据库中，并通过 WebUI 修改。首次启动会自动创建数据目录、SQLite 注册表和默认配置，不需要预先创建配置文件或设置 `AAWARFRAME_*` 环境变量。

## 首次安装与升级

新安装使用默认数据目录 `data/aawarframe`，首次启动会自动初始化所需文件。旧版部署如果已有自定义 `AAWARFRAME_CACHE_DIR`，首次启动仍会沿用原目录并写入定位文件，不会覆盖或删除已有数据。

迁移完成后，SQLite 中的配置成为唯一运行时配置来源；后续启动不会用环境变量覆盖 WebUI 中保存的值。确认机器人正常启动后，可以从 NoneBot 环境文件中删除旧的 `AAWARFRAME_*` 项。

## WebUI 访问

WebUI 注册在 NoneBot2 的 FastAPI Driver 上，与 NoneBot 共用 HTTP 服务，不会单独监听端口。请安装并启用 FastAPI Driver：

```bash
nb driver install fastapi
```

```dotenv
DRIVER=~fastapi+~httpx+~websockets
```

默认访问地址为 `http://127.0.0.1:8080/aawarframe/`，其中端口使用 NoneBot 的 `PORT` 配置（默认 8080）。WebUI 无需口令，但会同时校验客户端连接地址和 Host，只允许本机访问。远程管理请通过 SSH 本地端口转发。

在「功能设置」中修改网络、缓存、渲染、紫卡识别、命令和其他插件选项。部分设置需要重启后生效，界面会明确标记。QQ 群消息开关独立位于「QQ群配置」。

模板编辑与功能模板选择位于「渲染与模板」。OCR 页面展示 Python 解释器、运行依赖、模型文件和运行状态。

## 数据与备份

配置、订阅、资源别名及管理台覆盖文件均保存在数据目录。迁移机器人或更换部署目录时，请完整备份该目录。数据目录位于部署目录内时，定位文件使用相对路径，整体搬迁后可以继续定位；如果自定义数据目录位于部署目录外，也必须一并迁移，并按新位置更新 `data/aawarframe/bootstrap.json` 中的 `data_dir`。
