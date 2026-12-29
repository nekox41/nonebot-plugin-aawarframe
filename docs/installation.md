# 安装

插件需要 Python 3.12 和 NoneBot2。根据机器人使用的协议，选择对应的安装方式即可。

## 通过 PyPI 安装

QQ 官方机器人：

```bash
pip install "nonebot-plugin-aawarframe[qq]"
```

OneBot V11：

```bash
pip install "nonebot-plugin-aawarframe[onebot]"
```

两个协议都要使用：

```bash
pip install "nonebot-plugin-aawarframe[qq,onebot]"
```

如果还要使用紫卡图片识别，再安装 OCR 依赖：

```bash
pip install "nonebot-plugin-aawarframe[ocr]"
```

## 在 NoneBot2 中加载

推荐在 NoneBot 项目目录中使用 NoneBot CLI 安装插件：

```bash
nb plugin install nonebot-plugin-aawarframe
```

该命令会安装插件并将其写入当前项目的 `pyproject.toml`。如果使用 pip 安装，则需要手动在项目配置中加入插件名；pip 的安装机制不会自动修改调用方项目文件。

在项目的 `pyproject.toml` 中配置：

```toml
[tool.nonebot]
plugins = ["nonebot_plugin_aawarframe"]
```

如果已经存在 `[tool.nonebot]`，只需合并 `plugins` 条目，不要覆盖原有插件和适配器。也可以在启动代码中加载：

```python
nonebot.load_plugin("nonebot_plugin_aawarframe")
```

## Playwright 浏览器（首次部署必须执行）

插件使用 `nonebot-plugin-htmlrender` 和 Playwright 生成图片卡片。浏览器需要与 Python 包分开安装；pip 本身没有受支持的安装后钩子，不能在 `pip install` 结束时可靠地执行浏览器下载。因此安装完插件后，先在运行 NoneBot 的同一个 Python 环境执行一次：

```bash
aawarframe-install-browser
```

该命令会将 Chromium 安装到当前系统用户的共享目录：

- Linux/macOS：`~/.cache/aawarframe/playwright`
- Windows：`%USERPROFILE%/.cache/aawarframe/playwright`

同一系统用户下的多个 NoneBot 项目会共用该目录。后续项目执行同一命令时，Playwright 会检查并复用已安装的浏览器；如果当前 Playwright 版本需要不同的 Chromium revision，则会补齐对应版本。

插件加载时会在初始化 htmlrender 前设置 `PLAYWRIGHT_BROWSERS_PATH`，确保渲染进程使用上述共享目录。也可以通过环境变量 `PLAYWRIGHT_BROWSERS_PATH` 指定自定义目录；该变量优先级最高。若未设置，则使用 AaWarframe 的共享目录。

全新 Linux 主机缺少 Chromium 系统依赖时，可额外执行：

```bash
aawarframe-install-browser --with-deps
```

此选项会调用 Playwright 安装系统依赖，可能需要 root/sudo 权限；普通浏览器安装不会自动调用 apt，也不会在机器人启动或首次图片渲染时下载浏览器。

## 从 GitHub Release 手动安装

如果不想通过 PyPI 安装，可以到 [GitHub Releases](https://github.com/nekox41/nonebot-plugin-aawarframe/releases) 下载手动安装包。

解压后会得到 `nonebot_plugin_aawarframe` 插件目录和 `aawarframe_browser_cli.py` 辅助模块。将插件目录放入 NoneBot 项目的插件目录，并将辅助模块放在 NoneBot 项目根目录（与启动脚本同级），再按项目原本的方式加载插件。手动安装包不会自动安装 Python 依赖；请先在项目环境安装 Playwright，再执行 `python aawarframe_browser_cli.py` 安装共享 Chromium。

## WebUI

WebUI 使用 NoneBot2 的 FastAPI Driver，与 NoneBot 共用同一个 HTTP 服务，不会额外启动 Uvicorn 或占用独立端口。本插件通过 `nonebot2[fastapi]` 声明了驱动依赖，使用 pip 安装插件时会一并安装 FastAPI 和 Uvicorn。如果希望通过 NoneBot CLI 安装或确认驱动器，请在项目虚拟环境中执行：

```bash
nb driver install fastapi
```

然后在 NoneBot 的环境配置（`.env`）中启用 FastAPI，并保留原有的 HTTPX、WebSocket 客户端能力：

```dotenv
DRIVER=~fastapi+~httpx+~websockets
```

如果你的项目不使用其中某个客户端能力，可以按实际需要删去对应的 `+~httpx` 或 `+~websockets`。注意，安装驱动器不会自动修改 `DRIVER` 配置；修改后需要重启 NoneBot。

WebUI 地址为 `http://127.0.0.1:8080/aawarframe/`（默认 NoneBot 端口为 8080）。如果 NoneBot 的 `PORT` 不同，请使用相同端口。WebUI 不需要口令，仅允许本机连接；远程访问请使用 SSH 本地端口转发，不要将其直接暴露到公网。

## 图片渲染

浏览器在首次运行机器人前已经安装完成，因此首次图片查询不再承担浏览器下载和系统依赖安装的工作。若图片卡片无法生成，请检查 `PLAYWRIGHT_BROWSERS_PATH` 是否与安装命令使用的目录一致，以及运行 NoneBot 的账号是否有权限访问该目录。

所有图片卡片使用新版模板。WebUI 的「总览 → 卡片预览」可以用示例数据查看各类卡片的样式。

## 升级前

插件的数据默认保存在 `data/aawarframe`。升级前建议备份这个目录，里面可能有本地资源、市场索引、订阅和其他运行数据。
