# 仲裁排行榜数据

- 数据口径：arbi.wf.wiki 公开排行榜的任务视图（各节点取最佳成绩），满状态 1 小时期望生息，不是单局实收数量。
- 2026-12-30 快照来自用户提供的公开排行榜截图，内置九个明确可读的生存节点；其余节点暂保留旧 browse.wf 评级，效率显示缺失，不将原占位值 0 当作真实效率。旧人工记录仅在新源未覆盖时使用。
- 网站公开 HTML 初始只有加载状态；robots.txt 禁止自动访问 /api/。插件不自动抓取、登录或调用内部接口。
- 获得经过授权、核实的完整节点级数据后，可以更新内置快照，或把以下 JSON 放入本地插件数据目录的 `mappings/arbitration_rankings.json` 并重启。节点必须使用当前离线资源的唯一 ID，任务类型必须匹配。不允许玩家、队伍或单局记录字段。更新日期较旧不会覆盖较新的内置记录；无效文件整体忽略。

```json
{
  "source": "https://arbi.wf.wiki/leaderboard",
  "metric": "best_full_state_vitus_per_hour",
  "observed_on": "2026-12-30",
  "entries": [
    {
      "node_id": "SolNode711",
      "mission_type": "MT_SURVIVAL",
      "grade": "S",
      "vitus_per_hour": 1745.2
    }
  ]
}
```
