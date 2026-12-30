# 游戏图像来源与使用范围

本软件的 MIT 许可证仅适用于代码，不授予 Warframe 美术、商标或第三方素材的版权。游戏物品、武器、战甲及奖励图像归 Digital Extremes 或相应权利人所有；本项目按 [Digital Extremes 的粉丝内容政策](https://www.warframe.com/en/contentpolicy) 将缩略图用于非商业粉丝工具。商用等其他使用不因此取得授权。

- `starter-art.json`：`source` 与 `catalog_revision` 指向 [WFCD/warframe-items](https://github.com/WFCD/warframe-items)，`thumbs` 的键即原始 `data/img/<文件名>`。游戏文件经缩小转换。
- `weekly-art.json`：`sources` 逐项列出对应的公开 WFCD、社区分发或 Warframe Wiki 游戏文件 URL，`thumbs` 提供同名缩略图。
- 预置缩略图最大边 128 像素；运行时经已登记的准确资源引用按需下载，缩略为最大边 112 像素。预置包不是素材白名单；图片不可用时仍显示准确名称。
- 周报当周实报来自公开世界状态和有日期的社区资料。详见[项目数据来源记录](https://github.com/nekox41/nonebot-plugin-aawarframe/blob/master/docs/weekly-sources.md)。Warframe Wiki 的贡献内容与本项目代码分别授权。
