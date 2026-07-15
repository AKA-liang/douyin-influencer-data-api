# Douyin Influencer Data API

面向抖音达人的数据查询服务，整合蝉妈妈达人数据、抖音站内搜索、异步采集、按日缓存和 Docker 化运维。

> [!WARNING]
> 当前版本没有 API 鉴权，只适合受信任的开发环境或内部网络。不要直接暴露到公网。

## 主要能力

- 支持抖音号、主页 URL、短链、昵称和搜索词查询。
- 提供 ID 精确查询、昵称候选查询和自动判断输入类型的混合查询。
- 从蝉妈妈采集达人基础、直播、视频、带货、粉丝、投放和诊断数据。
- 提供同步轻量销量接口，以及独立的抖音网页搜索验证接口。
- 使用 Celery 和 Redis 执行异步任务，使用 PostgreSQL 保存档案、快照和任务记录。
- 同一达人同一自然日优先返回缓存，减少重复采集。
- 使用独立 Chromium 容器保存抖音登录态，并通过 noVNC 支持人工登录。
- 提供验证台、OpenAPI、健康检查、数据库迁移和运维脚本。

## 技术栈

Python 3.11+、FastAPI、Celery、Redis、PostgreSQL、SQLAlchemy、Alembic、Playwright 和 Docker Compose。

## 运行架构

```text
调用方 / 验证台
  -> FastAPI API
     -> 蝉妈妈查询 -> Redis 队列 -> Celery worker -> PostgreSQL
     -> 抖音搜索   -> Redis 队列 -> douyin-worker -> Chromium/CDP
```

Docker Compose 会启动以下服务：

| 服务 | 作用 |
| --- | --- |
| `api` | FastAPI、验证台和 OpenAPI。 |
| `worker` | 蝉妈妈查询与采集任务。 |
| `douyin-worker` | 抖音平台搜索任务。 |
| `postgres` | 业务数据、快照和任务记录。 |
| `redis` | Celery broker/result backend 和分布式锁。 |
| `migrate` | 启动时执行 Alembic 数据库迁移。 |
| `browser` | 提供 Chromium、CDP 和 noVNC，保存抖音登录态。 |

## 快速开始

### 环境要求

- Docker Engine 或 Docker Desktop，支持 Docker Compose v2。
- 蝉妈妈账号；相关接口是否可用取决于账号权限和登录状态。
- 抖音搜索功能需要通过 noVNC 完成人工登录。

### 配置并启动

```powershell
git clone https://github.com/AKA-liang/douyin-influencer-data-api.git
cd douyin-influencer-data-api
Copy-Item .env.example .env
notepad .env
```

至少设置以下配置：

```dotenv
CHANMAMA_USERNAME=your_phone_or_email
CHANMAMA_PASSWORD=your_password
POSTGRES_PASSWORD=change_me
```

构建浏览器镜像并启动服务：

```powershell
docker build -f Dockerfile.browser -t shuju2-browser:latest .
docker compose up -d --build
docker compose ps
```

检查服务：

```powershell
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/health/douyin-browser
```

启动后可访问：

- 验证台：`http://127.0.0.1:8000/`
- OpenAPI：`http://127.0.0.1:8000/docs`
- 抖音 noVNC：`http://127.0.0.1:7901/vnc.html`

## API 概览

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/v1/influencer-queries/resolve` | 自动识别 ID 或昵称，推荐默认使用。 |
| `POST` | `/api/v1/influencer-queries/by-id` | 严格按抖音 ID 查询。 |
| `POST` | `/api/v1/influencer-queries/by-nickname` | 按昵称查询，可能返回待确认候选。 |
| `GET` | `/api/v1/influencer-queries/{query_id}` | 轮询异步查询结果。 |
| `POST` | `/api/v1/influencer-queries/{query_id}/confirm` | 确认候选达人。 |
| `POST` | `/api/v1/influencer-sales-summary/by-id` | 同步查询轻量销量数据。 |
| `POST` | `/api/v1/douyin-profile-search/by-id` | 提交抖音平台搜索验证任务。 |
| `GET` | `/api/v1/douyin-profile-search/{query_id}` | 轮询抖音搜索结果。 |
| `GET` | `/api/v1/influencers/{douyin_id}/latest` | 读取已保存的最新达人资料。 |

请求示例：

```powershell
curl -X POST http://127.0.0.1:8000/api/v1/influencer-queries/resolve `
  -H "Content-Type: application/json" `
  -d '{"douyin_id":"PXJ.666888"}'
```

## 文档

- [蝉妈妈达人查询 API](docs/chanmama-api.md)
- [轻量带货销量 API](docs/sales-summary-api.md)
- [抖音平台搜索 API](docs/douyin-profile-search-api.md)
- [Docker 部署与维护](README_DOCKER.md)
- [工程结构与维护说明](CLAUDE.md)

## 数据与安全

以下内容包含凭据、登录态或业务数据，已通过 `.gitignore` 排除，不应提交到仓库：

- `.env`
- `data/`，包括 token、浏览器会话和调试截图
- `backups/`
- Docker volume 中的 PostgreSQL、Redis 和浏览器 profile

建议在任何公网或跨团队环境中增加 API 鉴权、访问控制、速率限制和 HTTPS，再部署服务。

## 兼容标识

仓库名称已更新为 `douyin-influencer-data-api`。为避免现有部署中的数据库、Docker volume 和镜像失联，Compose 项目名、默认数据库名、Celery app 名及浏览器镜像标签仍保留内部兼容标识 `shuju2`。
