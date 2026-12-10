# 间岚会务·主题受众邀约编组

间岚的 5 人论坛筹备组汇总观众报名票与嘉宾可用日程，按目标覆盖挑圆桌邀约。撤回出场意向或独家排期后，相关人选会退出待邀组。

交接结果为含主题覆盖量、时段和授权修订的嘉宾邀约编组。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
python3 -m unittest
```

正常样例首条结果为 `SP-01`。异常样例命令报告结构化输入错误。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 08:30 收齐春季专题报名分布。
- 09:00 按午场主题筛出可参加的嘉宾。
- 09:20 核对方法与政策主题覆盖。
- 10:00 收到主讲人的取消许可。
- 10:10 从可用名单更换首位邀约。
- 10:15 用当前编组指纹确认一组邀约。

## 发布成效对照（晚班试排决定）

`app/effectiveness.py` 提供旧版/新版嘉宾名单的选用率对照，回答“今晚要不要用新版试排明早活动”。

口径：

- 分母是“查到人选的查询”次数；分子是已答复选用的**查询数**。同一次查询选了两位嘉宾，`effect_choices` 有两行但只计一次选用。
- 增减 = 新版选用率 − 旧版选用率，用未舍入比率计算后**一次性保留六位小数**（四舍五入）。先把两个比率各自舍入到六位再相减，会把 `1/1022 − 1/1023`（真值约 `0.000000956`）错写成 `0.000000`。
- 决定规则：新版严格高于旧版才 `trial`（试排）；持平或下降为 `stop`（停排）。试排一开排即占用一次场地费。
- 尚有未回话查询时，决定为 `provisional`，报告 `decision.flip` 给出每笔未回话查询答复选用/放弃后的投影，标明哪笔回话可能翻转决定；全部回话后决定转为 `final`。
- 每份报告在单个只读事务内聚合，次数、增减与决定来自同一快照；回复写入以 `(版本, 查询, 嘉宾)` 主键和幂等键去重，值班台重试两次不会重复计数。

复现交班场景（旧版 1023 次查询：1 次已确认选用、1021 次放弃、1 笔未回话；新版 1022 次：1 次选用、1021 次放弃）：

```sh
export CATALOG_DB=data/effectiveness.sqlite3
python3 -m app compare --seed-handover            # 初始对照：增减 +0.000001，临时决定 trial，flip_risk=true
python3 -m app effectiveness-seed                 # 等价的显式播种（幂等）
printf '%s' '{"version":"old","query_id":"old-open-0001","event":"selected","guests":["old-recommended-guest-pending-0001"]}' > /tmp/late.json
python3 -m app --role viewer --actor duty-desk effectiveness-reply /tmp/late.json --key late-old-0001
python3 -m app --role viewer --actor duty-desk effectiveness-reply /tmp/late.json --key late-old-0001   # 没收到确认的重试
python3 -m app compare                            # 旧版选用 2、新版 1，增减 -0.000977，最终决定 stop
python3 -m app.effectiveness                      # 不落盘的一体化场景演示（含三次重试）
python3 -m unittest tests.test_effectiveness_acceptance   # 17 项验收：口径、去重、倍乘不变、4×12 并发 p95≤120ms
```

HTTP 接口见 [HTTP 字段](docs/http.md) 的“发布成效对照”表。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19856，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  journal.py         幂等回执和审计事件
  effectiveness.py   发布成效对照：选用率六位增减、试排决定与未回话翻转投影
  comparison.py       effectiveness 的备用导入路径（同名转出）
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    coverage.py      查询和写入共用的业务规则
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询和上线操作 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
