# Docker 部署与维护

本文面向维护人员，说明 `douyin-influencer-data-api` 在开发部局域网内的 Docker Compose 部署、更新、备份和排障方式。

> 仓库已经更名。为兼容现有数据库、Docker volume 和镜像，Compose 项目名、默认数据库名和浏览器镜像标签仍使用内部标识 `shuju2`。

接口文档：

- 蝉妈妈全量查询：[docs/chanmama-api.md](docs/chanmama-api.md)
- 轻量销量查询：[docs/sales-summary-api.md](docs/sales-summary-api.md)
- 抖音平台搜索：[docs/douyin-profile-search-api.md](docs/douyin-profile-search-api.md)

当前接口无 API 鉴权，只适合开发部局域网测试，不要暴露到公网。

## 当前服务地址

| 项目 | 地址 |
| --- | --- |
| 验证台 | `http://192.168.168.157:8000/` |
| OpenAPI | `http://192.168.168.157:8000/docs` |
| 主健康检查 | `http://192.168.168.157:8000/health` |
| 本机主健康检查 | `http://127.0.0.1:8000/health` |
| 抖音浏览器健康检查 | `http://127.0.0.1:8000/health/douyin-browser` |
| 抖音 noVNC | `http://127.0.0.1:7901/vnc.html` |

`noVNC` 只绑定在宿主机 `127.0.0.1`，用于维护人员本机登录抖音，不对局域网开放。

## 服务组成

`docker-compose.yml` 定义了 7 个服务：

| 服务 | 作用 |
| --- | --- |
| `api` | FastAPI 接口、验证台、OpenAPI，默认暴露 `8000` 端口。 |
| `worker` | 蝉妈妈 Celery worker，单并发消费 `chanmama` 队列。 |
| `douyin-worker` | 抖音搜索 Celery worker，单并发消费 `douyin` 队列。 |
| `postgres` | PostgreSQL 16，保存档案、快照、任务、候选、审计。 |
| `redis` | Celery broker/result backend、采集锁、浏览器锁。 |
| `migrate` | 一次性运行 `alembic upgrade head`。 |
| `browser` | 独立 Chromium 容器，提供 CDP 和 noVNC，保存抖音登录态。 |

主要数据位置：

| 数据 | 位置 | 说明 |
| --- | --- | --- |
| 应用数据 | `<项目目录>\data\` | 宿主机 bind mount 到 `/app/data`。 |
| 蝉妈妈 token | `data/sessions/chanmama_api_token.json` | 蝉妈妈 API token，过期后查询时自动刷新。 |
| 蝉妈妈 client id | `data/sessions/chanmama_client_id.txt` | 蝉妈妈 API header 使用的客户端 ID。 |
| 调试截图 | `data/screenshots/` | 验证码、登录异常、页面结构变化等截图。 |
| PostgreSQL | Docker volume `postgres_data` | 数据库持久化。 |
| Redis | Docker volume `redis_data` | Redis AOF 持久化。 |
| 抖音浏览器登录态 | Docker volume `browser_profile` | Chromium profile，保存抖音 noVNC 登录态。 |

`data/sessions/` 和 `browser_profile` 不是同一类登录态：前者是蝉妈妈 API token 文件，后者是抖音网页浏览器 profile。

## 首次部署

进入项目目录：

```powershell
git clone https://github.com/AKA-liang/douyin-influencer-data-api.git
cd douyin-influencer-data-api
```

准备 `.env`：

```powershell
Copy-Item .env.example .env
notepad .env
```

至少配置：

```text
CHANMAMA_USERNAME=...
CHANMAMA_PASSWORD=...
POSTGRES_PASSWORD=...
API_PORT=8000
BROWSER_IMAGE=shuju2-browser:latest
BROWSER_NOVNC_PORT=7901
```

### 准备 browser 镜像

当前 compose 中 `browser` 服务使用已有镜像：

```yaml
image: ${BROWSER_IMAGE:-shuju2-browser:latest}
```

因此新机器首次部署前，需要先准备 `shuju2-browser:latest`。任选一种方式：

```powershell
# 推荐：用本项目 Dockerfile.browser 构建
docker build -f Dockerfile.browser -t shuju2-browser:latest .
```

或：

```powershell
# 如果本机已有旧项目镜像，可直接 tag 一份
docker tag shuju1-browser:latest shuju2-browser:latest
```

确认镜像存在：

```powershell
docker image ls shuju2-browser
```

### 启动服务

首次启动或代码更新后重建镜像：

```powershell
.\scripts\docker-deploy.ps1
```

只重启容器、不重建镜像：

```powershell
.\scripts\docker-deploy.ps1 -NoBuild
```

手动 Docker Compose 方式：

```powershell
docker compose up -d --build
docker compose ps
```

## 常用维护命令

项目提供维护脚本：

```powershell
# 查看服务状态
.\scripts\docker-maintain.ps1 status

# 查看全部日志
.\scripts\docker-maintain.ps1 logs all

# 查看 API 日志
.\scripts\docker-maintain.ps1 logs api

# 查看蝉妈妈 worker 日志
.\scripts\docker-maintain.ps1 logs worker

# 重启 API
.\scripts\docker-maintain.ps1 restart api

# 重启蝉妈妈 worker
.\scripts\docker-maintain.ps1 restart worker

# 停止全部服务
.\scripts\docker-maintain.ps1 stop

# 启动全部服务
.\scripts\docker-maintain.ps1 start

# 手动执行迁移
.\scripts\docker-maintain.ps1 migrate

# 备份 PostgreSQL
.\scripts\docker-maintain.ps1 backup

# 清理未使用镜像
.\scripts\docker-maintain.ps1 prune
```

当前 `scripts/docker-maintain.ps1` 的 `Service` 参数只支持 `api`、`worker`、`postgres`、`redis`、`all`。维护 `browser` 或 `douyin-worker` 时使用原生 compose 命令：

```powershell
# 查看抖音 worker 日志
docker compose logs -f --tail=200 douyin-worker

# 查看抖音浏览器日志
docker compose logs -f --tail=200 browser

# 重启抖音浏览器和抖音 worker
docker compose restart browser douyin-worker

# 只重启抖音 worker
docker compose restart douyin-worker
```

备份文件会写入：

```text
<项目目录>\backups\
```

## 健康检查

主服务健康检查：

```powershell
curl http://127.0.0.1:8000/health
curl http://192.168.168.157:8000/health
```

正常返回示例：

```json
{
  "status": "ok",
  "browser": "stopped",
  "database": "ok",
  "redis": "ok",
  "chanmama_auth": "cached"
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `status` | 总体状态，`ok` 或 `degraded`。 |
| `browser` | 蝉妈妈 Playwright 兜底浏览器状态。主链路走蝉妈妈 API，通常是 `stopped`。 |
| `database` | PostgreSQL 连接状态。 |
| `redis` | Redis 连接状态。 |
| `chanmama_auth` | 达人查询登录态缓存状态：`cached`、`expired`、`missing`。健康检查不会主动登录。 |

`chanmama_auth=expired/missing` 不一定代表服务不可用。真正查询时会尝试用 `.env` 中的账号密码自动登录并刷新 token。

抖音浏览器健康检查：

```powershell
curl http://127.0.0.1:8000/health/douyin-browser
```

正常返回示例：

```json
{
  "status": "ok",
  "cdp_endpoint": "http://browser:9222",
  "browser": "Chrome/149.0.7827.196",
  "protocol_version": "1.3"
}
```

`/health/douyin-browser` 只说明 CDP 浏览器容器可连，不代表抖音账号已登录。抖音登录态是否有效，要以实际抖音搜索任务结果为准。

## 配置文件

主要配置来自 `.env`、`docker-compose.yml` 和 `config/settings.py`。

| 变量 | 说明 |
| --- | --- |
| `CHANMAMA_USERNAME` | 蝉妈妈账号。 |
| `CHANMAMA_PASSWORD` | 蝉妈妈密码。 |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Docker Compose 内 PostgreSQL 配置。 |
| `DATABASE_URL` / `DATABASE_URL_SYNC` | 容器内由 Compose 覆盖为连接 `postgres` 服务。 |
| `REDIS_URL` | 容器内由 Compose 覆盖为连接 `redis` 服务。 |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Celery 队列配置，容器内连接 `redis` 服务。 |
| `API_PORT` | 宿主机暴露端口，默认 `8000`。 |
| `BROWSER_USE_CDP` | Docker 默认 `true`，用于连接 `browser` 容器 CDP。 |
| `BROWSER_CDP_URL` | Docker 默认 `http://browser:9222`。 |
| `BROWSER_IMAGE` | `browser` 服务镜像，默认 `shuju2-browser:latest`。 |
| `BROWSER_NOVNC_PORT` | noVNC 宿主机端口，默认 `7901`。 |
| `BROWSER_FALLBACK_ENABLED` | 蝉妈妈 Playwright 兜底开关，默认 `false`，不建议随意开启。 |
| `CANDIDATE_AUTO_MIN_SCORE` | 昵称候选自动命中最低分，默认 `130`。 |
| `CANDIDATE_AUTO_MARGIN` | 第一名领先第二名的分差，默认 `50`。 |
| `CHANMAMA_SNAPSHOT_DAYS` | 采集时间窗，默认最近 `30` 天，结束日期为昨天。 |
| `CHANMAMA_PAGE_SIZE` | 列表接口分页大小，默认 `50`。 |
| `CHANMAMA_MAX_PAGES` | 单个列表最多抓取页数，默认 `10`。 |

不要把 `.env`、token、cookie、浏览器 profile、数据库备份上传到公网仓库。

## 登录态维护

### 蝉妈妈登录态

主链路使用蝉妈妈前端 API token：

```text
data/sessions/chanmama_api_token.json
data/sessions/chanmama_client_id.txt
```

行为：

- 查询前优先读取缓存 token。
- token 距离过期不足 5 分钟时，不再使用缓存。
- token 过期、401、403、`登录状态已过期` 时，清理旧 token。
- 使用 `.env` 账号密码自动登录并保存新 token。
- 同一次请求遇到登录过期，会刷新 token 并重试原请求一次。

常见处理：

```powershell
# 查看蝉妈妈 worker 登录/采集日志
.\scripts\docker-maintain.ps1 logs worker

# 删除 token 后让下一次查询自动重登
Remove-Item .\data\sessions\chanmama_api_token.json -ErrorAction SilentlyContinue
.\scripts\docker-maintain.ps1 restart worker
```

如果密码错误、账号触发验证码、账号权限不足，任务会失败并返回对应 `error_code`，需要维护人员人工处理账号状态。

### 抖音登录态

抖音搜索接口使用 `browser` 容器里的持久 Chromium profile：

```text
Docker volume: browser_profile
noVNC: http://127.0.0.1:7901/vnc.html
```

行为：

- 运营人员通过 noVNC 人工登录抖音。
- 登录态保存在 `browser_profile` volume 中。
- `douyin-worker` 通过 CDP 连接 `browser` 容器执行搜索。
- 如果抖音跳转登录、出现扫码或验证码，任务返回 `failed`，常见 `error_code` 为 `not_logged_in` 或 `captcha_required`。

常见处理：

```powershell
# 打开 noVNC 完成抖音登录或验证码
start http://127.0.0.1:7901/vnc.html

# 查看抖音 worker 日志
docker compose logs -f --tail=200 douyin-worker

# 重启抖音浏览器和 worker
docker compose restart browser douyin-worker
```

## 浏览器说明

当前有两类浏览器相关能力：

- 抖音搜索浏览器：`browser` 容器，默认启用，用于抖音平台搜索接口。
- 蝉妈妈 Playwright 兜底：默认关闭，主流程不依赖浏览器。

不建议在当前部署中随意开启：

```text
BROWSER_FALLBACK_ENABLED=true
```

如果开启，蝉妈妈旧兜底也会走当前 BrowserManager 配置，需要额外确认不会和抖音登录态浏览器互相干扰。

## 局域网访问排障

如果本机能访问 `127.0.0.1:8000`，同事电脑访问不了 `192.168.168.157:8000`：

1. 确认 API 监听在所有地址：

   ```powershell
   docker compose ps
   ```

   `api` 应显示类似 `0.0.0.0:8000->8000/tcp`。

2. 确认 Windows 防火墙放行 8000：

   ```powershell
   New-NetFirewallRule `
     -DisplayName "shuju2 API 8000" `
     -Direction Inbound `
     -Action Allow `
     -Protocol TCP `
     -LocalPort 8000 `
     -Profile Private
   ```

3. 确认网络配置为专用网络：

   ```powershell
   Set-NetConnectionProfile -InterfaceAlias "以太网" -NetworkCategory Private
   ```

4. 如果同网段也 ping 不通，优先排查 Windows 防火墙、交换机/VLAN、无线隔离或主机安全软件。

`noVNC` 默认只绑定 `127.0.0.1:7901`，局域网机器不能直接访问，这是预期行为。

## 常见故障

| 现象 | 排查方向 |
| --- | --- |
| `/health` 中 `database=error` | 看 `postgres` 是否 healthy，必要时重启 `postgres`，再执行 `migrate`。 |
| `/health` 中 `redis=error` | 看 `redis` 是否 healthy，必要时重启 `redis`、`worker`、`douyin-worker`。 |
| 蝉妈妈查询一直 `pending/running` | 看 `worker` 日志；确认 worker 正在运行且消费 `chanmama` 队列。 |
| 抖音查询一直 `pending/running` | 看 `douyin-worker` 日志；确认 `browser` healthy，Redis 正常，`douyin-worker` 正在运行。 |
| `login_failed` | 检查 `.env` 中蝉妈妈账号密码，或账号是否需要人工验证。 |
| 蝉妈妈 `captcha_required` | 蝉妈妈账号触发验证码，需要人工处理账号状态。 |
| 蝉妈妈 `upstream_unreachable` 且提示登录过期 | 删除 token 后重试；若仍失败，检查账号状态。 |
| 抖音 `not_logged_in` | 打开 noVNC 登录抖音后重试。 |
| 抖音 `captcha_required` | 打开 noVNC 完成验证码或安全验证后重试。 |
| 抖音 `browser_unavailable` | 检查 `browser` 容器、`BROWSER_CDP_URL` 和 `/health/douyin-browser`。 |
| 抖音登录态丢失 | 检查 `browser_profile` volume 是否被删除或重建；重新用 noVNC 登录。 |
| `not_found` | 蝉妈妈 ID 精确查询查不到；混合入口会自动降级昵称。抖音接口则表示用户搜索页无候选。 |
| `needs_confirmation` | 蝉妈妈昵称不明确，调用方需要展示候选并调用 confirm。 |
| 重复 confirm | 当前版本同一候选重复确认是幂等的，会返回当前任务或最终结果。 |

## 更新后验收

```powershell
# 1. 状态
.\scripts\docker-maintain.ps1 status
docker compose ps

# 2. 主健康检查
curl http://127.0.0.1:8000/health

# 3. 抖音浏览器健康检查
curl http://127.0.0.1:8000/health/douyin-browser

# 4. 蝉妈妈混合查询
curl -X POST http://127.0.0.1:8000/api/v1/influencer-queries/resolve `
  -H "Content-Type: application/json" `
  -d "{\"douyin_id\":\"PXJ.666888\"}"

# 5. 抖音独立接口提交任务
curl -X POST http://127.0.0.1:8000/api/v1/douyin-profile-search/by-id `
  -H "Content-Type: application/json" `
  -d "{\"douyin_id\":\"Patient_N\"}"

# 6. 打开验证台
start http://192.168.168.157:8000/
```

抖音接口提交后会返回 `query_id`，再轮询：

```powershell
curl http://127.0.0.1:8000/api/v1/douyin-profile-search/{query_id}
```

验收重点：

- `PXJ.666888`、`@PXJ.666888`、`renyixu1989` 这类输入应优先按 ID 查。
- 当天同一达人第二次查询应返回 `source=cache`。
- 模糊昵称可能返回 `needs_confirmation`；确认同一个候选重复提交不应报错。
- 返回 `data.sections.basic/live/video/commerce/fans/ad/diagnosis` 时，验证台能切换展示各 Tab。
- 抖音接口为独立调用，不会自动写入蝉妈妈 snapshot/lookup 缓存。
- 抖音接口 `status=succeeded` 后，要看 `data.verification.result` 判断返回达人抖音号是否严格匹配输入。
