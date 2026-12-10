# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |
| GET | /v1/effectiveness（别名 /v1/comparison、/v1/effectiveness/comparison、/v1/release-comparison） | 发布成效对照：新旧名单的查到人选查询数、去重选用查询数、六位小数增减与试排决定 |
| POST | /v1/effectiveness/reply（别名 /v1/comparison/reply、/v1/effectiveness/replies） | 送达查询回话：`version`（old/new 或 previous/current）、`query_id`、`event`（selected/abandoned）、可选 `guests`/`guest_id`；同一查询选多位嘉宾只计一次，同键重试读回原回执 |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 发布成效对照字段

`GET /v1/effectiveness` 返回 `versions`（按旧版→新版排序）以及顶层 `old`/`new`、`comparison`、`decision`：

- 每个版本：`queries_found`（查到人选的查询数，分母）、`selected_queries`（已答复选用的去重查询数，分子）、`abandoned_queries`、`open_queries`（未回话）、`selected_guest_choices`（嘉宾选择条数，同查询多嘉宾会大于 `selected_queries`）、`selection_rate` 与 `selection_rate_text`（六位）。
- `comparison.delta_text` / 顶层 `delta_text`：新版相对旧版的选用率增减，由未舍入比率之差一次性保留六位小数；数值字段 `delta` 为同值浮点。
- `decision.action`：按“严格提高才试排，持平或下降停排”得出的 `trial`/`stop`；有未回话查询时 `decision.state="provisional"`，`decision.flip.pending_replies` 给出每笔未回话查询若选用/放弃的投影与 `would_flip`；回话齐后 `state="final"`。
- 报告在单个只读事务内生成，同一响应内的次数、增减与决定必然来自同一时刻快照。
