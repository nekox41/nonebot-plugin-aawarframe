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

在 NoneBot 项目的配置中加入插件名和实际使用的适配器。例如，QQ 官方机器人：

```toml
[tool.nonebot]
plugins = ["nonebot_plugin_aawarframe"]
adapters = ["nonebot.adapters.qq"]
```

OneBot V11 使用 `nonebot.adapters.onebot.v11`。如果项目已经有 `[tool.nonebot]` 配置，只需把对应条目合并进去，不要覆盖原有插件和适配器。

也可以在启动代码中加载：

```python
nonebot.load_plugin("nonebot_plugin_aawarframe")
```

## 从 GitHub Release 手动安装

如果不想通过 PyPI 安装，可以到 [GitHub Releases](https://github.com/nekox41/nonebot-plugin-aawarframe/releases) 下载手动安装包。

解压后会得到一个 `nonebot_plugin_aawarframe` 目录。把整个目录放进 NoneBot 项目的插件目录，再按项目原本的方式加载它即可。

压缩包里只有插件目录，不需要再寻找或安装单独的 core 包。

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

插件使用 nonebot-plugin-htmlrender 生成图片卡片。请按该插件的说明准备 Playwright 浏览器运行环境。若普通文本查询正常、图片卡片无法生成，优先检查浏览器是否安装，以及运行用户是否有权限访问浏览器文件。

在 Linux 上首次部署或升级 Playwright 后，请用运行 NoneBot 的账号和 Python 环境，把浏览器安装到 htmlrender 实际使用的目录。htmlrender 0.8.1 的自动补装可能把浏览器下载到 `~/.cache/ms-playwright`，随后仍从另一个目录启动，造成日志先显示 `Installation succeeded`，随后报 `Executable doesn't exist`。

在 NoneBot 项目目录中执行以下命令。示例使用 Linux 默认的 htmlrender 数据目录和项目内的 `.venv`。

```bash
PLAYWRIGHT_BROWSERS_PATH="$HOME/.local/share/nonebot2/nonebot_plugin_htmlrender" \
  .venv/bin/python -m playwright install --only-shell chromium
```

如果配置了 `render.provider_config.storage_path`，请把命令中的路径替换为该配置值。全新 Ubuntu 主机缺少浏览器系统依赖时，可给安装命令加上 `--with-deps`。安装后做一次图片查询，确认能实际出图。

在 WebUI 的「功能设置 → 渲染 → 卡片模板」可选择「默认」或「Claude」。可先打开环境周期卡片预览，再保存设置。保存后，机器人新生成的图片卡片立即使用所选模板。

## 升级前

插件的数据默认保存在 `data/aawarframe`。升级前建议备份这个目录，里面可能有本地资源、市场索引、订阅和其他运行数据。
