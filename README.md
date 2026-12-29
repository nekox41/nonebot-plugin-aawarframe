<div align="center">

<img src="./imgs/logo.png" width="132" alt="Aa 的 Warframe 助手">

# Aa 的 Warframe 助手

把 Warframe 的常用信息带进聊天。

[![PyPI](https://img.shields.io/pypi/v/nonebot-plugin-aawarframe.svg)](https://pypi.org/project/nonebot-plugin-aawarframe/)
[![Python](https://img.shields.io/badge/Python-3.12-blue)](https://www.python.org/)
[![License](https://img.shields.io/github/license/nekox41/nonebot-plugin-aawarframe.svg)](./LICENSE)

</div>

它是一个基于 NoneBot2 的 Warframe 查询插件。你可以在 QQ 里查看游戏状态、查询交易信息、分析紫卡，也可以订阅自己关心的变化。

仅支持 QQ 官方机器人。查询结果会整理成图片卡片，尽量让信息一眼就能看清。

## 能做什么

- 查看世界状态、裂缝、赏金和每周轮换
- 查询 Warframe Market 挂单、成交趋势和遗物部件
- 查询紫卡价格、词条数值，并识别紫卡截图
- 订阅夜灵、裂缝、仲裁和市场等提醒
- 搜索 Warframe Wiki

## 文档

| 想了解什么 | 文档 |
| --- | --- |
| 安装与手动部署 | [安装指南](docs/installation.md) |
| 插件配置 | [配置说明](docs/configuration.md) |
| 有哪些功能、怎么使用 | [功能介绍](docs/features.md) |
| 代码如何组织 | [项目架构](docs/architecture.md) |
| 数据、缓存、渲染和 OCR | [技术细节](docs/technical-details.md) |
| 三套主题与 QQ 消息呈现 | [视觉规范](docs/visual-design.md) |

## 支持

- Python 3.12
- NoneBot2
- QQ 官方机器人

## 许可

本项目代码使用 [MIT License](LICENSE)。游戏图像与商标归 Digital Extremes 或相应权利人，不包含在 MIT 授权内；非商业粉丝使用遵循 [Digital Extremes 粉丝内容政策](https://www.warframe.com/en/contentpolicy)。详情见[随包素材声明](nonebot_plugin_aawarframe/rendering/ASSET-NOTICE.md)和[来源记录](docs/weekly-sources.md)。


## WebUI Driver 要求

WebUI 使用 NoneBot2 原生 FastAPI Driver，与机器人共用 HTTP 服务。请在 NoneBot 项目环境执行 `nb driver install fastapi`，并在 `.env` 中设置 `DRIVER=~fastapi+~httpx+~websockets`（按需保留已有客户端 Driver）。默认访问地址：`http://127.0.0.1:8080/aawarframe/`。安装 Driver 不会自动修改 `DRIVER` 配置，修改后需要重启 NoneBot。
