# wangxu-0002 廊瓦 · 骑楼滴水瓦落点复样

西关街廊维护所的 7 人养护班在修补骑楼檐段前，要选新瓦形和铺设角度。以往师傅拍下雨槽标尺，把试验值转抄到纸卡，再拿卷尺去现场。不同瓦版的试验页容易混用，旧值难以追溯，现场雨量不一致的读数也可能漏进签字单。

雨槽人员录入瓦版、CSV 来源和台架滴点。服务按瓦版拟合落点并记录试验范围和留出误差。街面人员带着保护线要求复测，养护班长签发到施工队的安装记录。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://127.0.0.1:18421/health
curl -fsS http://127.0.0.1:18421/openapi.json
```

网关在 `127.0.0.1:18421`，FastAPI 在 `127.0.0.1:19421`，数据库映射于 `127.0.0.1:17921`。Nginx 转发 HTTP，FastAPI 处理动作，worker 执行拟合，PostgreSQL 保存样本、任务和签单，Redis 保存 worker 心跳。数据库与 Redis 各有持久卷。

`.env.example` 中的 `GATEWAY_PORT`、`BACKEND_PORT`、`DB_PORT` 可改宿主机端口。`DB_PASSWORD` 和 `JWT_SECRET` 用于本地演示，`SEED_DEMO` 控制启动 seed。`DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD` 可覆盖首次建号密码。停止服务可运行 `docker compose down`。

修改源码后可运行 `docker compose up -d --build --wait backend worker gateway` 重建三个应用服务。Python 3.11 依赖见 `backend/requirements.txt`，DDL 位于 `backend/migrations/`，领域路由、存储规则及模型在 `backend/domain/`，JWT、审计和任务队列在 `backend/core/`。项目采用 MIT 许可。

## 演示账号

| 账号 | 本地密码 | 角色动作 |
|---|---|---|
| `operator` | `operator-wangxu-demo` | 登瓦、记台架数据、提交拟合、录街测 |
| `admin` | `admin-wangxu-demo` | 操作员动作、独立签发、查看审计 |
| `viewer` | `viewer-wangxu-demo` | 查瓦版、拟合、安装单和任务 |

```sh
curl -fsS -X POST http://127.0.0.1:18421/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"operator","password":"operator-wangxu-demo"}'
```

业务请求携带 `Authorization: Bearer <access_token>`。角色枚举由 `001_core.sql`、`core/access.py` 和领域路由共同约束。唇形枚举见 `contracts.py` 与 `010_rain_rig.sql`，试样状态见 `030_arcade_fitting.sql`、`fitting.py` 与 `field_checks.py`。

## 一班六步

1. 08:20 在 `GET /tiles` 核对 `WK-21` 一版与 `WK-25` 二版，共 60 条雨槽读数。
2. 08:50 查 `GET /tiles/{id}/rain-trials`，确认 `wk-1-tray-feb05.csv` 为 `WK-21` 留出日记录。
3. 09:10 向 `POST /tiles/{id}/calibrations` 提交拟合，在 `GET /jobs/{id}` 查结果。
4. 10:20 给恩宁路 29 号南跨 `ENNING-29B` 提交 26°、90 mm/h、2 m/s 的试摆。保护边界距墙 930 mm，超线结果留档并转复样。
5. 14:15 录入低雨强候选的现场票。雨强与风速需落在复测容差内。试摆第二版落点 951 mm 时仍要复样，第三版可录 802 mm 与 825 mm 两张现场票。
6. 16:00 由班长调用 `POST /fittings/{id}/sign` 认证第三版。施工队在 `GET /fittings/{id}` 查看摆角、模型估计、现场票和签名。

## 拟合口径

Worker 用坡度、雨强、横风、坡度与雨强的乘积拟合滴水距瓦唇的水平距离。模型为标准化岭回归，正则系数 0.75。最后一个台架自然日整组留出，训练样本只来自更早的台架日。模型保留标准化参数、系数、截距、输入范围和留出绝对误差。

现场估计将瓦唇投影和预测距离相加，再加留出绝对误差的经验 P90 作为选样裕度。瓦版数据太少、留出日工况超出训练范围或者候选角度需外推时，服务会拒绝计算。超保护边界的候选留档为复样。签发须有两组符合计划雨强和横风容差的现场票，且测量录入人和签发人不同。模拟数据用固定公式和确定性偏差生成，模型和现场票用于演练业务顺序。
