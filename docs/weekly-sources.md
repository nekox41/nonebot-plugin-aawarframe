# 周轮换与物品图

**数据层**。使用 DE 的[公开世界状态](https://api.warframe.com/cdn/worldState.php)（PC），在 `Activation <= now < Expiry` 内消费 LiteSorties、Conquests、EndlessXpSchedule、SeasonInfo 和 KnownCalendarSeasons。氏族用 WeeklyVaultBonusRewards 的当前 WeekCount，而非数组第一行；不读取 RewardClaimed。普通/钢铁回廊只展示本周选择。沉沦之地的楼层挑战有公开实况，但奖励池不等于本周已抽到的奖励；仅从 [The Descendia 的当周表格](https://wiki.warframe.com/w/The_Descendia) 读取当前修订：章节、表格两处日期必须同时等于本周周一，且区分普通/钢铁、蓝图/成品与数量。只呈现两种难度的实际奖励，不显示挑战或楼层。若同步奖励表缺失，仅允许使用具备明确周一日期的零账户玩家实报（示例：[2026-12-28 的两路线实际记录](https://www.reddit.com/r/Warframe/comments/1yvfeh3/weekly_missionsrewards/)）。汇总不伪造楼层或补齐未上报项；下一周自动失效。午夜电波当前轮换商品与周任务是不同的数据，未验证的商品不写入周报。

**四天轮换**。 [信条](https://wiki.warframe.com/w/Tenet_Weapons)的五件埃尔戈武器每件 40 堕落全息密钥，2015-12-03 UTC 为周期锚。[终幕](https://wiki.warframe.com/w/Coda_Weapons)每件 10 活体心肌细胞，2025-03-18 UTC 的 A 组和 B 组各四天。[DE 38.5](https://www.warframe.com/en/patch-notes/pc/38-5-0)。公开世界状态不提供逐把武器的随机值。使用英文 Warframe Wiki 正常的匿名 MediaWiki revisions API，以玩家上报的活动行对比轮换前最后修订；未核实/没有变化证据的行仅列武器与固定价，不猜元素或百分比。页面格式变化、数值越界或上游断线不会把上一轮数据变成本轮。原有灰机搜索入口不参与这些查询。

**每周商店**。[言录使当周实报](https://wiki.warframe.com/w/Acrithis/Current_Offerings)的五个货名和明确日期必须与本周相符；数量和苦栓价格来自[Acrithis](https://wiki.warframe.com/w/Acrithis)同名报价。[鸟三](https://wiki.warframe.com/w/Bird_3)按 2022-09-12 UTC 锚点三周循环（蔚蓝 → 琥珀 → 深红），每颗 30,000 声望。钢精使用仓库原有核对过的八周表。[娜塔喀萨当周实报](https://wiki.warframe.com/w/Natahgasa/Current_Offerings)独立核对[主条目](https://wiki.warframe.com/w/Natahgasa)的本周更新日期、货物和双币价格，两者不符即留缺。资料来自 Warframe Wiki 贡献者，不是游戏服务器发布的随机数值接口。

**图像**。展示 [WFCD/warframe-items](https://github.com/WFCD/warframe-items) 目录中能通过游戏内部引用或唯一精确名称认出的物品。使用项目的 imageName、WFCD [图片分发](https://cdn.warframestat.us/img/TenetFerrox.png)和对应 GitHub 镜像，先取缩略图缓存。原始游戏美术归 Digital Extremes，不属于本仓库代码的 MIT 授权；按其[非商业粉丝内容政策](https://www.warframe.com/en/contentpolicy)使用。提供小型离线初始集（rendering/starter-art.json）和周报精选的逐项可追溯图片（rendering/weekly-art.json 的 sources 字典）。后者个别图使用[英文 Wiki 的游戏文件](https://wiki.warframe.com/)作为公开来源，保留真实图像、未使用 AI 替代。图表只解析唯一精确匹配，或多个同名变体共享同一图片的情况；拒绝近似名。每张图最多解析 32 项，宽幅周报 96 项；网络并发 4，预算 3.5 秒；运行时缩略图最长边 112px、24KiB/张，磁盘最多 384 张，60 天。缺图保留原文，Chromium 不热链。

**周报架构**。1800 像素多栏图，仅本功能改变宽度，其余输出仍为 1200。以 UTC 周一起止、当前周真实数据内容、主题及素材/模板版本为缓存标识。完整同一份内容和主题只需一次 Chromium 截图，最终 JPEG 原子落盘，进程重启可复用，过期周清理。完整数据最多每 6 小时轻量复核：没有实际业务变化，不重渲染；源缺失、缓存回退或图片不全只短缓存 3 分钟，不把残缺版永久存盘。不缓存群号、账号或个人进度。日历只显示六组选奖；优先游戏资料的中文名称，再用已核实的[中文 WorldState 词表](https://github.com/WFCD/warframe-worldstate-data/blob/master/data/zh/languages.json)，未识别项仅显示「奖励待确认」，不泄漏程序键。


**公共静态资源与行情**。商品图按 GRQ 目录签名、资源 ID、公开静态文件 URL 缓存在服务端：仅可信公开图库与 WM 静态资源，原图最多 96MiB / 512 项 / 60 天，统一并发与原子替换；同一 URI 的并发请求合并。目录签名或文件名变化后不复用旧图。Market 的商品详情只保存公开名称、图标、等级和子类型等白名单字段，按 collections.items 版本/语言/slug 单独校验，磁盘最多 256 项；目录索引在版本不变时复用。出售者、价格、数量、状态均按原订单请求维度单独刷新，绝不进入静态商品文件。
