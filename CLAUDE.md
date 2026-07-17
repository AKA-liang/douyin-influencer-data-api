# CLAUDE.md - 严格 ID 与轻量销量服务

## 项目边界

运行时只保留两项业务能力：

1. `POST /api/v1/strict-profile-search/by-id` 与 `GET /api/v1/strict-profile-search/{query_id}`，共同组成异步严格 ID 查询。
2. `POST /api/v1/influencer-sales-summary/by-id`，同步返回严格校验后的基础资料和销量区间。

首页、静态资源、`/health`、`/health/douyin-browser`、`/docs` 与 `/openapi.json` 是运维面，不计入业务接口。不要重新暴露混合查询、普通 ID、昵称、候选确认、独立抖音搜索、缓存快照、最新资料或全量数据 Tab。

## 身份校验不变量

- 输入支持抖音号、数字短号、`sec_uid`、主页 URL 和短链；先通过现有 ID 规范化逻辑解析。
- 蝉妈妈搜索候选必须与目标 ID 严格匹配，候选详情返回后必须再次严格匹配。
- 严格链中，蝉妈妈未命中或详情串号才进入抖音严格兜底；抖音最终仍不一致时返回 `not_found`。
- 轻量销量中，详情二次校验失败就返回 `not_found`，且不得发起销量请求。
- 不能把昵称相同、搜索排名第一或上游回显的输入值当作身份校验证据。
- 响应中的 `douyin_id`、昵称、粉丝数和销量必须来自同一份已经验证的详情。

修改采集器或解析器时，优先维护这些不变量和两个接口既有响应结构。

## 运行架构

```text
严格 ID POST -> PostgreSQL 任务 -> Redis douyin 队列 -> douyin-worker
                                                   -> 蝉妈妈严格首查
                                                   -> 抖音 Chromium/CDP 兜底

轻量销量 POST -> API 进程 -> 蝉妈妈候选/详情双校验 -> 销量统计
```

Docker Compose 只有：

- `api`
- `postgres`
- `redis`
- `migrate`
- `browser`
- `douyin-worker`

不要恢复旧 `worker` 或 `chanmama` 队列。严格任务注册在保留的 Celery 应用中并由 `douyin-worker` 消费；轻量销量是同步路径，不走 Celery。

## 代码地图

| 位置 | 职责 |
| --- | --- |
| `api/main.py` | 两项业务路由、静态首页和健康检查 |
| `api/schemas.py` | 保留接口的请求/响应 schema |
| `tasks/douyin_search_tasks.py` | 严格串联 Celery 任务 |
| `tasks/celery_app.py` | 仅注册保留任务及 `douyin` 队列 |
| `services/douyin_profile_search_service.py` | 严格任务持久化与读取 |
| `models/douyin_profile_search_task.py` | 唯一运行时业务 ORM 模型 |
| `web/chanmama/scraper.py` | 认证、搜索、详情、身份校验与销量统计 |
| `web/douyin/search_scraper.py` | DOM/网络候选提取、验证码、登录态与严格匹配 |
| `api/static/` | 严格 ID/轻量销量双模式验证台 |

旧 `influencer_service.py`、`scrape_tasks.py`、旧 influencer ORM、全量接口文档和 endpoint catalog 均不属于当前架构。

## 数据库与迁移

运行时只使用 `douyin_profile_search_tasks`。该表的 `source` 默认值为 `strict_id_chain`，只保存严格链任务。

历史 Alembic `0001`–`0003` 必须保留以保证迁移链完整。后续不可逆清理迁移负责：

- 删除 `influencer_query_tasks`、`influencer_lookup_aliases`、`influencer_daily_lookup_results`、`influencer_daily_snapshots`、`influencer_scrape_attempts`、`influencer_profiles`。
- 删除 `source != strict_id_chain` 的旧独立抖音记录。
- 删除缺少详情二次校验证据的不安全严格成功记录。
- 将严格任务表的 `source` 默认值设为 `strict_id_chain`。

清理迁移没有数据恢复 downgrade。不要为了缩短迁移链删除 `0001`–`0003`，也不要在清理时删除蝉妈妈 token、抖音浏览器 profile 或当前有效配置。

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
alembic upgrade head
uvicorn api.main:app --reload
celery -A tasks.celery_app worker -Q douyin -P solo --concurrency=1 -l info
```

本地依赖通过 `.env` 的 PostgreSQL、Redis 和浏览器配置提供。使用 Docker 时参见 [README_DOCKER.md](README_DOCKER.md)。

## 测试与验收

提交前至少运行：

```powershell
python -m pytest
python -m compileall api models services tasks web
ruff check .
docker compose config
```

关键测试范围：

- 严格链：候选命中、详情一致、详情串号、抖音兜底、大小写/符号、`sec_uid`、短号、URL、短链。
- 轻量销量：候选与详情双命中、详情串号 `not_found`、不匹配时不请求销量、上游失败、真实 30 天区间。
- 路由：OpenAPI 只出现三个业务 HTTP 路径和保留的健康检查；所有旧路径为 `404`。
- 迁移：空库升级和从 `0003` 升级后旧表不存在，有效严格历史仍在。
- Compose：服务列表无 `worker`，保留服务全部健康。
- 真实验收：`cheng2320225` 必须得到抖音兜底的 34 粉丝账号，不能返回抖音号 `96438431` 的 5 粉丝资料。
- 前端：桌面与移动端走通两个模式，无控制台错误和横向溢出。

## 运维安全

瘦身发布必须在维护窗口停止 API 和 worker，清空本项目专用 Redis DB0/DB1/DB2，执行迁移，再使用 `--remove-orphans` 启动。该流程按产品决定不创建备份且不可逆，执行前必须确认目标 Compose 项目和数据库无误。

当前 API 没有鉴权。不得将服务直接暴露到公网；生产部署应增加鉴权、限流、HTTPS 和访问审计。
