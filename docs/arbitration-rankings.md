# 仲裁排行榜数据

- 数据口径：arbi.wf.wiki 公开排行榜任务视图（各节点取最佳成绩），满状态 1 小时期望生息，不是单局实收数量。
- 2026-12-30 用户提供的数据包含 10 个任务视图的 80 条唯一节点最佳记录，全部按节点 ID 和 canonical 任务类型核实，保留原始评级与每小时精确值。38 S、18 A+、10 A、5 A-、9 F。
- 原离线表共 88 个仲裁节点，未提供实测的 8 个（Tikal、Cholistan、Kiliken、Augustus、涂沃主厅、奥金工场、Yuvarium、Despina）按要求记 F，效率未知。实测 F 仍展示其真实数据；历史手工覆盖与 browse.wf 旧评级不再参与（用户的旧文件保持原样）。
- Tyana Pass 与墓垒游戏底层任务类型均为 MT_DEFENSE，按准确节点 ID 标识为镜像防御，可独立查询。仲裁排期来源仍为 browse.wf。
- 插件不自动调用排行榜内部接口或登录。获得更新、核实的完整节点级数据后，可以更新内置快照；或在本地插件数据目录放入 `mappings/arbitration_rankings.json` 并重启。节点必须使用当前离线资源的唯一 ID，任务类型一致。不接受玩家、队伍或单局记录字段。更新日期较旧不会覆盖较新的内置记录；无效文件整体忽略。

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
