# 反谱 · 社区室内植物交换标签误贴复核

五岔植物交换会在三个货架保管临时寄养的盆栽。半天里跨架换位多，旧纸标常按相似外观猜写，同一来源分出的盆容易有人只改一盆，原交换凭条也可能被拿错。底库登记捐带来源和实物，值班员核对当前标签与可见叶形，独立审核员确认全来源的更正单。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18639/health
docker compose down -v --remove-orphans
```

网关 18639，FastAPI 19639，PostgreSQL 18139。Python 3.11 加 scikit-learn，PostgreSQL 保存队列，Redis 维护心跳。HTTP 契约 `/openapi.json`。本机可在 `backend` 安装 requirements 配置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID`，运行 `uvicorn main:app` 与 `python -m core.queue_worker`。示例启用 `SEED_DEMO`，三账户 admin、operator、viewer，口令分别为 admin-wangxu-demo、operator-wangxu-demo、viewer-wangxu-demo。管理员录来源和核签，操作员录盆栽与实际可见叶形，viewer 读取校对结果。演示信息均为虚构。

1. 09:00 查来源 `ORG-MAPLE`，同卡压印有 `POT-A17` 与 `POT-A18` 两盆。
2. 09:15 发现 `TAG42-A` 和 `TAG42-B` 命名疑问，录当前值以及叶片比例、厚度和边缘变化。
3. 09:20 将两条报警分别送 QDA，查与来源卡类别 `fern` 一致的概率。
4. 09:35 值班员通过实物交换存根 `STUB-104` 与来源徽记 `DON-M04` 留证。
5. 09:45 添加当前来源每盆的完整更正行，不允许带入另外一张来源单。
6. 10:10 主管首签 `ACT-011`，旧标签、使用的分类证据和最新标签全部留档。

每类至少 8 条样本，对叶片比例、相对厚度和边缘起伏做标准化后训练正则化二次判别模型 QDA，`reg_param=.2`。输出含三类概率、参考计数和训练 SHA-256。签更正时，最高概率类别必须等于独立见证来源且概率至少 0.70。此工具只处理虚构植物寄存标识。状态及类型枚举见迁移 010/020、`domain/origins.py` 和 `domain/board.py`。许可证见 LICENSE。

## 交班参考套（每种叶形八份）

值班交班为 `fern`、`succulent`、`trailing` 三种叶形各固定一套 8 份参考样作为判形训练集（全套 24 份，满足 `shape_assessments.captures>=24`）。规则与接口见迁移 `040_handover.sql`、`domain/handover.py`、`domain/handover_routes.py`：

- `POST /shift-handovers`（同义别名 `POST /handovers`、`POST /shift-handover`）一次提交交班，可在同一事务内同时撤样：`withdraw`（样号列表，亦接受 `withdrawals`、`withdrawn_refs`、`retire` 等键）先落库，被撤样不再在库、不再入选；`picks` 为 `{"fern":[8 样号], "succulent":[...], "trailing":[...]}`（亦接受 `selections` 映射或扁平 `samples`/`refs` 列表，按样号所属叶形归类）。不带 `picks` 时服务端在“已封样必带”约束下自动配套：按三项读数 `leaflet_ratio`、`thickness`、`edge_variation` 的原始欧氏直线距离，对每种叶形枚举（候选过多时退化为确定性贪心加交换优化）使每份在库样到最近同类入选样距离的 `(全形平均, 最远)` 最优八份。
- 封样：`POST /shape-references/{ref}/seal` 与 `/unseal`，或 `PATCH/PUT /shape-references/{ref}` 提交 `{"sealed": true|false}`；交班体也可用 `seal` 列表当场封样。自动配套强制保留全部未撤封样；显式交套漏带封样返回 409，每套必须恰为 8 个同形、不重复且未撤样号，否则 422/409。
- 撤样：`POST /shape-references/{ref}/withdraw`（别名 `/retire`，或 `DELETE /shape-references/{ref}`）。若撤的是当前在用套成员，`GET /shift-handovers/status`（别名 `/handovers/status`、`/shift-handover/status`、`/handover/status`、`.../intake`、`.../state`）返回 `paused` 且 `intake_open=false`；此时 `POST /alerts/{code}/compare` 返回 409、暂停接单。提交一套配齐的新交班后状态自动回到 `open`。
- 报告：`GET /shift-handovers/current`、`GET /shift-handovers/{code}`、`GET /shift-handovers`（均有 `/handovers` 别名）。每份报告逐形列出 8 个入选样号，并给出每份在库样到最近同类入选样的距离明细、该形平均/最远距离，以及全库 `average_distance` 与 `max_distance`（响应同时提供 `average`、`max` 等别名键、`sample_hash` 与 `intake_status`）。距离快照持久化在 `handover_coverage`，历史交班的平均/最远不随后续撤样改写。
- 原套归属：compare 入队时把当前套号写入作业载荷，评估结果落 `shape_assessments.handover_code`；即使 worker 在晚一次交班之后才执行，已接判形仍用接单时原套的 24 份训练，`captures=24` 且 `sample_hash` 与该交班套一致，晚到的判形记录同样归原套。从未执行过交班时保持旧行为：使用全部在库参考样（示例为每形 20 份、共 60 份）。
- 权限：读取类接口任意已登录角色；交班、封样、撤样与发起比对需 `operator` 或 `admin`；viewer 只读。
