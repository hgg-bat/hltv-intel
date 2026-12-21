# 浏览器回退与页面字段

当 `scripts/hltv.py` 返回 `verification_required`，或目标只存在于 JavaScript 渲染后的页面时，用可用的浏览器工具打开 HLTV.ORG。下表的字段于 2026-12-21 在当前 HLTV 页面核对过，站点改版后应以页面可访问文本为准。

## 读取顺序

1. 打开目标页，等待标题不再是 “Just a moment…” 或“正在进行安全验证”。
2. 先用浏览器的可访问性文本确认页面已经显示目标数据。RSS 在浏览器中会显示为 XML 文本，仍可按 `<item>` 读取。
3. 需要逐项结构化读取时，对已加载页面用只读 DOM 查询。下列选择器可作为起点。
4. 若出现要求用户点击的验证，把控制权交给用户完成；验证通过后重新读取当前页。退出状态 `3` 和验证页都不代表“没有数据”。

## 先让脚本自动换指纹

同一命令失败后不要立即原样重跑多次。脚本现在会轮换 Chromium 指纹并短暂退避，先保留原命令运行一次，观察是否自动恢复。需要确认它是否经历验证时，在 PowerShell 中设置 `$env:HLTV_DEBUG = "1"`；标准错误里的 `challenge with …; retrying as …` 表示已切换指纹，`request succeeded with impersonation profile …` 表示该指纹恢复成功。`--attempts N` 调整最多尝试数，`--profiles a,b,c` 只用于指定排障顺序；这两个选项放在 `match`、`team` 等子命令之前。

自动轮换只改变公开页面的网络指纹与短退避，不攻击验证、不复用别人的 Cookie。多个指纹均被拦截时再进入下面的浏览器流程，并避免在短时间内连续请求页面。

RSS 新闻地址是 `https://www.hltv.org/rss/news`。其他常见地址：

| 信息 | 页面 |
|---|---|
| 直播与未来比赛 | `https://www.hltv.org/matches` |
| 已结束比赛 | `https://www.hltv.org/results` |
| 世界战队排名 | `https://www.hltv.org/ranking/teams` |
| 进行中与未来赛事 | `https://www.hltv.org/events` |
| 搜索 | `https://www.hltv.org/search?query=关键词` |

## 页面选择器

### 比赛列表

每个条目是 `.match-wrapper[data-match-id]`。`data-team1`、`data-team2`、`data-event-id`、`data-event-headline` 给出队伍 ID、赛事 ID 与名称。直播条目的 `live="true"`，当前地图比分与已赢地图数在 `.match-team-score`；未来比赛时间在 `.match-time[data-unix]` 或最近祖先的 `data-zonedgrouping-entry-unix`，值为 Unix 毫秒。

### 赛果

每个条目是 `.result-con`。队伍名取 `.team`，胜者同时带 `.team-won`；总比分在 `.result-score`，赛事名在 `.event-name`，`bo3` 或地图短名在 `.map-text`，比赛链接是内部 `a[href^='/matches/']`，Unix 毫秒在条目的 `data-zonedgrouping-entry-unix`。

### 世界排名

每条是 `.ranked-team`。名次在 `.position`，队名在 `.teamLine .name`，积分在 `.points`，升降在 `.change`。阵容链接为 `.lineup-con a.pointer[href^='/player/']`，队伍资料链接为 `a.moreLink[href^='/team/']`。当前页可能同时含世界与其他排名区块，默认取页面靠前的世界榜；若任务针对区域榜，确认所选区块标题或 URL 后再截取。

### 赛事

进行中的赛事是 `a.ongoing-event[href^='/events/']`，名称在 `.event-name-small .text-ellipsis`。未来赛事是 `a.big-event[href^='/events/']`，名称为 `.big-event-name`，地点为 `.big-event-location`；`.additional-info .col-value` 的前三项依次是日期、奖金或赛事类型、队伍数。日期节点带 `data-unix`，起止时间取其中最小和最大值。

### 新闻正文

文章根节点是 `article.newsitem`。标题为 `h1.headline`，作者为 `.authorName`，时间为 `.article-info .date[data-unix]`，导语为 `p.headertext`，正文段落为 `.newstext-con p.news-block`。页面中的推荐阅读、广告和工具浮层不属于正文。

### 比赛详情

根节点 `.match-page`。`.teamsBox .team` 给双方名称、队伍链接和大比分；`.timeAndEvent .event a` 给赛事；`.timeAndEvent .time[data-unix]` 给时间；`.timeAndEvent .countdown` 给 “Match over” 等状态。每张已进行地图是 `.mapholder .results.played`，地图名在 `.mapname`，队伍与地图比分在 `.results-teamname`、`.results-team-score`，半场比分在 `.results-center-half-score`。

默认选手总计表是 `#all-content table.totalstats`。每个表头 `.teamName` 对应一队；选手行中 `.player-nick` 为昵称，`.kd.traditional-data`、`.roundSwing`、`.adr.traditional-data`、`.kast.traditional-data`、`.rating` 分别为 K-D、回合金钱影响、ADR、KAST 与 Rating 3.0。带 `eco-adjusted-data` 或 `hidden` 的单元格是备选视图，不应与默认值混用。

### 战队与选手资料

战队页由 `h1.profile-team-name` 取队名，`.team-country` 取国家/地区；`.profile-team-stat` 是页面卡片所列排名和其他资料；`.bodyshot-team a[href^='/player/']` 是当前阵容，角色文字在 `.role-pill[title]`。

选手页由 `.playerNickname`、`.playerRealname` 取昵称和真名；`.playerTeam a[href^='/team/']` 取当前队伍，`.playerAge` 取年龄与生日，`.player-stat` 取当前展示的表现卡片。`.playerProfile img.flag` 的第一个国旗用于国家/地区。搜索结果的 `data-result-type="TEAM"` 与 `"PLAYER"` 可用来挑选正确候选。

旧 `/stats/*` 页面会额外触发验证。选手表现排行优先用脚本的 `stats` 命令：它读取 Player explorer 使用的 `/players/explore/list` 片段，不经过受严格验证的 `/stats/*` 路径，返回所选时间窗内达到最低地图数的 Rating 3.0、地图数、近期胜负、FACEIT ELO、状态、战队、年龄和国家／地区。需要独立战队统计、地图统计或其他旧统计组件时，再使用验证通过后实际显示的表格，并把日期、筛选条件、地图、时间段和最低地图数一并记录；未显示这些筛选条件时不要给数字补上下文。

## 参考来源

- HLTV.ORG：<https://www.hltv.org/>
- HLTV News RSS：<https://www.hltv.org/rss/news>
