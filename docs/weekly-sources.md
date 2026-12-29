# 周轮换与物品图

**数据层**。使用 DE 的[公开世界状态](https://api.warframe.com/cdn/worldState.php)（PC），在 `Activation <= now < Expiry` 内消费 LiteSorties、Conquests、Descents、EndlessXpSchedule、SeasonInfo 和 KnownCalendarSeasons。氏族用 WeeklyVaultBonusRewards 的当前 WeekCount，而非数组第一行；不读取 RewardClaimed。普通/钢铁回廊只展示本周选择。沉沦之地的楼层挑战有公开实况，但奖励池不等于本周已抽到的奖励；没有可持续验证的当期逐层奖励接口。不从 The Descendia 页面过时的日期抄录。午夜电波当前轮换商品与周任务是不同的数据，未验证的商品不写入周报。

**四天轮换**。 [信条](https://wiki.warframe.com/w/Tenet_Weapons)的五件埃尔戈武器每件 40 堕落全息密钥，2015-12-03 UTC 为周期锚。[终幕](https://wiki.warframe.com/w/Coda_Weapons)每件 10 活体心肌细胞，2025-03-18 UTC 的 A 组和 B 组各四天。[DE 38.5](https://www.warframe.com/en/patch-notes/pc/38-5-0)。公开世界状态不提供逐把武器的随机值。使用英文 Warframe Wiki 正常的匿名 MediaWiki revisions API，以玩家上报的活动行对比轮换前最后修订；未核实/没有变化证据的行仅列武器与固定价，不猜元素或百分比。页面格式变化、数值越界或上游断线不会把上一轮数据变成本轮。原有灰机搜索入口不参与这些查询。

**每周商店**。[言录使当周实报](https://wiki.warframe.com/w/Acrithis/Current_Offerings)的五个货名和明确日期必须与本周相符；数量和苦栓价格来自[Acrithis](https://wiki.warframe.com/w/Acrithis)同名报价。[鸟三](https://wiki.warframe.com/w/Bird_3)按 2022-09-12 UTC 锚点三周循环（蔚蓝 → 琥珀 → 赤红），每颗 30,000 声望。钢精使用仓库原有核对过的八周表。[娜塔喀萨当周实报](https://wiki.warframe.com/w/Natahgasa/Current_Offerings)独立核对[主条目](https://wiki.warframe.com/w/Natahgasa)的本周更新日期、货物和双币价格，两者不符即留缺。资料来自 Warframe Wiki 贡献者，不是游戏服务器发布的随机数值接口。

**图像**。展示 [WFCD/warframe-items](https://github.com/WFCD/warframe-items) 目录中能通过游戏内部引用或唯一精确名称认出的物品。使用项目的 imageName、WFCD [图片分发](https://cdn.warframestat.us/img/TenetFerrox.png)和对应 GitHub 镜像，先取缩略图缓存。原始游戏美术归 Digital Extremes，不属于本仓库代码的 MIT 授权；按其[非商业粉丝内容政策](https://www.warframe.com/en/contentpolicy)使用。仅随包附 39 张（约 114 KiB）可脱机显示的游戏物品缩略图（`rendering/starter-art.json`），可由同源更新，不属于代码的 MIT 授权；不含官方徽标、第三方同人图或整套素材。每次截图前最多解析 32 张、四个并发、3.5 秒预算。缩略图最长边 112px，最多 24KiB/张，最多 384 张，14 天有效。渲染只使用内嵌数据，不从 Chromium 热链；没有精确可用图像则保留物品名称和业务数值。
