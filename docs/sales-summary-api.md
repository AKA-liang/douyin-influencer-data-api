# 轻量带货销量 API

`POST /api/v1/influencer-sales-summary/by-id` 是同步实时查询。它只返回严格校验后的达人基础资料和指定窗口内的真实销量区间，不入库、不缓存、不创建 Celery 任务。

## 请求

```http
POST /api/v1/influencer-sales-summary/by-id
Content-Type: application/json

{"douyin_id":"920635906"}
```

`douyin_id` 支持抖音号、数字短号、`sec_uid`、抖音主页 URL 和短链，不支持昵称或模糊搜索。

服务首先严格匹配搜索候选，然后获取达人详情进行第二次严格匹配。只有两次身份校验都通过，才会请求销量数据；详情与目标不一致时直接返回 `not_found`，不会把同名达人或搜索首位候选当作结果。

## 成功响应

```json
{
  "status": "succeeded",
  "source": "live",
  "snapshot_date": "2026-07-15",
  "data": {
    "canonical_douyin_id": "920635906",
    "douyin_id": "920635906",
    "nickname": "达人昵称",
    "fans_count": 2419602,
    "sales_volume_text": "1000-2500",
    "request_window": {
      "range_days": 30,
      "start_date": "2026-06-15",
      "end_date": "2026-07-14"
    }
  },
  "error_code": null,
  "error_detail": null,
  "input_mode": "id",
  "resolved_as": "id",
  "resolution_path": "id_hit"
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `canonical_douyin_id` / `douyin_id` | 经过详情二次校验的达人标识 |
| `nickname` | 同一达人详情中的昵称 |
| `fans_count` | 同一达人详情中的粉丝数 |
| `sales_volume_text` | 上游真实销量区间，例如 `1000-2500`，不是平台指数小数 |
| `request_window` | 实际请求窗口；默认 30 天且结束日期为昨天 |

窗口天数由 `CHANMAMA_SNAPSHOT_DAYS` 控制。`sales_volume_text` 将上游的 `~` 统一为 `-`。

## 未找到

候选或详情没有严格匹配时，HTTP 状态仍为 `200`：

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

调用方应优先判断业务字段 `status`，不能只检查 HTTP 状态。`not_found` 也可能表示搜索命中了同名或相似账号，但详情 ID 与目标不一致。

## 上游失败

蝉妈妈不可达、登录失效、验证码或响应异常时返回 `status=failed`，并携带 `error_code` 与 `error_detail`。请求体缺少 `douyin_id` 或字段不符合 schema 时，FastAPI 返回 HTTP `422`。

```json
{
  "status": "failed",
  "source": "live",
  "snapshot_date": null,
  "data": null,
  "error_code": "upstream_unreachable",
  "error_detail": "api_error: upstream unavailable",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "failed"
}
```

## 调用示例

PowerShell：

```powershell
$baseUrl = "http://127.0.0.1:8000"
$result = Invoke-RestMethod `
  -Method Post `
  -Uri "$baseUrl/api/v1/influencer-sales-summary/by-id" `
  -ContentType "application/json" `
  -Body '{"douyin_id":"920635906"}'

if ($result.status -eq "succeeded") {
  $result.data
}
```

JavaScript：

```javascript
async function getSalesSummary(douyinId) {
  const response = await fetch("/api/v1/influencer-sales-summary/by-id", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ douyin_id: douyinId })
  });
  const result = await response.json();
  if (result.status === "succeeded") return result.data;
  if (result.status === "not_found") return null;
  throw new Error(`${result.error_code}: ${result.error_detail}`);
}
```

该接口不需要轮询或候选确认，也不提供直播、视频、粉丝画像、投放、诊断、商品列表或历史快照。
