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
