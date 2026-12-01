# 温室补光光照分箱

竹丘育苗场补光试验区的纯后端工作流。现场光照长尾导致等宽档大量空置。用历史采样拟合分档，再对当班采样检验占用率。向补光试验交接可复用边界和越界清单。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18236/healthz
curl --fail http://127.0.0.1:18236/api/workflow
```

直接访问 API 使用端口 19236，通过网关使用 18236，PostgreSQL 映射至 17736。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `bench-lux-f12.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-sky-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/lux-bursts` 定位 `bench-lux-f12.csv`。自有批次通过 `POST /api/lux-bursts` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/lux-bursts/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 经验分位点离散化 指标 `min_bin_share`。门槛为 ≥ 0.05，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

## 早晚班对比

同一套档表可比较早班与晚班。早班训练样本拟合档界，晚班留出样本只保留旧档笔数，因此新档界可能切穿某个旧档。

1. 审核员用 `POST /api/band-tables` 登记可复用档表：`name`、`boundaries`（旧档界，严格递增），可带已批准早班运行的 `source_run_id` 以核对档界。
2. 分析员用 `POST /api/comparisons` 提交 `name`、`table_id`、`training_dataset_id`（早班样本）、可选 `parameters.bins`，以及 `booked.old_bin_counts`（晚班留出样本在各旧档的笔数）。重复请求复用 `Idempotency-Key`。
3. 只有每个新档在两班都达标（占比 ≥ 0.05）才签发交接单。旧档跨界时，按所有可能拆法取最坏情况：某新档可能分不到任何留出读数，则其晚班占比下限为 0，不签发。`GET /api/comparisons/{id}/handoff` 可回读各新档的占比范围 `late_ranges`（`min_count`/`max_count`/`min_share`/`max_share`）。
4. 晚班每补传一条原读数到 `POST /api/comparisons/{id}/readings`，对应旧档的 `outstanding` 就扣一笔，各档占比范围随之收窄。同一 `id` 重试只存一次，不会重复抵扣；同一 `id` 改值返回 `reading_conflict`。
5. 晚到记录若使任一旧档超出留出笔数（`received > booked`），已签交接单仍可经 `GET /api/comparisons/{id}/handoff` 查阅，但档表转为 `suspended`，`POST /api/comparisons` 在恢复前返回 `table_suspended`。
6. 整班留出读数补齐后（每个旧档 `received ≥ booked`），审核员用 `POST /api/comparisons/{id}/verify` 对全量读数复验；复验达标才把档表恢复为 `active`，否则保持 `suspended`。

登录请求样例

```bash
curl --fail http://127.0.0.1:18236/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-sky-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `light_umol` | 0–2700 |
| `shade_pct` | 0–100 |

调优字段为 `bins`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
