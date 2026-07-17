# Linux 测试环境重新部署

适用场景：本地代码大版本更新后，部署到已有 Linux 测试环境，并保留测试环境现有 Docker volumes。

## 关键风险

本版本包含不可逆数据库迁移：

```text
alembic/versions/20260715_0004_retain_strict_and_sales_only.py
```

该迁移会删除旧达人业务表，并清理不再保留的历史任务数据。部署前必须备份 PostgreSQL。不要执行 `docker compose down -v`，否则会删除 `postgres_data`、`redis_data`、`browser_profile`。

## 部署步骤

把当前部署包上传并解压到 Linux 测试服务器后，先同步到已有测试环境目录。示例中旧目录是 `/root/shuju2`，按实际路径替换：

```bash
unzip shuju2-test-deploy-*.zip
cd shuju2-test-deploy-*
chmod +x scripts/sync-to-existing-linux.sh
bash scripts/sync-to-existing-linux.sh /root/shuju2
```

同步脚本使用 `rsync --delete` 删除旧代码残留，但保留目标目录中的 `.env`、`data/`、`backups/`。不要直接 `cp -r` 覆盖旧目录，否则本版本已经删除的源码文件会残留。

同步完成后，在已有测试环境目录执行部署：

```bash
cd /root/shuju2
chmod +x scripts/docker-deploy-linux.sh
bash scripts/docker-deploy-linux.sh
```

脚本会执行：

1. 校验 `docker compose config`
2. 启动 `postgres`、`redis`
3. 备份数据库到 `backups/deploy-YYYYMMDD-HHMMSS/postgres-before-deploy.sql`
4. 重新构建 `migrate`、`api`、`douyin-worker`、`browser`
5. 强制重新执行 Alembic 迁移
6. 重建 `api`、`browser`、`douyin-worker`

## Browser 镜像

`browser` 会从当前项目构建，不再依赖服务器上的旧 `shuju2-browser:latest`。

默认基础镜像：

```text
mcr.microsoft.com/playwright/python:v1.48.0-jammy
```

如果测试服务器拉不到该镜像，在 `.env` 中把 `PLAYWRIGHT_IMAGE` 改成可访问的内部镜像或镜像代理。

正常 browser 日志应包含：

```text
Starting Chromium: mode=headed bin=/usr/local/bin/cdp-chromium
Browser ready: CDP=9222
```

如果仍然显示 `bin=chromium`，说明服务器没有使用本次新镜像。

## 验收

```bash
docker compose ps
curl http://127.0.0.1:${API_PORT:-8000}/health
curl http://127.0.0.1:${API_PORT:-8000}/health/douyin-browser
docker compose logs --tail=100 migrate
docker compose logs --tail=100 browser
```

服务列表中不应再出现旧 `worker` 服务。
