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


## 默认运行方式

插件不再提供 WebUI 或 Web 管理接口，查询、订阅和图片渲染使用代码中的默认参数。
不再强制要求 FastAPI Driver；请按 QQ 官方适配器使用 WebSocket 或 Webhook 选择宿主驱动。
旧数据库、订阅和数据目录会保留，但旧 WebUI 的配置、命令别名、黑白名单及群组禁用开关不再生效。
部署设置与默认值见[配置说明](docs/configuration.md)。
