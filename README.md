# 榆径街养·无障碍通行设施联巡组包

榆径街养六人组从市民反馈和日巡表接收路缘坡口、盲道接点、过街按钮复核。纸表按报单时间堆叠会造成重复折返、遗漏离群点、给受限点安排错误时段。系统把同一街区内可同时访问的候查点交给巡检员，并单列零散工单。

## 业务流程

1. 07:50 调度员汇总 yujing-curb-am.csv，保留街区、平面坐标和访问时段。
2. 08:00 导入晨班候查及历史参考点，检查重复编号和时间范围。
3. 08:10 启动半径 85 米的联巡计算。
4. 08:12 查看北苑 YM-01 和 YM-02 是否共享可进场时段。
5. 08:15 核对孤立点 YM-07 及仅晚间可查的 YM-05，保留单点任务。
6. 08:20 复核几何路程和预计到达分钟，签发 CSV 给两个巡检小组。

对同街区测点取 max(地面欧氏距离/步行邻域米数, 可访问窗口中点差/时间尺度)，按预计算距离执行 OPTICS 密度排序与定阈提簇。历史记录供聚类，只有候查记录进入派班。组包要求真实可访问窗口和逐点到达时间可行，按就近顺序估算步行距离和回站时间。不得把折线估算当成现场人行路线。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19546/healthz
```

示例配置启用模拟数据，适用于 localhost。API 文档位于
`http://127.0.0.1:19546/docs`。Python 必须为 **3.11.2**。
五个服务使用同一套 Compose，FastAPI 和计算 worker 共用 Python 镜像，
NGINX 提供本机 HTTP 入口，PostgreSQL 保存数据版本、计算和签审，Redis 提供 worker 唤醒与登录限流。

| 角色 | 演示账号 | 操作 |
|---|---|---|
| analyst | analyst@demo.local | 上传 CSV，提交异步计算 |
| reviewer | reviewer@demo.local | 查看审计，复核签发或退回 |
| viewer | viewer@demo.local | 查看数据、结果及签发清单 |

密码均为 `Yangfan-demo-2026`。通过 `POST /api/auth/login` 取得 JWT，
其余业务请求设置 `Authorization: Bearer <token>`。
`docker compose exec -T backend python -m scripts.seed_demo` 可重复初始化演示账号和快照。
独立部署时更新 `JWT_SECRET`、`DB_PASSWORD`，并将 `SEED_DEMO` 设为 `false`。

## 接口

| 流程 | 请求 |
|---|---|
| 读取字段与业务说明 | `GET /api/profile` |
| 读取样本版本和记录 | `GET /api/datasets`、`GET /api/datasets/{dataset_id}/rows` |
| 导入版本 | `POST /api/datasets`，请求体 UTF-8 CSV，头 `Content-Type: text/csv` 与 `X-Dataset-Name` |
| 提交计算 | `POST /api/runs`，JSON 为 `{"dataset_id":"…","options":{}}` |
| 轮询实算和查阅交接清单 | `GET /api/runs/{run_id}`、`GET /api/plans/{run_id}` |
| 查阅交界联巡单（可按片区过滤） | `GET /api/plans/{run_id}/joint-orders?district=北苑`（`district` 可传北苑或西苑） |
| 导出交界联巡单 CSV | `GET /api/plans/{run_id}/joint-orders/export`（需复核 approved） |
| 记录复核 | `POST /api/plans/{run_id}/review`，JSON 为 `{"decision":"approved","note":"已核对明细"}`，退回用 `returned` |
| 签出清单给班组（幂等） | `POST /api/plans/{run_id}/sign-out`，JSON 为 `{"note":"…"}`（reviewer，需先 approved）；`GET /api/plans/{run_id}/sign-off` 查询签出状态 |
| 导出已签发的工作清单 | `GET /api/plans/{run_id}/export` |

数据导入按内容哈希去重。CSV 须包含下列字段和唯一的 `case_id`。
`cohort` 接受 `history`（参考或训练）和 `candidate`（待计算）。

| 字段 | 类型 |
|---|---|
| `district` | category |
| `x_m` | number |
| `y_m` | number |
| `access_from_minute` | number |
| `access_until_minute` | number |
| `asset_kind` | category |

## 模型参数

- `radius_m` 步行邻域 40 至 200 米，默认 85
- `boundary_m` 交界跨片区联巡距离阈值 1 至 200 米，默认 25（覆盖“相距十几米”的交界点）

计算状态为 `queued`、`running`、`succeeded`、`failed`。
计算失败通过 run 的 `error` 返回，修正输入后可提交新 run。
种子由 `backend/src/business/demo.py` 生成，模型拟合与业务分流位于 `backend/src/business/`。
底层 API、存储和签审在 `backend/src/`，镜像启动与演示数据初始化位于 `backend/`。
本地开发可在 `backend/` 下安装 `requirements.txt`，设置 Compose 中的四个连接及认证变量并运行
`uvicorn src.main:app` 和 `python -m src.worker`。
业务层测试（含 1,500 点 6 秒性能与重试一致性）位于 `backend/tests/test_boundary_joint.py`，
在 `backend/` 下执行 `pytest` 即可，无需数据库。

## 路口交界联巡（北苑 / 西苑）

榆径街路口被北苑、西苑两个片区分界。原有 OPTICS 按片区分别聚类，分界线两侧
即使只有十几米、可查时段重合、能一趟走完，也会被拆给两个班组。`business/boundary.py`
在片区聚类之外增加一道交界判定：

1. 只取 `cohort=candidate` 的候查点；用空间网格枚举**跨片区**且地面距离
   ≤ `boundary_m`（默认 25 米）的近邻对；
2. 以确定性的“最近跨区可行配对”为种子，要求公共可查时段 ≥ 15 分钟且
   `walking.route` 逐点到达/查验可行，再向相邻交界点有界扩展（每张单至多 4 点），
   成员互斥、不重复派班；
3. 只合交界处能同行的点，**不做整片合派**——整片合派虽少派一组，却会把北侧
   点拖晚；其余点仍走原密度聚类/单点流程并按各自可查时段到场；
4. 每张联巡单生成稳定包号 `LJ-01`、内容指纹 `joint_key`，并写清
   `host_district`（主办片区，取最早可进场点所属片区）、`executor`
   （主办片区固定巡检班组，如“北苑巡检一班 / BY-YJ-TEAM-1”）、
   `assist_district` 与 `assist_mode`（协办片区班组负责其侧点位按时到场、
   现场复核、异常回填与签认）。
5. `GET /api/plans/{run_id}` 的 `joint_orders` 与每个联巡成员 item 都携带
   主办/协办/执行人字段；`GET /api/plans/{run_id}/joint-orders?district=北苑|西苑`
   让两个片区都能查到同一趟由谁执行。

**一致性与签出保护**：包号、`joint_key` 与主办片区只由输入行和确定排序决定，
同一数据集重复计算、worker 租约失败重试或修正后重跑都得到相同结果与清单校验和
（`manifest_checksum`）。run 结果一经写入不可变；review 与 sign-out 均按
`run_id` 幂等落库（`signoffs` 表，并发签出靠主键 `ON CONFLICT DO NOTHING`
只产生一条）。两个班组同时提交不同片区划分只会产生各自独立的 run；先签出的
清单按 `run_id` 冻结，后续重跑生成新 run，不能顶掉已签出内容，导出 CSV 字节
保持一致。`backend/src/business/boundary_demo.py` 提供北苑/西苑 4+4 路口快照
（含唯一跨区近对 `YJ-BY-02`↔`YJ-XY-02`）及西移交界线的对照划分，种子会额外
导入数据集 `yujing-junction-beiyuan-xiyuan.csv`。

停止栈用 `docker compose down`。项目采用 [MIT](LICENSE)。
