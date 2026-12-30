# 路见方向工具

使用驱动程序的 Python 虚拟环境。当前由工具目录、DeepSeek 和 Anthropic 两种协议定义、返回结构校验和 driver 适配器共同实现。设计资料目录中的旧草稿不参与注册。查询可以做本机推理，不修改 SQLite，不调用外部模型。

## 对象与路况

segment_id 是兼容字段，与 direction_id 相等。两者按路名和行驶方向生成，不能使用原始路段主键。搜索“剑川路”会返回东向往贡山路和西向往昆阳路两个对象。同轮同向有效速度等权平均，只有一个速度就直接采用。缺测不借用反向速度或之前的观测。零速度有效。自动模式在全库最新观测过期时标明历史回放。

| 工具 | 主要参数 | 返回 |
|---|---|---|
| traffic_search_road_segments | road_name、可选 direction_hint | 方向 ID、名称、方向、模型状态 |
| traffic_get_segment_context | segment_id、view | 当前状态、北京时间、同向有效区段数，按视图包含六步预测和历史 |
| traffic_get_segment_history | segment_id、start_time、end_time | 带时区的左闭右开区间，最多31天，按五分钟聚合，可通过 next_end_time 向前翻页 |
| traffic_get_network_overview | road_name_filter、page_size、page_offset | 按方向返回，默认覆盖20个方向，检查 has_more 和 alert_minutes |
| traffic_get_direction_trends | day 可选今天、昨天、前天或 YYYY-MM-DD，limit 默认3 | 上海时间指定日期降速方向，首尾两组各取最多三轮且不重叠，各方向必须在两组内每轮都有有效速度。按速度下降绝对值降序，仅列下降项 |

缓行风险标记 slowdown_alert 是独立风险分类器的输出，不是概率。speed_kmh_display 按一位小数显示。status_zh 为中文判断。queried_at_beijing 与 target_at_beijing 是带时区的时间字段。模型不提供事故归因或导航。

## 使用

在项目根目录执行以下命令。

```powershell
$py = ".\驱动程序\.venv\Scripts\python.exe"
& $py -B 后端/tools/runtime.py --app-root "$PWD" --request 后端/tools/request.example.json
& $py -B 后端/tools/evaluate.py
& $py -B -m unittest discover -s 驱动程序/tests
```

启动实时采集后通过本机 8765 的 GET /api/tools 查看注册，POST /api/tools/call 提交 name 和 arguments。返回的方向ID适用于新版工具。兼容的 resolve_road、get_current_traffic、get_traffic_history、get_traffic_forecast、get_traffic_overview、resolve_road_identity 共用方向数据。直接访问 SQL 服务的原始 roads 和 observations 明细接口仍保留物理区段信息。

Agent 端口 8780 由 DeepSeek 自主决定是否调用工具、如何追问以及如何组织自然语言回复。先看本轮问题，再参考前文，地图为补充。traffic_rank_congestion 计算指定日期的相对拥堵排名。traffic_query_sql 可执行只读 SQLite 查询，优先使用 direction_speeds 视图。聊天和工具结果会发给配置的 DeepSeek 服务，产生相应调用费用。


## 交通工程资料检索

DeepSeek 按问题意图自主调用 traffic_search_guidance。资料保存在 agent设置/交通工程资料库 中。工具按中文词组和相邻字匹配，返回来源、链接、资料摘要及应用笔记，不生成回答。
