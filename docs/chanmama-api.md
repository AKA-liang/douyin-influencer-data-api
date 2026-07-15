# 蝉妈妈达人查询 API 接口文档

本文面向开发部局域网调用方。当前服务无 API 鉴权，只适合开发部内网测试，不要暴露到公网。

## 1. 基本信息

| 项目 | 地址 |
| --- | --- |
| Base URL | `http://192.168.168.157:8000` |
| 验证台 | `http://192.168.168.157:8000/` |
| OpenAPI/Swagger | `http://192.168.168.157:8000/docs` |
| 健康检查 | `http://192.168.168.157:8000/health` |

所有 `POST` 请求都使用 JSON：

```http
Content-Type: application/json
```

推荐调用流程：

```text
提交查询
  -> 如果直接返回 succeeded/partial/not_found/failed：流程结束
  -> 如果返回 pending/running：每 2 秒轮询 GET /api/v1/influencer-queries/{query_id}
  -> 如果返回 needs_confirmation：展示 candidates，让用户选择 candidate_id
  -> POST /api/v1/influencer-queries/{query_id}/confirm
  -> 继续轮询同一个 query_id
```

终态：

```text
succeeded / partial / needs_confirmation / not_found / failed
```

`needs_confirmation` 是“等待用户确认候选”，不是采集失败。

## 2. 查询入口怎么选

| 场景 | 推荐接口 | 说明 |
| --- | --- | --- |
| 外部项目只传一个字符串 | `POST /api/v1/influencer-queries/resolve` | 推荐默认使用。先判断是否像 ID，像 ID 先按 ID 查，查不到再按昵称搜。 |
| 明确是抖音号、sec_uid、short_id、主页 URL、短链 | `POST /api/v1/influencer-queries/by-id` | 严格 ID 查询。查不到直接 `not_found`，不返回候选。 |
| 明确是昵称或搜索词 | `POST /api/v1/influencer-queries/by-nickname` | 可能自动命中，也可能返回候选确认。 |
| 只需要抖音号、昵称、粉丝、30 天带货销量 | `POST /api/v1/influencer-sales-summary/by-id` | 同步实时轻量查询，只支持 ID 严格匹配，不入库、不缓存。 |
| 旧调用方兼容 | `POST /api/v1/influencer-queries` | 等同 `/resolve`。 |

建议外部项目默认调用 `/resolve`，除非业务上已经明确区分 ID 和昵称。

## 3. 输入规则

所有提交查询接口请求体一致：

```json
{
  "douyin_id": "PXJ.666888"
}
```

`douyin_id` 支持：

| 输入 | 示例 | `/resolve` 行为 |
| --- | --- | --- |
| 纯数字短号 | `45997544711` | 先按 ID 查。 |
| 字母数字 ID | `renyixu1989` | 先按 ID 查。 |
| 自定义抖音号 | `PXJ.666888`、`abc_123`、`hello-world` | 先按 ID 查。 |
| 带 `@` 的 ID | `@PXJ.666888` | 去掉 `@` 后先按 ID 查。 |
| 抖音主页 URL | `https://www.douyin.com/user/MS4wLj...` | 提取 ID 后查询。 |
| 抖音短链 | `https://v.douyin.com/xxxx/` | 尝试展开后查询。 |
| 昵称/搜索词 | `旭旭宝宝`、`宝宝` | 按昵称搜索。 |

ID 查询命中会直接采集或返回缓存；ID 查询未命中时，只有 `/resolve` 会继续降级为昵称搜索。

## 4. 通用响应字段

提交查询、轮询、候选确认接口都返回同一类结构：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `query_id` | string | 本次查询 ID，用于轮询和确认候选。 |
| `status` | string | 查询状态。 |
| `source` | string | `cache` 或 `scrape`。 |
| `snapshot_date` | string/null | 数据快照日期，格式 `YYYY-MM-DD`。 |
| `data` | object/null | 达人数据。未完成、未找到、等待确认时可能为空。 |
| `candidates` | array/null | 候选达人列表，仅 `needs_confirmation` 时返回。 |
| `completeness` | number/null | 完整度，0-100。 |
| `error_code` | string/null | 错误码。 |
| `error_detail` | string/null | 错误详情。 |
| `resolution_path` | string/null | 解析路径。 |
| `input_mode` | string/null | `resolve`、`id`、`nickname`。 |
| `resolved_as` | string/null | 最终按 `id` 还是 `nickname` 解析。 |

## 5. 状态说明

| status | 是否终态 | 说明 |
| --- | --- | --- |
| `pending` | 否 | 任务已提交，等待 worker。 |
| `running` | 否 | 正在采集。 |
| `succeeded` | 是 | 成功，`data` 可用。 |
| `partial` | 是 | 部分成功，`data` 通常可用，但部分字段或 section 可能缺失。 |
| `needs_confirmation` | 是/等待用户操作 | 需要用户确认候选。 |
| `not_found` | 是 | 未找到达人。 |
| `failed` | 是 | 失败，看 `error_code` 和 `error_detail`。 |

## 6. source 和 resolution_path

### source

| source | 说明 |
| --- | --- |
| `cache` | 命中当天缓存，没有重新访问蝉妈妈。 |
| `scrape` | 新建或复用采集任务。 |

### resolution_path

| 值 | 说明 |
| --- | --- |
| `cache_hit` | 命中缓存。 |
| `id_hit` | 按 ID 命中。 |
| `nickname_hit` | 按昵称自动命中。 |
| `id_miss_nickname_hit` | 混合查询先 ID 未命中，再昵称自动命中。 |
| `nickname_candidates` | 昵称查询返回候选。 |
| `id_miss_nickname_candidates` | 混合查询 ID 未命中，再昵称返回候选。 |
| `nickname_confirmed` | 用户确认候选后采集。 |
| `not_found` | 未找到。 |
| `low_quality_partial` | 低完整度 partial，当天缓存以避免反复采集。 |
| `failed` | 失败。 |

## 7. 候选字段

当 `status=needs_confirmation` 时，`candidates` 示例：

```json
[
  {
    "candidate_id": "qPG2us6xDKrltIPPX8jQHA",
    "nickname": "笑笑小百货",
    "avatar_url": "https://...",
    "canonical_douyin_id": "PXJ.666888",
    "fans_count": 1488544,
    "bio": "感谢抖音正能量平台...",
    "category_tags": ["穿搭", "图书教育"],
    "score": 114
  }
]
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `candidate_id` | 达人查询平台 author_id，确认接口要传这个。 |
| `nickname` | 候选昵称。 |
| `avatar_url` | 头像。 |
| `canonical_douyin_id` | 候选的抖音号/唯一标识。 |
| `fans_count` | 粉丝数。 |
| `bio` | 简介。 |
| `category_tags` | 标签。 |
| `score` | 本服务计算的匹配分。 |

候选确认是幂等的：同一个 `query_id` 重复确认同一个 `candidate_id`，会返回当前任务状态或最终数据，不会再报 `query_not_confirmable`。

## 8. 达人数据字段

`data` 保留兼容顶层字段，同时新增 `sections` 和 `_meta`。

### 8.1 顶层字段

| 字段 | 说明 |
| --- | --- |
| `nickname` | 昵称。 |
| `avatar_url` | 头像。 |
| `bio` | 简介。 |
| `verified` | 是否认证。 |
| `verification_reason` | 认证说明。 |
| `category_tags` | 分类标签。 |
| `fans_count` | 粉丝数。 |
| `following_count` | 关注数。 |
| `total_likes_received` | 获赞数。 |
| `total_videos` | 作品数。 |
| `avg_video_views` | 平均播放。 |
| `avg_video_likes` | 平均点赞。 |
| `avg_video_comments` | 平均评论。 |
| `avg_video_shares` | 平均分享。 |
| `total_live_sessions` | 直播场次。 |
| `avg_live_viewers` | 平均观看。 |
| `peak_live_viewers` | 峰值观看。 |
| `avg_live_duration_minutes` | 平均直播时长。 |
| `total_products` | 带货商品数。 |
| `total_gmv` | GMV。 |
| `avg_gmv_per_live` | 场均 GMV。 |
| `conversion_rate` | 转化率。 |
| `audience_gender_male_pct` | 男性占比。 |
| `audience_gender_female_pct` | 女性占比。 |
| `audience_age_distribution` | 年龄分布。 |
| `audience_top_cities` | 城市分布。 |
| `estimated_fee_range` | 预估报价。 |
| `recent_brands` | 近期品牌。 |
| `recent_videos` | 近期视频列表。 |

所有字段都应按 Optional 处理。蝉妈妈权限、达人类型、接口状态不同，字段可能为 `null`、`0` 或缺失。

### 8.2 sections

```json
{
  "sections": {
    "basic": {},
    "live": {},
    "video": {},
    "commerce": {},
    "fans": {},
    "ad": {},
    "diagnosis": {}
  }
}
```

| section | 说明 |
| --- | --- |
| `basic` | 基础分析：账号信息、标签、排行、基础趋势等。 |
| `live` | 直播分析：直播趋势、直播记录、观看、转化等。 |
| `video` | 视频分析：视频汇总、图表、视频记录、近期视频。 |
| `commerce` | 带货分析：商品数、直播/视频带货、销量、销售额、品类、品牌、商品记录。 |
| `fans` | 粉丝分析：性别、年龄、城市、省份、粉丝团等。 |
| `ad` | 投放分析：千川、直播投放、商品投放、素材记录。 |
| `diagnosis` | 达人诊断：类目、能力、排行、AI 总结/建议等。 |

带货 section 示例：

```json
{
  "sections": {
    "commerce": {
      "product_count": 6,
      "live_product_count": 0,
      "video_product_count": 6,
      "sales_volume": 250,
      "sales_volume_text": "0-250",
      "sales_amount": 5000,
      "category_count": 4,
      "brand_count": 5,
      "top_category": "日用百货",
      "top_brand": "Kuruyi/酷如意",
      "business_charts": {
        "room_chart": [],
        "aweme_chart": [],
        "amount_chart": [],
        "volume_chart": []
      },
      "product_records": []
    }
  }
}
```

### 8.3 _meta

```json
{
  "_meta": {
    "schema_version": 2,
    "request_window": {
      "range_days": 30,
      "start_date": "2026-06-03",
      "end_date": "2026-07-02"
    },
    "section_status": {
      "commerce": {
        "status": "partial",
        "ok_count": 6,
        "total": 7,
        "endpoints": {
          "business_overview": {
            "ok": true,
            "path": "/v5/author/detail/businessOverview",
            "error": null
          }
        }
      }
    }
  }
}
```

说明：

- `schema_version=2` 表示增强版快照，包含 `sections`。
- `request_window` 当前固定最近 30 天，结束日期为昨天。
- `section_status` 用于解释某个 Tab 为什么缺字段。
- 某个 section 是 `partial` 不代表整个查询失败，只表示该 Tab 有部分接口失败、无权限或空数据。

## 9. 接口详情

### 9.1 健康检查

```http
GET /health
```

示例：

```bash
curl http://192.168.168.157:8000/health
```

响应：

```json
{
  "status": "ok",
  "browser": "stopped",
  "database": "ok",
  "redis": "ok",
  "chanmama_auth": "cached"
}
```

`chanmama_auth` 只表示达人查询登录态缓存状态，健康检查不会主动登录。真正查询时会自动刷新登录态。

### 9.2 混合查询

```http
POST /api/v1/influencer-queries/resolve
```

示例：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-queries/resolve \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"PXJ.666888\"}"
```

缓存命中响应示例：

```json
{
  "query_id": "41641a7c-4d2d-4aff-922a-b0f2244bffd3",
  "status": "partial",
  "source": "cache",
  "snapshot_date": "2026-07-03",
  "data": {
    "nickname": "笑笑小百货",
    "canonical_douyin_id": "PXJ.666888",
    "fans_count": 1488544,
    "total_products": 193,
    "sections": {},
    "_meta": {}
  },
  "candidates": null,
  "completeness": 57.1,
  "error_code": null,
  "error_detail": null,
  "resolution_path": "cache_hit",
  "input_mode": "resolve",
  "resolved_as": "nickname"
}
```

需要采集响应示例：

```json
{
  "query_id": "7a7215d2-9b51-4f7b-875c-5dc3cf4d8198",
  "status": "pending",
  "source": "scrape",
  "snapshot_date": null,
  "data": null,
  "candidates": null,
  "completeness": null,
  "error_code": null,
  "error_detail": null,
  "resolution_path": null,
  "input_mode": "resolve",
  "resolved_as": null
}
```

### 9.3 ID 精确查询

```http
POST /api/v1/influencer-queries/by-id
```

示例：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-queries/by-id \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"renyixu1989\"}"
```

说明：

- 只按 ID 查询。
- 查不到返回 `not_found`。
- 不返回候选，不降级昵称。

### 9.4 昵称查询

```http
POST /api/v1/influencer-queries/by-nickname
```

示例：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-queries/by-nickname \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"宝宝\"}"
```

候选响应示例：

```json
{
  "query_id": "923b9a90-d29d-4cc5-8b5f-b04d12ca57f5",
  "status": "needs_confirmation",
  "source": "scrape",
  "snapshot_date": "2026-07-03",
  "data": null,
  "candidates": [
    {
      "candidate_id": "author_id_1",
      "nickname": "宝宝",
      "avatar_url": "https://...",
      "canonical_douyin_id": "baby001",
      "fans_count": 123456,
      "bio": "达人简介",
      "category_tags": ["母婴"],
      "score": 120
    }
  ],
  "completeness": null,
  "error_code": null,
  "error_detail": null,
  "resolution_path": "nickname_candidates",
  "input_mode": "nickname",
  "resolved_as": "nickname"
}
```

### 9.5 旧兼容查询

```http
POST /api/v1/influencer-queries
```

行为等同：

```http
POST /api/v1/influencer-queries/resolve
```

### 9.6 轮询查询结果

```http
GET /api/v1/influencer-queries/{query_id}
```

示例：

```bash
curl http://192.168.168.157:8000/api/v1/influencer-queries/7a7215d2-9b51-4f7b-875c-5dc3cf4d8198
```

建议每 2 秒轮询一次，直到：

```text
succeeded / partial / needs_confirmation / not_found / failed
```

### 9.7 确认候选

```http
POST /api/v1/influencer-queries/{query_id}/confirm
```

请求体：

```json
{
  "candidate_id": "author_id_1"
}
```

示例：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-queries/923b9a90-d29d-4cc5-8b5f-b04d12ca57f5/confirm \
  -H "Content-Type: application/json" \
  -d "{\"candidate_id\":\"author_id_1\"}"
```

响应：

```json
{
  "query_id": "923b9a90-d29d-4cc5-8b5f-b04d12ca57f5",
  "status": "pending",
  "source": "scrape",
  "snapshot_date": null,
  "data": null,
  "candidates": null,
  "completeness": null,
  "error_code": null,
  "error_detail": null,
  "resolution_path": "nickname_confirmed",
  "input_mode": "nickname",
  "resolved_as": "nickname"
}
```

幂等规则：

- 第一次确认：进入采集。
- 重复确认同一个候选：返回当前任务状态或最终数据，不报错。
- 确认不同候选：`409 different_candidate_already_selected`。
- 候选跨天：`409 confirmation_expired`。
- 非候选 ID：`400 invalid_candidate`。

### 9.8 最新资料

```http
GET /api/v1/influencers/{douyin_id}/latest
```

示例：

```bash
curl http://192.168.168.157:8000/api/v1/influencers/PXJ.666888/latest
```

说明：

- 只读接口，不触发采集。
- 优先返回最近一次 snapshot 的完整 `data`。
- 没有历史数据返回 404。

响应：

```json
{
  "canonical_douyin_id": "PXJ.666888",
  "data": {
    "nickname": "笑笑小百货",
    "sections": {},
    "_meta": {}
  },
  "snapshot_date": "2026-07-03",
  "is_today": true,
  "stale_days": 0,
  "completeness": 57.1
}
```

### 9.9 轻量带货销量查询

```http
POST /api/v1/influencer-sales-summary/by-id
```

用途：

- 只查一次，不入库、不缓存、不创建异步任务。
- 只支持 ID 严格匹配。
- 不支持昵称搜索，不返回候选。
- 只返回抖音号、昵称、粉丝数、30 天带货销量区间。

请求：

```json
{
  "douyin_id": "920635906"
}
```

示例：

```bash
curl -X POST http://192.168.168.157:8000/api/v1/influencer-sales-summary/by-id \
  -H "Content-Type: application/json" \
  -d "{\"douyin_id\":\"920635906\"}"
```

成功响应：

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

未找到响应：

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

字段说明：

| 字段 | 说明 |
| --- | --- |
| `data.canonical_douyin_id` | 严格匹配到的抖音号/唯一标识。 |
| `data.douyin_id` | 同 `canonical_douyin_id`，方便调用方使用直观字段名。 |
| `data.nickname` | 达人昵称。 |
| `data.fans_count` | 粉丝数。 |
| `data.sales_volume_text` | 最近 30 天带货销量真实区间，如 `1000-2500`。 |
| `data.request_window` | 采集时间窗，最近 30 天，结束日期为昨天。 |

注意：`sales_volume_text` 只使用蝉妈妈真实区间字段，不使用 `total_volume_text_cmm_ind` 这类平台指数。因此截图里 `1000-2500` 会返回 `1000-2500`，不会返回旁边的 `416.37`。

## 10. 错误码

| error_code / detail | 说明 | 建议处理 |
| --- | --- | --- |
| `login_failed` | 达人查询接口登录失败。 | 联系维护人员检查账号密码或账号状态。 |
| `captcha_required` | 触发验证码。 | 人工处理达人查询账号状态。 |
| `upstream_unreachable` | 达人查询接口不可达或返回异常。 | 稍后重试；持续失败联系维护人员。 |
| `not_found` | 未找到达人。 | 检查输入；`by-id` 不会返回候选。 |
| `extraction_failed` | 采集解析失败。 | 联系维护人员检查接口变化。 |
| `task_timeout` | 任务超过 10 分钟未完成。 | 重试或联系维护人员。 |
| `lock_timeout` | 同目标采集锁等待超时。 | 稍后重试。 |
| `invalid_candidate` | 传入的 candidate_id 不在候选列表里。 | 使用 `needs_confirmation` 返回的 candidate_id。 |
| `different_candidate_already_selected` | 该 query 已确认过另一个候选。 | 重新发起查询。 |
| `confirmation_expired` | 候选确认跨天过期。 | 重新发起查询。 |

## 11. JavaScript 示例

```javascript
const BASE_URL = "http://192.168.168.157:8000";

async function postJson(path, body) {
  const res = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || data.error_detail || res.statusText);
  return data;
}

async function getJson(path) {
  const res = await fetch(`${BASE_URL}${path}`);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || data.error_detail || res.statusText);
  return data;
}

async function queryInfluencer(value) {
  let result = await postJson("/api/v1/influencer-queries/resolve", {
    douyin_id: value,
  });

  while (["pending", "running"].includes(result.status)) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    result = await getJson(`/api/v1/influencer-queries/${result.query_id}`);
  }

  if (result.status === "needs_confirmation") {
    return {
      needConfirm: true,
      queryId: result.query_id,
      candidates: result.candidates,
    };
  }

  return result;
}

async function confirmCandidate(queryId, candidateId) {
  let result = await postJson(`/api/v1/influencer-queries/${queryId}/confirm`, {
    candidate_id: candidateId,
  });

  while (["pending", "running"].includes(result.status)) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    result = await getJson(`/api/v1/influencer-queries/${result.query_id}`);
  }

  return result;
}
```

## 12. Python 示例

```python
import time
import requests

BASE_URL = "http://192.168.168.157:8000"
TERMINAL = {"succeeded", "partial", "needs_confirmation", "not_found", "failed"}


def post_json(path, payload):
    response = requests.post(f"{BASE_URL}{path}", json=payload, timeout=30)
    response.raise_for_status()
    return response.json()


def get_json(path):
    response = requests.get(f"{BASE_URL}{path}", timeout=30)
    response.raise_for_status()
    return response.json()


def query_influencer(value):
    result = post_json("/api/v1/influencer-queries/resolve", {"douyin_id": value})
    while result["status"] not in TERMINAL:
        time.sleep(2)
        result = get_json(f"/api/v1/influencer-queries/{result['query_id']}")
    return result


def confirm_candidate(query_id, candidate_id):
    result = post_json(
        f"/api/v1/influencer-queries/{query_id}/confirm",
        {"candidate_id": candidate_id},
    )
    while result["status"] not in TERMINAL:
        time.sleep(2)
        result = get_json(f"/api/v1/influencer-queries/{result['query_id']}")
    return result


result = query_influencer("PXJ.666888")
print(result["status"], result.get("data", {}).get("nickname"))
```

## 13. Postman 调用步骤

1. 新建 `POST` 请求：`http://192.168.168.157:8000/api/v1/influencer-queries/resolve`
2. Header 设置：`Content-Type: application/json`
3. Body 选择 raw / JSON：

   ```json
   {
     "douyin_id": "PXJ.666888"
   }
   ```

4. 如果返回 `pending/running`，复制 `query_id`
5. 新建 `GET` 请求：`http://192.168.168.157:8000/api/v1/influencer-queries/{query_id}`
6. 每 2 秒请求一次直到终态
7. 如果返回 `needs_confirmation`，复制候选里的 `candidate_id`
8. 新建 `POST` 请求：`http://192.168.168.157:8000/api/v1/influencer-queries/{query_id}/confirm`
9. Body：

   ```json
   {
     "candidate_id": "候选里的 candidate_id"
   }
   ```

## 14. 推荐联调用例

| 用例 | 接口 | 输入 | 期望 |
| --- | --- | --- | --- |
| 健康检查 | `GET /health` | 无 | `database=ok`、`redis=ok`。 |
| 混合 ID | `POST /resolve` | `PXJ.666888` | 优先按 ID 查，不应要求确认。 |
| 混合 ID | `POST /resolve` | `renyixu1989` | 优先按 ID 查。 |
| 严格 ID | `POST /by-id` | 不存在 ID | 返回 `not_found`，无候选。 |
| 昵称 | `POST /by-nickname` | 明确昵称 | 自动命中或返回候选。 |
| 模糊昵称 | `POST /by-nickname` | `宝宝` | 可能返回 `needs_confirmation`。 |
| 候选确认 | `POST /confirm` | 同一个 candidate_id 重复请求 | 返回当前状态或结果，不报错。 |
| 缓存 | 同一达人当天查两次 | 第二次 `source=cache`。 |
| 最新资料 | `GET /latest` | 已有历史数据的达人 | 返回最新 snapshot，不触发采集。 |
| 轻量销量 | `POST /influencer-sales-summary/by-id` | `920635906` | 返回 `sales_volume_text=1000-2500`，不返回指数值。 |

## 15. 调用方注意事项

- 默认使用 `/resolve` 最省心。
- 所有字段都按 Optional 处理。
- `partial` 通常仍有可用数据，不要简单当失败处理。
- `needs_confirmation` 需要展示候选让用户选。
- `confirm` 重复提交同一候选是安全的。
- 当天缓存会影响测试结果；同一天第二次查同一达人通常不会重新访问蝉妈妈。
- `data.sections.*` 是增强数据，字段会随蝉妈妈权限和接口返回变化。
- `_meta.section_status` 是解释缺字段的首选位置。
- 当前服务无鉴权，只能在开发部局域网内使用。
