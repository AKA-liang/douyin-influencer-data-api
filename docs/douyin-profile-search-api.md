# 抖音平台搜索接口文档

本文档只说明独立抖音搜索接口。它不改变蝉妈妈全量接口、轻量接口的行为；调用方可以在蝉妈妈未命中后，自行调用本接口完成二级验证。

## 接口定位

- 用途：通过抖音网页搜索验证抖音号是否能在抖音平台搜索到，并返回第一位可见用户的基础资料。
- 输入：调用方只需要传抖音号，字段名为 `douyin_id`。
- 输出：返回第一位可见用户资料，并在 `data.verification` 中给出严格校验结果。
- 不返回：销量、带货、蝉妈妈指数、商品数据。
- 不写入：`influencer_daily_snapshots`、`influencer_daily_lookup_results` 等蝉妈妈缓存表。
- 存储位置：独立任务表 `douyin_profile_search_tasks`。

## 接口列表

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/douyin-profile-search/by-id` | 提交抖音号搜索任务。 |
| `GET` | `/api/v1/douyin-profile-search/{query_id}` | 轮询任务结果。 |
| `GET` | `/health/douyin-browser` | 检查容器浏览器 CDP 是否可连。 |

## 推荐调用流程

```text
1. 调用原蝉妈妈全量或轻量接口。
2. 如果原接口命中，直接使用原接口结果。
3. 如果原接口未命中，再调用 POST /api/v1/douyin-profile-search/by-id。
4. 轮询 GET /api/v1/douyin-profile-search/{query_id}。
5. 如果 status=succeeded：
   - data.verification.result=correct：抖音号严格匹配，可以采信。
   - data.verification.result=error：返回了第一位最相似达人，但抖音号不严格一致，由调用方自行决定。
6. 如果 status=not_found：抖音用户搜索页无候选。
7. 如果 status=failed：根据 error_code 处理登录、验证码、浏览器或超时问题。
```

## 提交搜索任务

```http
POST /api/v1/douyin-profile-search/by-id
Content-Type: application/json
```

请求体：

```json
{
  "douyin_id": "Patient_N"
}
```

请求字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `douyin_id` | string | 是 | 抖音号。接口会清理首尾空格和开头 `@`；如果传抖音主页 URL，会尽量抽取用户标识，但业务约定建议只传抖音号。 |

提交成功响应：

```json
{
  "query_id": "a70f24b8-5a32-4983-a7b2-dc4224455458",
  "status": "pending",
  "source": "douyin_search",
  "data": null,
  "candidates": null,
  "error_code": null,
  "error_detail": null,
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": null
}
```

响应字段：

| 字段 | 说明 |
| --- | --- |
| `query_id` | 任务 ID，用于后续轮询。 |
| `status` | 初始为 `pending`。 |
| `source` | 固定为 `douyin_search`。 |
| `input_mode` | 固定为 `id`。 |

## 轮询任务结果

```http
GET /api/v1/douyin-profile-search/{query_id}
```

建议每 2-3 秒轮询一次，直到进入终态。

状态说明：

| status | 是否终态 | 说明 |
| --- | --- | --- |
| `pending` | 否 | 任务已创建，等待 worker 消费。 |
| `running` | 否 | worker 正在使用容器浏览器搜索抖音。 |
| `succeeded` | 是 | 已拿到第一位可见用户资料。是否严格匹配看 `data.verification`。 |
| `not_found` | 是 | 抖音用户搜索页无候选。 |
| `failed` | 是 | 浏览器、登录态、验证码、页面结构或超时异常。 |
| `needs_confirmation` | 是 | 兼容历史状态；当前 by-id 搜索不会因为第一位不匹配而返回该状态。 |

## 成功响应

`status=succeeded` 表示拿到了抖音用户搜索页第一位可见达人，并不等于抖音号严格匹配。严格匹配必须看 `data.verification.result`。

示例：严格匹配成功。

```json
{
  "query_id": "uuid",
  "status": "succeeded",
  "source": "douyin_search",
  "input_mode": "id",
  "resolved_as": "id",
  "resolution_path": "douyin_search_first_candidate_exact_match",
  "data": {
    "canonical_douyin_id": "PXJ.666888",
    "douyin_id": "PXJ.666888",
    "nickname": "示例达人",
    "avatar_url": "https://...",
    "bio": "简介",
    "fans_count": 12345,
    "following_count": null,
    "total_likes_received": 45678,
    "total_videos": null,
    "verified": null,
    "profile_url": "https://www.douyin.com/user/...",
    "sales_volume_text": null,
    "verification": {
      "result": "correct",
      "is_exact_match": true,
      "input_douyin_id": "PXJ.666888",
      "returned_douyin_id": "PXJ.666888",
      "checked_fields": {
        "douyin_id": "PXJ.666888",
        "unique_id": "PXJ.666888",
        "canonical_douyin_id": "PXJ.666888"
      },
      "match_policy": "strict_case_sensitive_symbol",
      "message": "first_result_douyin_id_matches_input"
    }
  },
  "candidates": [
    {
      "candidate_id": "PXJ.666888",
      "nickname": "示例达人",
      "avatar_url": "https://...",
      "canonical_douyin_id": "PXJ.666888",
      "fans_count": 12345,
      "bio": "简介",
      "score": 100,
      "profile_url": "https://www.douyin.com/user/...",
      "unique_id": "PXJ.666888",
      "short_id": null,
      "sec_uid": null
    }
  ],
  "error_code": null,
  "error_detail": null
}
```

示例：第一位达人存在，但抖音号严格校验失败。

```json
{
  "query_id": "a70f24b8-5a32-4983-a7b2-dc4224455458",
  "status": "succeeded",
  "source": "douyin_search",
  "input_mode": "id",
  "resolved_as": "candidate",
  "resolution_path": "douyin_search_first_candidate_mismatch",
  "data": {
    "canonical_douyin_id": "Patient_..",
    "douyin_id": "Patient_..",
    "nickname": "常樂✧",
    "avatar_url": "https://...",
    "bio": "此用户没有填写简介",
    "fans_count": 51,
    "following_count": null,
    "total_likes_received": null,
    "total_videos": null,
    "verified": null,
    "profile_url": null,
    "sales_volume_text": null,
    "verification": {
      "result": "error",
      "is_exact_match": false,
      "input_douyin_id": "Patient_N",
      "returned_douyin_id": "Patient_..",
      "checked_fields": {
        "douyin_id": "Patient_..",
        "unique_id": "Patient_..",
        "canonical_douyin_id": "Patient_.."
      },
      "match_policy": "strict_case_sensitive_symbol",
      "message": "first_result_douyin_id_does_not_match_input"
    }
  },
  "candidates": [
    {
      "candidate_id": "Patient_..",
      "nickname": "常樂✧",
      "avatar_url": "https://...",
      "canonical_douyin_id": "Patient_..",
      "fans_count": 51,
      "bio": "此用户没有填写简介",
      "score": 0,
      "profile_url": null,
      "unique_id": "Patient_..",
      "short_id": null,
      "sec_uid": null
    }
  ],
  "error_code": null,
  "error_detail": null
}
```

## 返回数据字段

`data` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `canonical_douyin_id` | string/null | 本接口识别到的抖音号，优先来自第一位可见用户卡片。 |
| `douyin_id` | string/null | 同 `canonical_douyin_id`，方便调用方直接读取。 |
| `nickname` | string/null | 昵称。 |
| `avatar_url` | string/null | 头像地址，页面能直接取到时返回。 |
| `bio` | string/null | 简介或签名，页面能直接取到时返回。 |
| `fans_count` | number/null | 粉丝数。当前最稳定的基础字段之一。 |
| `following_count` | number/null | 关注数，能直接取到时返回。 |
| `total_likes_received` | number/null | 获赞数，能直接取到时返回。 |
| `total_videos` | number/null | 作品数，能直接取到时返回。 |
| `verified` | boolean/null | 是否认证，能直接取到时返回。 |
| `profile_url` | string/null | 主页 URL，能直接取到时返回。 |
| `sales_volume_text` | null | 固定为 `null`，本接口不提供销量。 |
| `verification` | object | 抖音号严格校验结果。 |

当前稳定目标字段是 `nickname`、`douyin_id`、`fans_count`。其他字段取决于抖音页面或响应是否直接暴露，没有就返回 `null`。

`data.verification` 字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `result` | string | `correct` 或 `error`。 |
| `is_exact_match` | boolean | 是否严格匹配。 |
| `input_douyin_id` | string | 归一化后的输入抖音号。 |
| `returned_douyin_id` | string/null | 第一位达人返回的抖音号。 |
| `checked_fields` | object | 参与校验的字段和值，如 `douyin_id`、`unique_id`、`canonical_douyin_id`。 |
| `match_policy` | string | 固定为 `strict_case_sensitive_symbol`。 |
| `message` | string | 机器可读说明。 |

严格校验规则：归一化后的输入值和返回达人抖音号逐字符完全一致才算匹配；大小写、下划线、点号、短横线等符号都必须一致。

`candidates` 字段：

| 字段 | 说明 |
| --- | --- |
| `candidates` | 最多返回 10 个候选。当前选中的达人始终是第一位候选。 |
| `score` | 仅作展示和调试参考，不作为最终是否匹配依据。最终以 `data.verification` 为准。 |

## 未找到响应

```json
{
  "query_id": "uuid",
  "status": "not_found",
  "source": "douyin_search",
  "data": null,
  "candidates": null,
  "error_code": "not_found",
  "error_detail": "douyin_search_no_candidates",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "douyin_search_not_found"
}
```

## 失败响应

```json
{
  "query_id": "uuid",
  "status": "failed",
  "source": "douyin_search",
  "data": null,
  "candidates": null,
  "error_code": "not_logged_in",
  "error_detail": "not_logged_in: Douyin web session is not logged in",
  "input_mode": "id",
  "resolved_as": null,
  "resolution_path": "failed"
}
```

常见 `error_code`：

| error_code | 含义 | 建议处理 |
| --- | --- | --- |
| `not_logged_in` | 抖音网页登录态失效或未登录。 | 用 noVNC 打开浏览器重新登录后重试。 |
| `captcha_required` | 出现验证码、安全验证或扫码验证。 | 人工处理验证后重试。 |
| `browser_lock_timeout` | 浏览器单并发锁等待超时。 | 稍后重试，或检查是否有长任务卡住。 |
| `browser_unavailable` | CDP 浏览器不可达。 | 检查 `browser` 容器和 `/health/douyin-browser`。 |
| `timeout` | 页面加载或搜索超时。 | 重试；若持续出现，检查网络或页面结构。 |
| `task_timeout` | 任务超过系统任务超时时间。 | 检查 `douyin-worker`、Redis 和浏览器。 |
| `upstream_unreachable` | 其他上游或页面异常。 | 查看 worker 日志。 |

## 健康检查

```http
GET /health/douyin-browser
```

健康响应示例：

```json
{
  "status": "ok",
  "cdp_endpoint": "http://browser:9222",
  "browser": "Chrome/149.0.7827.196",
  "protocol_version": "1.3"
}
```

注意：`status=ok` 只代表 CDP 浏览器容器可连，不代表抖音账号已登录。登录态是否有效只能通过实际搜索任务判断。

## 调用示例

提交任务：

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/douyin-profile-search/by-id" \
  -H "Content-Type: application/json" \
  -d '{"douyin_id":"Patient_N"}'
```

轮询结果：

```bash
curl "http://127.0.0.1:8000/api/v1/douyin-profile-search/a70f24b8-5a32-4983-a7b2-dc4224455458"
```

调用方判断示例：

```js
if (result.status === "succeeded") {
  const verification = result.data?.verification;
  if (verification?.result === "correct") {
    // 抖音号严格一致，可以采信。
  } else {
    // 返回的是第一位最相似达人，但抖音号不严格一致。
    // 调用方自行决定是否展示、人工复核或继续其他策略。
  }
}

if (result.status === "not_found") {
  // 抖音搜索无用户候选。
}

if (result.status === "failed") {
  // 根据 error_code 做重试、登录提示或告警。
}
```

## 运维信息

- `browser`：独立容器浏览器，持久化 profile，用于保存抖音登录态。
- `douyin-worker`：单并发消费 `douyin` 队列，避免多个任务同时抢同一个浏览器。
- noVNC 入口：`http://127.0.0.1:7901/vnc.html`。
- CDP 地址：容器内默认 `http://browser:9222`。

当返回 `not_logged_in` 或 `captcha_required` 时，运营可以通过 noVNC 完成登录或验证，然后重新提交任务。
