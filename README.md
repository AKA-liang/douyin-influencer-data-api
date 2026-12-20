# 抖音达人严格查询服务

本项目当前只保留两个业务能力：严格 ID 查询，以及经过严格身份校验的轻量带货销量查询。旧混合查询、普通 ID、昵称、候选确认、独立抖音搜索、缓存快照和全量达人资料接口均已移除，访问旧路径会直接返回 `404`。

当前发行版本为 `1.0.0`。这是一次破坏性升级；从旧版本迁移前请阅读下方“数据清理说明”、[变更日志](CHANGELOG.md)和[Docker 部署与维护](README_DOCKER.md)。

> [!WARNING]
> 当前版本没有 API 鉴权，只应部署在受信任网络中。蝉妈妈 token、抖音浏览器 profile 和 `.env` 均包含敏感信息，不应提交到仓库。

## 保留的业务接口

| 能力 | 方法与路径 | 调用方式 |
| --- | --- | --- |
| 严格 ID | `POST /api/v1/strict-profile-search/by-id` | 提交异步任务 |
| 严格 ID | `GET /api/v1/strict-profile-search/{query_id}` | 轮询同一逻辑接口的结果 |
| 轻量销量 | `POST /api/v1/influencer-sales-summary/by-id` | 同步返回基础资料与近 30 天销量区间 |

两个能力都支持抖音号、数字短号、`sec_uid`、主页 URL 和短链。它们都要求搜索候选和最终详情经过两次身份校验；最终详情与目标 ID 不一致时不能返回该达人。

严格 ID 链路会先查询蝉妈妈。蝉妈妈没有严格命中或出现串号时，自动进入抖音严格兜底；抖音仍未严格命中则返回 `not_found`。轻量销量只查询蝉妈妈，详情二次校验不一致时直接返回 `not_found`，并且不会请求销量数据。

详细协议见：

- [严格 ID API](docs/strict-profile-search-api.md)
- [轻量销量 API](docs/sales-summary-api.md)
- [Docker 部署与维护](README_DOCKER.md)
- [版本变更记录](CHANGELOG.md)

## 运维入口

以下入口不是业务接口：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /` | 双模式验证台 |
| `GET /health` | API、数据库和 Redis 健康状态 |
| `GET /health/douyin-browser` | Chromium/CDP 与抖音登录态检查 |
| `GET /docs` | Swagger UI |
| `GET /openapi.json` | OpenAPI 描述 |

## 本地验证

在仓库根目录打开 PowerShell。以下步骤使用 Python 3.12，不需要真实账号或已登录的浏览器。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pip check
python -m pytest -q -rs
```

常规测试覆盖严格查询、销量摘要和保留的业务流程。数据库迁移测试默认跳过。只有准备好可创建和删除临时数据库的独立 PostgreSQL 测试环境后，才按[迁移测试说明](tests/test_cleanup_migration.py)启用 `RUN_MIGRATION_TESTS=1`。请勿使用业务库。

## 快速启动

以下步骤会启动容器并执行迁移。已有部署请先查看[数据清理说明](#数据清理说明)和[升级手册](README_DOCKER.md)，确认备份和迁移范围。

环境要求：Docker Engine 或 Docker Desktop、Docker Compose v2，以及可用的蝉妈妈账号。抖音兜底需要通过 noVNC 维护浏览器登录态。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
# 保存并核对下面列出的必填项后再继续
docker compose config --quiet
docker build -f Dockerfile.browser -t shuju2-browser:latest .
.\scripts\docker-deploy.ps1
```

至少设置：

```dotenv
CHANMAMA_USERNAME=your_phone_or_email
CHANMAMA_PASSWORD=your_password
POSTGRES_PASSWORD=change_me
```

默认地址：

- 验证台：`http://127.0.0.1:8000/`
- OpenAPI：`http://127.0.0.1:8000/docs`
- 抖音 noVNC：`http://127.0.0.1:7901/vnc.html`

端口由 `API_PORT` 和 `BROWSER_NOVNC_PORT` 控制。修改端口后用 `docker compose ps` 查看实际映射，先检查 `GET /health`，再按需检查 `GET /health/douyin-browser`。

## 运行架构

Compose 只保留以下服务：

| 服务 | 作用 |
| --- | --- |
| `api` | FastAPI、同步轻量销量、验证台和 OpenAPI |
| `douyin-worker` | 执行严格 ID 串联任务，包括蝉妈妈首查和抖音兜底 |
| `browser` | 持久化 Chromium、CDP 和 noVNC |
| `postgres` | 保存严格 ID 任务历史 |
| `redis` | Celery broker、结果后端和运行缓存 |
| `migrate` | 启动前执行 Alembic 迁移 |

原 `worker`/`chanmama` 队列服务已经删除；同步销量不需要独立 worker。

## 数据清理说明

瘦身迁移保留 `douyin_profile_search_tasks`，删除旧业务表和不安全的旧任务记录。历史 Alembic `0001`–`0003` 仅用于保证从空库和旧库都能升级；运行时只使用严格任务表。

该清理迁移不可逆：旧达人档案、快照、别名、采集记录和查询任务不会备份，也不能通过 downgrade 恢复。执行维护窗口前应明确接受这一数据损失。不要删除蝉妈妈 token、抖音浏览器 profile 或有效配置，它们仍是两个保留能力的依赖。

## 安全

生产或跨团队部署前应增加 API 鉴权、访问控制、限流和 HTTPS。`data/`、`.env`、`backups/` 以及 Docker volumes 都可能包含凭据或业务数据。
