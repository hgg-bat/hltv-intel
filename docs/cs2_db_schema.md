# CS2 / HLTV 精细化关联数据库设计 (`data/cs2_intel.db`)

> 存储引擎：**SQLite（WAL 模式）**  
> 统计窗口：**近 3 个月滚动（90 天）**  
> 抓取范围：**以 VRS（Valve 排名）为基准，`rank <= 2 × TYLOO_VRS - 1`**（当前天禄 VRS `#48` → 前 **95** 支队；同时记录 HLTV 排名对照）

---

## 一、采集分工说明

| 标识 | 数据来源 | 速度/限制 |
|---|---|---|
| `hltv.py` | HLTV 公开页（新闻/直播/赛程/赛果/排名/赛事/队伍/选手/比赛页） | 快，无浏览器依赖 |
| `opencli` | HLTV `/stats/*` 深度统计页 & 论坛评论（真实 Chrome 桥接） | 中等，增量更新（适合对 Top 30~50 / 大赛按需抓） |
| `pm` | Polymarket Gamma / CLOB API | 快，实时盘口快照与费率 |
| `lp` | Liquipedia CS2 MediaWiki API | 快，公开 JSON，作交叉校验 |

---

## 二、核心表结构（共 10 张表）

### 1. `teams` — 战队主表与双榜单快照
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `team_id` | `INTEGER PK` | HLTV 战队 ID（如 `4863` = TYLOO） | `hltv.py` |
| `name` | `TEXT` | 队名 | `hltv.py` |
| `country` | `TEXT` | 国家/地区 | `hltv.py` |
| `vrs_rank` | `INTEGER` | Valve 全球排名（准入/池子主依据） | `hltv.py team` |
| `vrs_region_rank` | `TEXT` | Valve 地区排名（如 `ASIA #4`） | `hltv.py team` |
| `hltv_rank` | `INTEGER` | HLTV 世界排名 | `hltv.py ranking` |
| `hltv_points` | `INTEGER` | HLTV 积分 | `hltv.py ranking` |
| `weeks_in_top30` | `INTEGER` | 核心阵容在 Top 30 周数 | `hltv.py team` |
| `avg_age` | `REAL` | 平均年龄 | `hltv.py team` |
| `coach` | `TEXT` | 现任教练 | `hltv.py team` |
| `updated_at` | `TEXT` | 更新时间（UTC ISO） | 系统 |

### 2. `team_rankings_history` — 排名快照历史（回测与趋势）
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `id` | `INTEGER PK` | 自增 | 系统 |
| `team_id` | `INTEGER FK` | 关联 `teams` | `hltv.py` |
| `snapshot_date` | `TEXT` | 榜单日期（YYYY-MM-DD） | `hltv.py ranking --date` |
| `source` | `TEXT` | `hltv` / `vrs` | `hltv.py` |
| `rank` | `INTEGER` | 当期排名 | `hltv.py` |
| `points` | `INTEGER` | 当期积分 | `hltv.py` |
| `rank_change` | `INTEGER` | 较上期变动 | `hltv.py` |

### 3. `players` — 选手档案
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `player_id` | `INTEGER PK` | HLTV 选手 ID | `hltv.py` |
| `nickname` | `TEXT` | ID 昵称 | `hltv.py` |
| `real_name` | `TEXT` | 真实姓名 | `hltv.py` |
| `country` | `TEXT` | 国籍 | `hltv.py` |
| `team_id` | `INTEGER FK` | 当前所属战队（可空） | `hltv.py` |
| `role` | `TEXT` | `AWPer` / `IGL` / `Rifler` / `Entry` / `Anchor` | `hltv.py` / 人工标注 |
| `status` | `TEXT` | `active` / `benched` / `standin` / `retired` | `hltv.py` / `lp` |
| `age` | `INTEGER` | 年龄 | `hltv.py player` |
| `updated_at` | `TEXT` | 更新时间 | 系统 |

### 4. `events` — 赛事与含金量分级
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `event_id` | `INTEGER PK` | HLTV 赛事 ID | `hltv.py events` |
| `name` | `TEXT` | 赛事名称 | `hltv.py` |
| `tier` | `TEXT` | `Major` / `S` / `BigEvent` / `LAN` / `Online` / `Qualifier` | `hltv.py` / `lp` |
| `weight` | `REAL` | 赛事权重（如 Major=1.5、S=1.2、Online=0.6） | 策略配置 |
| `prize_pool_usd` | `INTEGER` | 奖金池（USD） | `hltv.py` / `lp` |
| `top10_team_count` | `INTEGER` | 参赛 Top 10 战队数（用于准入判定 `>= 5`） | 计算 |
| `start_date` | `TEXT` | 开始日期 | `hltv.py` |
| `end_date` | `TEXT` | 结束日期 | `hltv.py` |
| `is_lan` | `INTEGER` | `1`=线下 / `0`=线上 | `hltv.py` |

### 5. `matches` — 比赛主表（含赛前强弱与爆冷标记）
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `match_id` | `INTEGER PK` | HLTV 比赛 ID | `hltv.py match` |
| `event_id` | `INTEGER FK` | 关联 `events` | `hltv.py` |
| `played_at` | `TEXT` | 开赛时间（UTC） | `hltv.py` |
| `stage` | `TEXT` | `group` / `playoffs` / `quarterfinal` / `semifinal` / `grand_final` | `hltv.py` / `opencli` |
| `is_arena` | `INTEGER` | 是否观众馆淘汰赛（`1`/`0`） | `lp` / 标注 |
| `format` | `TEXT` | `BO1` / `BO3` / `BO5` | `hltv.py` |
| `is_lan` | `INTEGER` | `1`=线下 / `0`=线上 | `hltv.py` |
| `team1_id` | `INTEGER FK` | 左队 | `hltv.py` |
| `team2_id` | `INTEGER FK` | 右队 | `hltv.py` |
| `team1_vrs_pre` | `INTEGER` | 赛前左队 VRS 排名快照 | 计算 |
| `team2_vrs_pre` | `INTEGER` | 赛前右队 VRS 排名快照 | 计算 |
| `score1` | `INTEGER` | 左队大比分 | `hltv.py` |
| `score2` | `INTEGER` | 右队大比分 | `hltv.py` |
| `winner_id` | `INTEGER FK` | 胜方战队 | `hltv.py` |
| `has_standin` | `INTEGER` | 是否有临时替补（`1`/`0`） | `hltv.py` / 新闻 |
| `is_upset` | `INTEGER` | 是否爆冷（低排名/市场弱方胜出） | 计算 |
| `source_url` | `TEXT` | HLTV 原始链接 | `hltv.py` |

### 6. `match_maps` — 单图明细与 BP 信息
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `id` | `INTEGER PK` | 自增 | 系统 |
| `match_id` | `INTEGER FK` | 关联 `matches` | `hltv.py` |
| `mapstats_id` | `INTEGER` | HLTV `/stats/matches/mapstatsid/...` | `opencli` |
| `map_order` | `INTEGER` | 第几图（1/2/3/4/5） | `hltv.py` |
| `map_name` | `TEXT` | `de_mirage` / `de_ancient` 等 | `hltv.py` |
| `picked_by_team_id` | `INTEGER FK` | 选图方（空=决胜图 decider） | `hltv.py` / `opencli` |
| `team1_rounds` | `INTEGER` | 左队总回合得分 | `hltv.py` |
| `team2_rounds` | `INTEGER` | 右队总回合得分 | `hltv.py` |
| `team1_t_rounds` | `INTEGER` | 左队进攻方回合得分 | `opencli` |
| `team1_ct_rounds` | `INTEGER` | 左队防守方回合得分 | `opencli` |
| `overtime_count` | `INTEGER` | 加时次数 | 计算 |
| `winner_id` | `INTEGER FK` | 单图胜方 | `hltv.py` |

### 7. `team_map_pool` — 近 3 个月战队地图池（BP 预测核心）
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `id` | `INTEGER PK` | 自增 | 系统 |
| `team_id` | `INTEGER FK` | 战队 | `opencli` |
| `map_name` | `TEXT` | 地图名 | `opencli` |
| `window_days` | `INTEGER` | 默认 `90` | 采集参数 |
| `played` | `INTEGER` | 场次 | `opencli team-map-pool` |
| `win_rate` | `REAL` | 胜率（0~1） | `opencli team-map-pool` |
| `pick_rate` | `REAL` | 选图率（0~1） | `opencli team-map-pool` |
| `ban_rate` | `REAL` | 禁图率（0~1） | `opencli team-map-pool` |
| `round_win_rate` | `REAL` | 小分胜率 | `opencli` |
| `t_round_win_rate` | `REAL` | T 方回合胜率 | `opencli` |
| `ct_round_win_rate` | `REAL` | CT 方回合胜率 | `opencli` |
| `updated_at` | `TEXT` | 更新时间 | 系统 |

### 8. `player_map_stats` — 选手 × 比赛/单图 × 对手（对齐 HLTV Top 20 核心维度）
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `id` | `INTEGER PK` | 自增 | 系统 |
| `match_id` | `INTEGER FK` | 关联 `matches` | `hltv.py` / `opencli` |
| `map_name` | `TEXT` | `ALL`（总计）或具体单图 | `hltv.py` / `opencli` |
| `player_id` | `INTEGER FK` | 选手 | `hltv.py` / `opencli` |
| `team_id` | `INTEGER FK` | 选手所属队 | `hltv.py` / `opencli` |
| `opponent_id` | `INTEGER FK` | **对手战队** | `hltv.py` / `opencli` |
| `opponent_vrs_tier` | `TEXT` | `top5` / `top10` / `top20` / `top30` / `top50` / `other` | 计算 |
| `kills` | `INTEGER` | 击杀 | `hltv.py` / `opencli` |
| `deaths` | `INTEGER` | 死亡 | `hltv.py` / `opencli` |
| `assists` | `INTEGER` | 助攻 | `opencli` |
| `adr` | `REAL` | 场均伤害 | `hltv.py` / `opencli` |
| `kast` | `REAL` | 有效参与回合占比 | `hltv.py` / `opencli` |
| `rating` | `REAL` | HLTV Rating（如 3.0/2.1） | `hltv.py` / `opencli` |
| `round_swing` | `REAL` | Round Swing / Impact | `hltv.py` / `opencli` |
| `dpr` | `REAL` | 场均回合死亡 | 计算 / `opencli` |
| `opening_kills` | `INTEGER` | 首杀数 | `opencli` |
| `opening_deaths` | `INTEGER` | 首死数 | `opencli` |
| `multi_kills_2k_plus` | `INTEGER` | 多杀回合数（2K/3K/4K/5K） | `opencli` |
| `clutches_won` | `INTEGER` | 残局 `1vX` 胜数 | `opencli` |
| `t_rating` | `REAL` | 进攻方（T）Rating | `opencli` |
| `ct_rating` | `REAL` | 防守方（CT）Rating | `opencli` |
| `side_diff` | `REAL` | 偏科指标 `t_rating - ct_rating` | 计算 |

### 9. `player_awards_and_splits` — 选手近 3 个月分层汇总（Top 5/10/20/30 + 稳定性 + 荣誉）
| 字段 | 类型 | 说明 | 来源 |
|---|---|---|---|
| `id` | `INTEGER PK` | 自增 | 系统 |
| `player_id` | `INTEGER FK` | 选手 | 系统聚合 |
| `window_days` | `INTEGER` | 默认 `90` | 系统 |
| `split_key` | `TEXT` | 如 `all`、`vs_top5`、`vs_top10`、`vs_top20`、`lan`、`online`、`group`、`playoffs` | 系统聚合 |
| `maps_played` | `INTEGER` | 样本图数 | 系统聚合 |
| `avg_rating` | `REAL` | 均值 Rating | 系统聚合 |
| `avg_adr` | `REAL` | 均值 ADR | 系统聚合 |
| `avg_kast` | `REAL` | 均值 KAST | 系统聚合 |
| `pct_maps_gt_1_00` | `REAL` | Rating `>= 1.00` 地图占比（稳定性） | 系统聚合 |
| `pct_maps_gt_1_15` | `REAL` | Rating `>= 1.15` 爆发地图占比 | 系统聚合 |
| `mvp_count` | `INTEGER` | 期间 MVP 次数 | `hltv.py` / `lp` |
| `evp_count` | `INTEGER` | 期间 EVP 次数 | `hltv.py` / `lp` |
| `updated_at` | `TEXT` | 更新时间 | 系统 |

### 10. `market_snapshots` & `intel_events` — 盘口回测与软情报
**`market_snapshots`**（Polymarket 赛前/局间快照）：
- `snapshot_id`, `market_id`, `event_slug`, `match_id`（关联 `matches`）, `captured_at`, `phase`（`pre_match` / `after_veto` / `live_map1` / `intermission`）
- `outcome_name`, `best_bid`, `best_ask`, `bid_size`, `ask_size`, `spread`, `volume_24h`, `liquidity`, `fee_type`, `final_resolved_price`（`0` / `1` / `fair`）

**`intel_events`**（软情报时间戳，用于检验爆冷/场外影响）：
- `id`, `entity_type`（`team`/`player`/`event`）, `entity_id`, `category`（`standin`/`bench`/`transfer`/`illness`/`visa`/`travel`/`ruling`）, `source_tier`（`1`/`2`/`3`）, `published_at`, `headline`, `source_url`

---

## 三、推荐索引与容量估算（90 天 × ~95 队）

- **关键索引**：
  - `matches(played_at, event_id)`、`matches(team1_id, team2_id)`
  - `player_map_stats(player_id, opponent_vrs_tier)`、`player_map_stats(player_id, opponent_id)`
  - `market_snapshots(match_id, phase, captured_at)`
- **估算体量**：
  - 95 支队 × 近 90 天 ≈ `800~1,200` 场比赛、`2,000~3,000` 张图、`2~3 万` 行选手单图记录 → **SQLite 单文件约 `15~30 MB`**（含盘口快照也不会超过 `100 MB`）。

---

## 四、务实采集节奏

1. **每天 1 次（轻量）**：`hltv.py` 同步 `ranking`、`events`、`results`、各队 `vrs_rank`（刷新 `teams` + `matches` + `match_maps` 基础表）。
2. **赛前 / 重点大赛（深度）**：`opencli` 只对 **即将开赛的 S 级 / Top 10 ≥ 5 队比赛** 补齐 `team_map_pool`、`T/CT 分边`、`Opening/残局/多杀` 和 `forum` 情报。
3. **赛前出图后 + 局间**：自动抓 `market_snapshots`（没有这一步，就无法验证爆冷因子是否真跑赢盘口）。
