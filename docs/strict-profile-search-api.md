# 严格抖音 ID 查询 API

严格 ID 是异步串联能力：先用蝉妈妈进行候选与详情双重身份校验，未严格命中或详情串号时自动进入抖音搜索兜底。抖音结果也必须严格匹配目标 ID；同名但不同 ID 不会作为成功结果返回。

## 提交任务

```http
POST /api/v1/strict-profile-search/by-id
Content-Type: application/json

{"douyin_id":"cheng2320225"}
```

`douyin_id` 支持抖音号、数字短号、`sec_uid`、抖音主页 URL 和短链。服务会先规范化输入，再使用解析出的目标标识进行严格校验。

正常提交返回：

```json
{
  "query_id": "8ec0c71c-e6dd-4abf-8f66-e0f72370478d",
  "status": "pending",
  "source": "strict_id_chain",
  "data": null,
  "candidates": null,
  "error_code": null,
  "error_detail": null,
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "chanmama_then_douyin"
}
```

## 轮询结果

```http
GET /api/v1/strict-profile-search/{query_id}
```

`pending` 或 `running` 时继续轮询；终态为 `succeeded`、`not_found` 或 `failed`。建议间隔 2–3 秒，不要高频请求。

严格命中示例：

```json
{
  "query_id": "8ec0c71c-e6dd-4abf-8f66-e0f72370478d",
  "status": "succeeded",
  "source": "strict_id_chain",
  "data": {
    "canonical_douyin_id": "cheng2320225",
    "douyin_id": "cheng2320225",
    "nickname": "查到的昵称",
    "avatar_url": "https://example.invalid/avatar.jpeg",
    "fans_count": 34,
    "provider": "douyin_search",
    "matched_id_type": "unique_id"
  },
  "candidates": null,
  "error_code": null,
  "error_detail": null,
  "input_mode": "id",
  "resolved_as": "id",
  "resolution_path": "chanmama_miss_douyin_strict_id_hit"
}
```

当蝉妈妈直接严格命中时，`provider` 为 `chanmama`，`resolution_path` 为 `chanmama_strict_id_hit`。

两边都没有严格命中：

```json
{
  "query_id": "8ec0c71c-e6dd-4abf-8f66-e0f72370478d",
  "status": "not_found",
  "source": "strict_id_chain",
  "data": null,
  "candidates": null,
  "error_code": "not_found",
  "error_detail": "strict_id_not_found_in_chanmama_or_douyin",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "strict_id_not_found"
}
```

任务不存在返回 HTTP `404`；`query_id` 格式错误返回 HTTP `400`；请求体不符合 schema 返回 HTTP `422`。上游或登录状态异常会进入 `failed`，调用方应记录 `error_code` 和 `error_detail`。

## PowerShell 示例

```powershell
$baseUrl = "http://127.0.0.1:8000"
$task = Invoke-RestMethod `
  -Method Post `
  -Uri "$baseUrl/api/v1/strict-profile-search/by-id" `
  -ContentType "application/json" `
  -Body '{"douyin_id":"cheng2320225"}'

do {
  Start-Sleep -Seconds 3
  $result = Invoke-RestMethod "$baseUrl/api/v1/strict-profile-search/$($task.query_id)"
} while ($result.status -in @("pending", "running"))

$result
```

调用方只应在 `status == "succeeded"` 时读取 `data`，并可再次断言 `data.douyin_id` 与规范化后的请求目标一致。该接口不会返回候选供调用方挑选。
