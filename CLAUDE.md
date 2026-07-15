# CLAUDE.md - Douyin Influencer Data API

本文是项目维护说明，面向接手维护的工程师或自动化 coding agent。仓库首页与快速开始见 [README.md](README.md)；调用方接口文档见 [docs/chanmama-api.md](docs/chanmama-api.md)、[docs/sales-summary-api.md](docs/sales-summary-api.md)、[docs/douyin-profile-search-api.md](docs/douyin-profile-search-api.md)，Docker 运维说明见 [README_DOCKER.md](README_DOCKER.md)。

## 项目概述

`douyin-influencer-data-api` 是开发部局域网内的抖音达人数据查询服务。调用方输入抖音号、主页 URL、短链、昵称或搜索词，服务自动使用蝉妈妈付费账号查询达人数据，按自然日缓存和归档，并通过 JSON API 返回。独立的抖音平台搜索能力可用于二级验证。

为兼容现有部署，Compose 项目名、默认数据库名、Celery app 名及浏览器镜像标签仍保留内部标识 `shuju2`。

当前版本特性：

- FastAPI + Celery + Redis + PostgreSQL + Docker Compose。
- 三类查询入口：ID 精确查询、昵称查询、混合查询。
- 混合查询默认推荐给外部项目使用。
- 轻量销量接口只做实时 ID 严格查询，不入库、不缓存、不走 Celery。
- 抖音平台搜索接口是独立降级能力，由调用方在蝉妈妈未命中后自行调用。
- `PXJ.666888`、`@PXJ.666888`、`renyixu1989`、纯数字、抖音主页 URL、短链都会优先按 ID 查。
- 昵称不明确时返回前 5 个候选，调用方确认后继续采集。
- 候选确认是幂等的：重复确认同一个候选会返回当前任务或最终结果，不再报 `query_not_confirmable`。
- 蝉妈妈主链路使用前端 API token；Playwright 只作为可选兜底。
- 抖音搜索走独立 `browser` 容器、持久 `browser_profile`、noVNC 人工登录态。
- 采集最近 30 天数据，结束日期为昨天。
- `data.sections` 覆盖基础、直播、视频、带货、粉丝、投放、诊断等详情页 Tab。
- 同一达人同一自然日优先使用缓存，避免重复访问蝉妈妈。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 语言 | Python 3.11+，容器使用 Python 3.12 |
| Web | FastAPI / Uvicorn |
| 任务 | Celery，Redis broker/result backend，`chanmama` / `douyin` 队列单并发 |
| 数据库 | PostgreSQL 16，SQLAlchemy 2.0 async，asyncpg |
| 迁移 | Alembic |
| HTTP | httpx |
| 浏览器 | Playwright；抖音使用 CDP browser 容器，蝉妈妈兜底默认关闭 |
| 配置 | pydantic-settings |
| 日志 | structlog |
| 容器 | Docker Compose |

## 运行架构

```text
调用方/验证台
  -> FastAPI api (:8000)
    -> 蝉妈妈查询入口
      -> 输入归一化、查 alias / lookup / snapshot 缓存
      -> 缓存命中直接返回
      -> 未命中投递 chanmama 队列
      -> Redis broker / scrape lock
      -> Celery worker (chanmama, solo, concurrency=1)
        -> ChanmamaScraper
          -> 读取 token / 自动登录 / 刷新 token
          -> 搜索候选 / 确认候选 / 详情接口采集
          -> 写 snapshots / profiles / lookups / attempts / tasks
    -> 抖音平台搜索入口
      -> 写 douyin_profile_search_tasks
      -> 投递 douyin 队列
      -> Celery douyin-worker (solo, concurrency=1)
        -> Redis browser lock
        -> 连接 browser 容器 CDP
        -> 抖音用户搜索 / 提取第一位可见用户 / 返回 verification
```

Docker Compose 服务：

| 服务 | 说明 |
| --- | --- |
| `api` | FastAPI、验证台、OpenAPI。 |
| `worker` | 蝉妈妈 Celery 采集任务，消费 `chanmama` 队列，单并发。 |
| `douyin-worker` | 抖音搜索 Celery 任务，消费 `douyin` 队列，单并发。 |
| `postgres` | 业务数据库。 |
| `redis` | Celery broker/result backend、采集锁、浏览器锁。 |
| `migrate` | 一次性执行 Alembic 迁移。 |
| `browser` | 抖音搜索浏览器容器，提供 CDP 和 noVNC，保存抖音登录态。 |

## 目录结构

```text
api/
  main.py              # FastAPI 路由、健康检查、验证台静态文件
  schemas.py           # 请求/响应 Pydantic schema
  static/              # 验证台 HTML/CSS/JS
config/
  settings.py          # .env 配置
models/                # SQLAlchemy ORM
services/
  douyin_profile_search_service.py
  douyin_id_normalizer.py
  influencer_service.py
tasks/
  celery_app.py
  douyin_search_tasks.py
  scrape_tasks.py
web/
  chanmama/scraper.py  # 蝉妈妈登录、搜索、采集、映射
  douyin/search_scraper.py  # 抖音平台搜索、第一位用户提取、严格校验
  browser_manager.py   # Playwright/CDP 浏览器生命周期和 Redis browser lock
scripts/
  docker-deploy.ps1
  docker-maintain.ps1
  chanmama_endpoint_catalog.py
docs/
  chanmama-api.md
  sales-summary-api.md
  douyin-profile-search-api.md
data/
  sessions/            # 蝉妈妈 token/client id
  screenshots/         # 验证码/调试截图
  debug/               # 调试样本
alembic/
  versions/
```

## API 入口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/` | 验证台页面。 |
| `GET` | `/health` | 健康检查。 |
| `GET` | `/health/douyin-browser` | 抖音搜索浏览器 CDP 健康检查。 |
| `POST` | `/api/v1/influencer-queries/resolve` | 混合查询，推荐默认入口。 |
| `POST` | `/api/v1/influencer-queries/by-id` | ID 精确查询，不降级昵称。 |
| `POST` | `/api/v1/influencer-queries/by-nickname` | 昵称/搜索词查询，可能返回候选。 |
| `POST` | `/api/v1/influencer-queries` | 旧兼容入口，等同 `/resolve`。 |
| `POST` | `/api/v1/influencer-sales-summary/by-id` | 同步轻量销量查询，只支持 ID 严格匹配，不入库。 |
| `POST` | `/api/v1/douyin-profile-search/by-id` | 抖音平台搜索降级验证，异步提交。 |
| `GET` | `/api/v1/influencer-queries/{query_id}` | 轮询任务状态和结果。 |
| `GET` | `/api/v1/douyin-profile-search/{query_id}` | 轮询抖音平台搜索降级结果。 |
| `POST` | `/api/v1/influencer-queries/{query_id}/confirm` | 确认候选，幂等。 |
| `GET` | `/api/v1/influencers/{douyin_id}/latest` | 只读最新资料，不触发采集。 |

## 查询模式

### resolve

外部项目不确定输入类型时使用。

规则：

- 输入像 ID：先按 ID 查。
- ID 命中：直接采集或返回缓存。
- ID 未命中：降级为昵称搜索。
- 输入不像 ID：直接按昵称搜索。

ID-like 包括：

- 纯数字：`123456789`
- 长字母数字：`renyixu1989`
- 自定义短号：`PXJ.666888`、`hello-world`、`abc_123`
- 带 `@` 的 ID：`@PXJ.666888`
- 抖音主页 URL
- `v.douyin.com` 短链

### by-id

严格 ID 查询。查不到就返回 `not_found`，不返回候选。

### by-nickname

按昵称或搜索词查。第一名满足自动命中规则时直接采集，否则返回 `needs_confirmation` 和 `candidates`。

自动命中规则：

- 候选的 `canonical_douyin_id` 与输入忽略大小写完全一致。
- 或第一名分数 `>= CANDIDATE_AUTO_MIN_SCORE` 且领先第二名 `>= CANDIDATE_AUTO_MARGIN`。
- 或候选昵称与输入完全一致。

## 候选确认

`needs_confirmation` 返回后，调用：

```http
POST /api/v1/influencer-queries/{query_id}/confirm
```

请求：

```json
{
  "candidate_id": "蝉妈妈 author_id"
}
```

确认行为：

- 第一次确认：任务状态改为 `pending`，投递 Celery。
- 重复确认同一个候选：直接返回当前任务状态或最终结果。
- 已经成功/partial 后重复确认：返回已有数据。
- 确认不同候选：返回 `409 different_candidate_already_selected`。
- 跨天确认：返回 `409 confirmation_expired`。

## 轻量销量接口

`POST /api/v1/influencer-sales-summary/by-id` 用于只取少量字段：

- `canonical_douyin_id`
- `douyin_id`
- `nickname`
- `fans_count`
- `sales_volume_text`
- `request_window`

约束：

- 只支持 ID 严格匹配。
- 不支持昵称搜索。
- 不返回候选。
- 不创建 query task。
- 不写 lookup、snapshot、profile、attempt。
- 不走 Celery。
- 每次请求都实时访问蝉妈妈。

`sales_volume_text` 必须取真实区间字段 `total_volume_text`，并把 `~` 统一成 `-`。不要使用 `total_volume_text_cmm_ind`，它是蝉妈妈平台指数，不是用户要的真实销量区间。

## 抖音搜索降级接口

`POST /api/v1/douyin-profile-search/by-id` 是独立抖音搜索接口。调用方可以在蝉妈妈全量或轻量接口未命中后自行调用它做二级验证；原蝉妈妈接口内部不自动串联该降级逻辑。该接口走容器化登录态浏览器访问抖音平台搜索，只验证账号存在性和基础资料，不返回销量或带货数据。

状态：

- `succeeded`：已拿到抖音用户搜索页第一位可见达人资料；是否严格匹配看 `data.verification`。
- `needs_confirmation`：兼容历史状态，当前 by-id 搜索不会因为第一位不匹配而返回该状态。
- `not_found`：抖音搜索无用户候选。
- `failed`：浏览器不可用、未登录、验证码、页面结构变化或超时。

选择策略固定为第一位可见用户结果；网络 JSON 候选只在页面 DOM 没提取到用户卡片时兜底。校验策略固定为严格大小写和符号完全一致：返回达人抖音号与输入值完全相同则 `verification.result=correct`，否则 `verification.result=error`。接口不因校验失败报错，会把第一位达人信息和校验结果一起返回，由调用方自行决定是否采信。

Docker Compose 包含 `browser` 和 `douyin-worker`。`browser` 默认使用本项目镜像 `shuju2-browser:latest`，可由已有 `shuju1-browser:latest` 通过 `docker tag shuju1-browser:latest shuju2-browser:latest` 复制得到。noVNC 默认入口为 `http://127.0.0.1:7901/vnc.html`，用于人工扫码登录抖音。`GET /health/douyin-browser` 只检查 CDP 可达，不代表平台已登录。

## 数据库模型

### influencer_profiles

达人最新档案。以 `canonical_douyin_id` 唯一，字段级合并更新，避免低质量 partial 覆盖已有好数据。`latest` 接口优先返回最近一次 snapshot 的完整 `data`。

### influencer_daily_snapshots

按 canonical 达人 + 自然日保存快照。核心字段：

- `canonical_douyin_id`
- `snapshot_date`
- `data`
- `raw_data`
- `completeness`
- `status`
- `query_count`

`data` 是整理后的结构，`raw_data` 保存按 endpoint 分组的上游原始响应。

### influencer_daily_lookup_results

按输入 alias + 自然日缓存结果。用于：

- 同一天同一输入快速返回。
- 缓存 `not_found`、`low_quality_partial`、`ambiguous`。
- 保存候选列表，避免同一天反复搜索。

### influencer_lookup_aliases

稳定 alias 到 canonical 的长期映射。确认昵称和 ID 命中后会写入。

### influencer_query_tasks

每次 API 调用审计和任务状态。字段包含：

- `status`
- `source`
- `input_mode`
- `resolved_as`
- `resolution_path`
- `candidates`
- `selected_candidate_id`
- `selection_mode`
- `snapshot_id`
- `lookup_result_id`
- `error_code`

### influencer_scrape_attempts

每次真实采集尝试日志，保存时长、状态、错误、`data`、`raw_data`。

## 数据结构

响应顶层保持兼容字段：

- `nickname`
- `avatar_url`
- `bio`
- `fans_count`
- `total_likes_received`
- `total_videos`
- `total_products`
- `total_gmv`
- `recent_videos`

新增结构：

```json
{
  "sections": {
    "basic": {},
    "live": {},
    "video": {},
    "commerce": {},
    "fans": {},
    "ad": {},
    "diagnosis": {}
  },
  "_meta": {
    "request_window": {
      "range_days": 30,
      "start_date": "2026-06-03",
      "end_date": "2026-07-02"
    },
    "schema_version": 2,
    "section_status": {}
  }
}
```

`section_status` 记录每个 Tab 的接口成功数、失败数、endpoint path 和错误原因。可选 section 失败不导致整个任务失败；基础详情失败才会使任务失败或 `not_found`。

## 登录态自维护

Token 文件：

```text
data/sessions/chanmama_api_token.json
data/sessions/chanmama_client_id.txt
```

行为：

- `/health` 只检查 token 文件状态，不主动登录。
- 采集时 token 缺失或过期会自动账号密码登录。
- 上游返回 401/403/登录过期时，清 token、重登、重试一次。
- 进程内登录锁避免并发任务同时刷新 token。

敏感信息只放 `.env`，不要写入文档、日志或提交记录。

## 缓存与归档规则

- 自然日按 Asia/Shanghai 计算。
- 同一达人同一天首次成功/partial 采集后写入 daily snapshot。
- 同一天再次查询优先返回 snapshot 或 lookup cache。
- 跨天重新采集并生成新 snapshot。
- 模糊昵称候选也按输入值缓存当天。
- `low_quality_partial` 当天缓存，避免反复访问蝉妈妈。
- `raw_data` 仅入库排查使用，API 默认只返回整理后的 `data`。

## 本地开发

准备 `.env`，至少包含：

```text
CHANMAMA_USERNAME=...
CHANMAMA_PASSWORD=...
```

安装依赖：

```powershell
git clone https://github.com/AKA-liang/douyin-influencer-data-api.git
cd douyin-influencer-data-api
pip install -e .
```

启动依赖：

```powershell
docker compose up -d postgres redis
alembic upgrade head
```

启动 API：

```powershell
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

启动 worker：

```powershell
celery -A tasks.celery_app worker -Q chanmama -P solo --concurrency=1 -l info
```

## Docker 部署

当前部署方式是 Windows 宿主机上的 Docker Compose 局域网部署。Compose 包含 `api`、`worker`、`douyin-worker`、`postgres`、`redis`、`migrate`、`browser` 7 个服务。

新机器首次部署前需要准备抖音浏览器镜像：

```powershell
docker build -f Dockerfile.browser -t shuju2-browser:latest .
```

如果已有旧项目镜像，也可以：

```powershell
docker tag shuju1-browser:latest shuju2-browser:latest
```

推荐使用脚本：

```powershell
.\scripts\docker-deploy.ps1
```

常用维护：

```powershell
.\scripts\docker-maintain.ps1 status
.\scripts\docker-maintain.ps1 logs api
.\scripts\docker-maintain.ps1 logs worker
.\scripts\docker-maintain.ps1 restart worker
.\scripts\docker-maintain.ps1 backup
```

`scripts/docker-maintain.ps1` 的服务参数只支持 `api`、`worker`、`postgres`、`redis`、`all`。维护 `browser` 或 `douyin-worker` 时使用原生 compose 命令：

```powershell
docker compose logs -f --tail=200 douyin-worker
docker compose logs -f --tail=200 browser
docker compose restart browser douyin-worker
```

## 配置项

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `CHANMAMA_USERNAME` | 空 | 蝉妈妈账号。 |
| `CHANMAMA_PASSWORD` | 空 | 蝉妈妈密码。 |
| `API_PORT` | `8000` | 宿主机暴露端口。 |
| `CANDIDATE_LIMIT` | 5 | 返回候选数量。 |
| `CANDIDATE_AUTO_MIN_SCORE` | 130 | 昵称自动命中最低分。 |
| `CANDIDATE_AUTO_MARGIN` | 50 | 第一名领先第二名最小分差。 |
| `CHANMAMA_SNAPSHOT_DAYS` | 30 | 采集最近天数。 |
| `CHANMAMA_PAGE_SIZE` | 50 | 列表分页大小。 |
| `CHANMAMA_MAX_PAGES` | 10 | 单列表最多页数。 |
| `TASK_TIMEOUT_MINUTES` | 10 | 任务超时分钟数。 |
| `BROWSER_USE_CDP` | true | Docker 默认连接 CDP browser 容器。 |
| `BROWSER_CDP_URL` | `http://browser:9222` | 容器内 CDP 地址。 |
| `BROWSER_IMAGE` | `shuju2-browser:latest` | `browser` 服务镜像，需预先构建或 tag。 |
| `BROWSER_NOVNC_PORT` | 7901 | noVNC 宿主机端口，只绑定 `127.0.0.1`。 |
| `BROWSER_FALLBACK_ENABLED` | false | 蝉妈妈 Playwright 兜底开关；不建议随意开启。 |

## 采集器维护

核心文件：`web/chanmama/scraper.py`。

采集步骤：

1. 搜索候选：`/v5/home/author/search`
2. 获取基础详情：`author/detail/info`
3. 并行/顺序采集详情页 Tab 相关 endpoint
4. 解密部分加密响应
5. 映射到 `data.sections`
6. 保存原始响应到 `raw_data.endpoints`

静态接口线索工具：

```powershell
python scripts\chanmama_endpoint_catalog.py
```

可用于检查前端包中暴露的 `author/detail/*` endpoint。不要把 token 或完整敏感响应样本写进文档。

## 验收清单

代码/导入：

```powershell
python -m compileall config models services tasks web api
node --check api\static\app.js
```

Docker：

```powershell
docker compose build api worker douyin-worker
docker compose up -d
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/health/douyin-browser
```

接口：

```powershell
curl -X POST http://127.0.0.1:8000/api/v1/influencer-queries/resolve `
  -H "Content-Type: application/json" `
  -d "{\"douyin_id\":\"PXJ.666888\"}"

curl -X POST http://127.0.0.1:8000/api/v1/douyin-profile-search/by-id `
  -H "Content-Type: application/json" `
  -d "{\"douyin_id\":\"Patient_N\"}"
```

重点场景：

- `PXJ.666888` 不应进入候选确认。
- `renyixu1989` 应优先按 ID 查。
- 明确昵称或模糊词可能返回 `needs_confirmation`。
- 重复确认同一个候选不应报错。
- 第二次查询同一达人应优先 `source=cache`。
- 验证台各 Tab 可以渲染 `sections` 数据。
- 抖音接口是独立调用；`status=succeeded` 后需要看 `data.verification.result` 判断抖音号是否严格匹配。

## 常见错误码

| 错误码 | 含义 | 处理 |
| --- | --- | --- |
| `login_failed` | 账号密码或登录流程失败 | 检查 `.env` 和账号状态。 |
| `captcha_required` | 触发验证码 | 人工处理蝉妈妈账号登录。 |
| `upstream_unreachable` | 上游接口不可达或返回异常 | 看 worker 日志，必要时刷新 token。 |
| `not_found` | 未找到达人 | ID 严格查询不会返回候选；混合查询会降级昵称。 |
| `extraction_failed` | 关键字段或详情解析失败 | 检查上游接口结构变化。 |
| `task_timeout` | 任务超时 | 检查 worker 和 Redis。 |
| `different_candidate_already_selected` | 已确认过另一个候选 | 重新发起查询。 |
| `confirmation_expired` | 候选跨天过期 | 重新查询。 |

## 代码约定

- 优先保持现有 FastAPI/Celery/SQLAlchemy async 模式。
- 不新增数据库字段时，优先把采集扩展放进 JSONB `data.sections`。
- 对上游可选接口失败要 partial 记录，不要让整个任务失败。
- 不在日志、文档、debug 文件里写账号密码、token、cookie。
- 改 API 响应字段时同步更新 `api/schemas.py` 和 `docs/chanmama-api.md`。
- 改采集字段时同步更新验证台和接口文档。
