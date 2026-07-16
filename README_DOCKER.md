# Docker 部署与维护

本文只覆盖严格 ID 和轻量销量两个保留能力。Compose 服务固定为 `api`、`postgres`、`redis`、`migrate`、`browser`、`douyin-worker`，不再启动旧 `worker` 或 `chanmama` 队列。

## 服务与持久化

| 服务 | 依赖与用途 |
| --- | --- |
| `api` | 提供两个业务能力、首页、OpenAPI 和健康检查 |
| `douyin-worker` | 消费 `douyin` 队列，执行蝉妈妈严格首查和抖音兜底 |
| `browser` | 提供 CDP/noVNC；`browser_profile` 保存抖音登录态 |
| `postgres` | `postgres_data` 保存严格任务历史 |
| `redis` | `redis_data` 的 DB0/DB1/DB2 分别用于缓存、broker、结果后端 |
| `migrate` | 一次性运行 `alembic upgrade head` |

`api` 与 `douyin-worker` 都挂载 `./data:/app/data`。不要删除其中的蝉妈妈 token、会话和诊断数据，也不要删除 `browser_profile`，否则两个保留能力可能失去登录态。

## 首次部署

```powershell
Copy-Item .env.example .env
notepad .env
docker build -f Dockerfile.browser -t shuju2-browser:latest .
.\scripts\docker-deploy.ps1
```

部署脚本会构建应用镜像、执行迁移，并使用 `--remove-orphans` 清除旧 Compose 服务容器。已有镜像时可跳过构建：

```powershell
.\scripts\docker-deploy.ps1 -NoBuild
```

常用配置：

```dotenv
CHANMAMA_USERNAME=your_phone_or_email
CHANMAMA_PASSWORD=your_password
POSTGRES_DB=shuju2
POSTGRES_USER=shuju2
POSTGRES_PASSWORD=change_me
API_PORT=8000
BROWSER_IMAGE=shuju2-browser:latest
BROWSER_NOVNC_PORT=7901
BROWSER_USE_CDP=true
BROWSER_CDP_URL=http://browser:9222
```

## 从旧版本执行不可逆瘦身

> [!CAUTION]
> 以下操作不创建备份。它会删除六张旧业务表、清理旧独立抖音任务及缺少详情二次校验证据的不安全成功记录，并清空本项目 Redis DB0、DB1、DB2。旧数据不可恢复。

先构建包含最新迁移的镜像，再在维护窗口执行：

```powershell
docker compose build api douyin-worker migrate
.\scripts\docker-maintain.ps1 -Action slim-rollout
```

`slim-rollout` 按以下顺序执行：

1. 停止 `api` 和 `douyin-worker`。
2. 删除旧 Compose 项目残留的 `worker` 容器。
3. 仅清空 Redis DB0/DB1/DB2。
4. 运行不可逆 Alembic 清理迁移。
5. 使用 `docker compose up -d --remove-orphans` 启动保留服务。

脚本不会删除 `postgres_data`、`browser_profile`、`./data` 或 `.env`。如果主机 8000 端口已占用，可在当前 PowerShell 会话设置 `$env:API_PORT="18000"`，并在构建、迁移、启动和验收过程中保持同一设置。

## 日常维护

```powershell
# 状态
.\scripts\docker-maintain.ps1 -Action status

# 指定服务日志
.\scripts\docker-maintain.ps1 -Action logs -Service api
.\scripts\docker-maintain.ps1 -Action logs -Service douyin-worker
.\scripts\docker-maintain.ps1 -Action logs -Service browser

# 重启保留服务
.\scripts\docker-maintain.ps1 -Action restart -Service api
.\scripts\docker-maintain.ps1 -Action restart -Service douyin-worker

# 全部停止/启动
.\scripts\docker-maintain.ps1 -Action stop
.\scripts\docker-maintain.ps1 -Action start

# 手动迁移
.\scripts\docker-maintain.ps1 -Action migrate
```

`-Service` 可选值只有 `api`、`douyin-worker`、`browser`、`migrate`、`postgres`、`redis` 和 `all`。常规 `backup` 操作仍可用于未来数据维护，但不可逆瘦身命令本身按设计不会调用备份。

## 健康检查与验收

```powershell
$baseUrl = "http://127.0.0.1:8000"
Invoke-RestMethod "$baseUrl/health"
Invoke-RestMethod "$baseUrl/health/douyin-browser"
```

严格 ID 提交和轮询：

```powershell
$submitted = Invoke-RestMethod `
  -Method Post `
  -Uri "$baseUrl/api/v1/strict-profile-search/by-id" `
  -ContentType "application/json" `
  -Body '{"douyin_id":"cheng2320225"}'

Invoke-RestMethod "$baseUrl/api/v1/strict-profile-search/$($submitted.query_id)"
```

轻量销量：

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri "$baseUrl/api/v1/influencer-sales-summary/by-id" `
  -ContentType "application/json" `
  -Body '{"douyin_id":"920635906"}'
```

验收时必须确认响应中的目标 ID、昵称、粉丝和 `sales_volume_text` 属于同一达人。`cheng2320225` 的严格查询不能返回抖音号 `96438431` 对应的同名账号。

还应检查：

```powershell
docker compose config --services
docker compose ps
```

服务列表中不应出现 `worker`。访问已删除的旧路由应返回 `404`。

## 登录态维护

蝉妈妈凭据来自 `.env`，token 保存在 `./data`。登录过期时检查 `api` 或 `douyin-worker` 日志；不要在瘦身时清除 token。

抖音登录态位于 `browser_profile`。打开 `http://127.0.0.1:7901/vnc.html` 完成人工登录或验证码，然后检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/douyin-browser
docker compose logs --tail=200 browser douyin-worker
```

## 常见问题

- `migrate` 失败：先确认 `postgres` healthy，再查看 `docker compose logs migrate postgres`。
- 严格任务长期 pending：确认 `redis`、`douyin-worker`、`browser` healthy，并检查 `douyin` 队列 worker 日志。
- 抖音返回验证码或未登录：通过 noVNC 处理，不要删除浏览器 volume。
- 蝉妈妈登录失效：核对凭据和 token 文件权限，再重启需要它的服务。
- API 端口冲突：修改 `API_PORT`；容器内健康检查始终使用 8000，不受宿主机映射影响。
