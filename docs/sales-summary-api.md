# 达人轻量带货销量接口文档

本文档只说明轻量接口：

`POST /api/v1/influencer-sales-summary/by-id`

它和全量达人查询接口不同：只查一次实时数据，不入库、不缓存、不创建异步任务，只返回调用方当前需要的 4 个业务字段：抖音号、昵称、粉丝数、30 天带货销量区间。

## 1. 服务地址

开发部局域网测试地址：

```text
http://192.168.168.157:8000
```

完整接口地址：

```text
POST http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id
```

当前开发环境没有 API 鉴权，只适合开发部局域网内联调使用。

## 2. 接口特点

| 项目 | 说明 |
|------|------|
| 查询方式 | 同步实时查询，HTTP 请求会等待达人查询接口返回结果 |
| 输入模式 | 只支持 ID 严格匹配 |
| 是否支持昵称 | 不支持 |
| 是否返回候选 | 不返回 |
| 是否入库 | 不入库 |
| 是否缓存 | 不缓存 |
| 是否创建任务 | 不创建 `query_id`，不走 Celery |
| 数据时间窗 | 最近 30 天，结束日期为昨天 |
| 销量字段 | 返回真实区间文本，例如 `1000-2500` |

## 3. 适用场景

适合外部项目只需要少量字段时调用：

```json
{
  "douyin_id": "920635906"
}
```

返回：

```json
{
  "douyin_id": "920635906",
  "nickname": "七七百货优选",
  "fans_count": 2419602,
  "sales_volume_text": "1000-2500"
}
```

如果你需要直播、视频、粉丝画像、投放、达人诊断、商品列表等完整数据，请继续使用全量异步接口 `/api/v1/influencer-queries/resolve`。

## 4. 请求格式

### 4.1 HTTP

```http
POST /api/v1/influencer-sales-summary/by-id
Content-Type: application/json
```

### 4.2 Request Body

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `douyin_id` | string | 是 | 抖音号、短号、自定义号、sec_uid、author_id、抖音主页 URL 或短链 |

示例：

```json
{
  "douyin_id": "920635906"
}
```

## 5. 输入规则

这个接口只做 ID 严格匹配。服务会先规范化输入，再到达人查询平台搜索结果中匹配达人 ID 字段。

### 5.1 支持的输入

| 输入示例 | 说明 |
|----------|------|
| `920635906` | 纯数字抖音号 |
| `PXJ.666888` | 包含字母、数字、点号的抖音号 |
| `@PXJ.666888` | 带 `@` 前缀会自动去掉 |
| `renyixu1989` | 字母数字自定义抖音号 |
| `https://www.douyin.com/user/...` | 抖音主页 URL |
| `https://v.douyin.com/...` | 抖音短链 |

### 5.2 严格匹配字段

达人查询平台搜索结果中必须至少有一个字段和输入 ID 匹配：

| 字段 | 说明 |
|------|------|
| `unique_id` | 抖音自定义号 |
| `short_id` | 抖音短号 |
| `sec_uid` | 抖音 sec_uid |
| `author_id` | 达人查询平台 author_id |

大小写不敏感，`@` 前缀会被忽略。

### 5.3 不支持的输入

| 输入 | 结果 |
|------|------|
| 达人昵称 | `not_found` |
| 模糊搜索词 | `not_found` |
| 看起来像昵称但不是 ID | `not_found` |

这个接口不会降级做昵称搜索，也不会返回候选列表。

## 6. 成功响应

成功时 HTTP 状态码为 `200`，业务状态 `status=succeeded`。

```json
{
  "status": "succeeded",
  "source": "live",
  "snapshot_date": "2026-07-03",
  "data": {
    "canonical_douyin_id": "920635906",
    "douyin_id": "920635906",
    "nickname": "七七百货优选",
    "fans_count": 2419602,
    "sales_volume_text": "1000-2500",
    "request_window": {
      "range_days": 30,
      "start_date": "2026-06-03",
      "end_date": "2026-07-02"
    }
  },
  "error_code": null,
  "error_detail": null,
  "input_mode": "id",
  "resolved_as": "id",
  "resolution_path": "id_hit"
}
```

### 6.1 顶层字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | `succeeded`、`not_found` 或 `failed` |
| `source` | string | 固定为 `live`，表示实时查询达人查询接口 |
| `snapshot_date` | string/null | 查询日期，格式 `YYYY-MM-DD` |
| `data` | object/null | 成功时返回达人数据 |
| `error_code` | string/null | 错误码 |
| `error_detail` | string/null | 错误详情 |
| `input_mode` | string | 固定为 `id` |
| `resolved_as` | string/null | 成功时为 `id` |
| `resolution_path` | string | `id_hit`、`not_found` 或 `failed` |

### 6.2 data 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `canonical_douyin_id` | string | 规范化后的抖音号 |
| `douyin_id` | string | 为兼容旧字段保留，值等同 `canonical_douyin_id` |
| `nickname` | string/null | 达人昵称 |
| `fans_count` | integer/null | 粉丝数 |
| `sales_volume_text` | string/null | 最近 30 天带货销量真实区间 |
| `request_window` | object | 本次查询的 30 天时间窗 |

### 6.3 request_window 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `range_days` | integer | 固定为 `30` |
| `start_date` | string | 开始日期 |
| `end_date` | string | 结束日期，固定为查询当天的前一天 |

## 7. 销量字段说明

`sales_volume_text` 返回达人查询页面上的真实销量区间，例如：

```text
1000-2500
0-250
```

注意：达人查询接口里还存在平台计算的指数值，例如：

```text
416.37
48.9
```

这些指数值来自类似 `total_volume_text_cmm_ind` 的字段，不是本接口要返回的真实销量区间。本轻量接口只取真实区间字段 `total_volume_text`，并把 `~` 统一转换成 `-`。

## 8. 未找到响应

严格 ID 匹配失败时，HTTP 状态码仍为 `200`，业务状态为 `not_found`。

```json
{
  "status": "not_found",
  "source": "live",
  "snapshot_date": null,
  "data": null,
  "error_code": "not_found",
  "error_detail": "strict_id_not_found",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "not_found"
}
```

调用方应该优先判断 `status`，不要只判断 HTTP 状态码。

## 9. 失败响应

达人查询接口不可达、登录失败、验证码、账号状态异常等情况会返回 `status=failed`。

```json
{
  "status": "failed",
  "source": "live",
  "snapshot_date": null,
  "data": null,
  "error_code": "upstream_unreachable",
  "error_detail": "api_error:40005:登录状态已过期，请重新登录",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "failed"
}
```

常见错误码：

| error_code | 说明 |
|------------|------|
| `not_found` | 严格 ID 匹配不到达人 |
| `upstream_unreachable` | 达人查询接口异常、网络异常或上游返回错误 |
| `login_failed` | 自动登录失败或凭证不可用 |
| `captcha_required` | 触发验证码，需要人工处理 |

## 10. curl 示例

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"920635906\"}"
```

PowerShell 示例：

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri "http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id" `
  -ContentType "application/json" `
  -Body '{"douyin_id":"920635906"}'
```

## 11. JavaScript 调用示例

```javascript
async function getSalesSummary(douyinId) {
  const res = await fetch("http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id", {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify({ douyin_id: douyinId })
  });

  const result = await res.json();

  if (result.status === "succeeded") {
    return result.data;
  }

  if (result.status === "not_found") {
    return null;
  }

  throw new Error(`${result.error_code}: ${result.error_detail}`);
}

getSalesSummary("920635906").then(console.log).catch(console.error);
```

## 12. Python 调用示例

```python
import requests

url = "http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id"
payload = {"douyin_id": "920635906"}

resp = requests.post(url, json=payload, timeout=60)
resp.raise_for_status()
result = resp.json()

if result["status"] == "succeeded":
    data = result["data"]
    print(data["douyin_id"], data["nickname"], data["fans_count"], data["sales_volume_text"])
elif result["status"] == "not_found":
    print("达人未找到")
else:
    raise RuntimeError(f"{result.get('error_code')}: {result.get('error_detail')}")
```

## 13. 推荐调用逻辑

调用方可以按下面逻辑处理：

```text
1. POST /api/v1/influencer-sales-summary/by-id
2. 如果 status=succeeded，读取 data
3. 如果 status=not_found，提示该抖音号未找到
4. 如果 status=failed，提示系统或上游异常，记录 error_code/error_detail
```

不需要轮询，不需要确认候选，不需要再调查询任务接口。

## 14. 与全量接口的区别

| 对比项 | 轻量销量接口 | 全量达人接口 |
|--------|--------------|--------------|
| 路径 | `/api/v1/influencer-sales-summary/by-id` | `/api/v1/influencer-queries/resolve` |
| 返回速度 | 请求内同步等待 | 先返回任务，再轮询 |
| 支持输入 | 只支持 ID | 支持 ID、昵称、混合输入 |
| 候选确认 | 不支持 | 支持 |
| 数据量 | 只返回 4 个业务字段 | 返回全 Tab 数据 |
| 入库归档 | 不入库 | 入库并按天缓存 |
| 重复查询 | 每次都实时访问达人查询接口 | 当天优先返回缓存 |

## 15. 联调检查

建议联调时先测：

```bash
curl http://192.168.168.157:8000/health
```

再测轻量接口：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"920635906\"}"
```

预期重点：

```json
{
  "status": "succeeded",
  "data": {
    "sales_volume_text": "1000-2500"
  }
}
```

如果看到 `416.37` 这类小数指数，说明调用的不是新版轻量接口，或者调用方取错了旧字段。
