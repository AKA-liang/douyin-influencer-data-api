"use strict";

const MODES = {
  strict: {
    label: "严格 ID",
    resultTitle: "严格 ID 结果",
    hint: "蝉妈妈严格命中失败后，将自动使用抖音严格兜底。",
    endpoint: "/api/v1/strict-profile-search/by-id",
    isAsync: true,
  },
  sales: {
    label: "轻量销量",
    resultTitle: "轻量销量结果",
    hint: "仅在搜索候选与最终详情均严格匹配后，查询真实 30 天销量。",
    endpoint: "/api/v1/influencer-sales-summary/by-id",
    isAsync: false,
  },
};

const TERMINAL_STATUSES = new Set(["succeeded", "partial", "failed", "not_found"]);
const STATUS_LABELS = {
  pending: "等待处理",
  running: "查询中",
  succeeded: "成功",
  partial: "部分成功",
  failed: "失败",
  not_found: "未找到",
};
const MAX_POLL_ATTEMPTS = 100;
const POLL_INTERVAL_MS = 3000;

const state = {
  mode: "strict",
  currentQueryId: null,
  pollTimer: null,
  pollAttempts: 0,
  requestVersion: 0,
  lastResponse: null,
};

const qs = (selector) => document.querySelector(selector);
const qsa = (selector) => Array.from(document.querySelectorAll(selector));

const els = {
  form: qs("#queryForm"),
  input: qs("#queryInput"),
  queryLabel: qs("#queryLabel"),
  queryHint: qs("#queryHint"),
  modeButtons: qsa(".mode-button"),
  submitButton: qs("#submitButton"),
  healthText: qs("#healthText"),
  statusBadge: qs("#statusBadge"),
  queryIdText: qs("#queryIdText"),
  sourceText: qs("#sourceText"),
  modeText: qs("#modeText"),
  resolvedText: qs("#resolvedText"),
  pathText: qs("#pathText"),
  snapshotText: qs("#snapshotText"),
  resultTitle: qs("#resultTitle"),
  profileSummary: qs("#profileSummary"),
  jsonOutput: qs("#jsonOutput"),
  copyJsonButton: qs("#copyJsonButton"),
  examples: qsa("[data-example]"),
};

init();

function init() {
  els.form.addEventListener("submit", handleSubmit);
  els.copyJsonButton.addEventListener("click", copyJson);

  els.modeButtons.forEach((button) => {
    button.addEventListener("click", () => setMode(button.dataset.mode));
  });

  els.examples.forEach((button) => {
    button.addEventListener("click", () => {
      setMode(button.dataset.exampleMode || state.mode);
      els.input.value = button.dataset.example || "";
      els.input.focus();
    });
  });

  updateModeUI();
  checkHealth();
}

function setMode(mode) {
  if (!MODES[mode] || mode === state.mode) {
    return;
  }

  stopPolling();
  setBusy(false);
  state.mode = mode;
  state.currentQueryId = null;
  state.lastResponse = null;
  updateModeUI();
  renderIdle();
}

function updateModeUI() {
  const config = MODES[state.mode];
  els.modeButtons.forEach((button) => {
    const active = button.dataset.mode === state.mode;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-checked", String(active));
  });
  els.queryLabel.textContent = config.label + " 查询值";
  els.queryHint.textContent = config.hint;
  els.modeText.textContent = config.label;
  els.resultTitle.textContent = config.resultTitle;
}

async function handleSubmit(event) {
  event.preventDefault();
  const lookupValue = els.input.value.trim();
  if (!lookupValue) {
    els.input.focus();
    return;
  }

  stopPolling();
  const requestVersion = state.requestVersion;
  const config = MODES[state.mode];
  setBusy(true);
  renderLoading();

  try {
    const response = await postJson(config.endpoint, { douyin_id: lookupValue });
    if (requestVersion !== state.requestVersion) {
      return;
    }

    renderResponse(response);
    if (config.isAsync && !TERMINAL_STATUSES.has(response.status)) {
      const queryId = response.query_id;
      if (!queryId) {
        throw new Error("严格 ID 接口未返回 query_id");
      }
      state.currentQueryId = queryId;
      scheduleStrictPoll(queryId, requestVersion);
      return;
    }
  } catch (error) {
    if (requestVersion === state.requestVersion) {
      renderError(error);
    }
  }

  if (requestVersion === state.requestVersion) {
    setBusy(false);
  }
}

function scheduleStrictPoll(queryId, requestVersion) {
  if (requestVersion !== state.requestVersion) {
    return;
  }
  state.pollTimer = window.setTimeout(
    () => pollStrictResult(queryId, requestVersion),
    POLL_INTERVAL_MS,
  );
}

async function pollStrictResult(queryId, requestVersion) {
  if (requestVersion !== state.requestVersion) {
    return;
  }

  state.pollAttempts += 1;
  try {
    const response = await getJson(
      "/api/v1/strict-profile-search/" + encodeURIComponent(queryId),
    );
    if (requestVersion !== state.requestVersion) {
      return;
    }

    renderResponse(response);
    if (TERMINAL_STATUSES.has(response.status)) {
      state.pollTimer = null;
      setBusy(false);
      return;
    }

    if (state.pollAttempts >= MAX_POLL_ATTEMPTS) {
      state.pollTimer = null;
      setBusy(false);
      renderError("轮询超时，任务仍可通过 query_id 查询。");
      return;
    }

    scheduleStrictPoll(queryId, requestVersion);
  } catch (error) {
    if (requestVersion === state.requestVersion) {
      state.pollTimer = null;
      setBusy(false);
      renderError(error);
    }
  }
}

function stopPolling() {
  if (state.pollTimer !== null) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  state.pollAttempts = 0;
  state.requestVersion += 1;
}

function renderIdle() {
  els.statusBadge.className = "status-badge idle";
  els.statusBadge.textContent = "待查询";
  els.queryIdText.textContent = "暂无任务";
  els.sourceText.textContent = "--";
  els.resolvedText.textContent = "--";
  els.pathText.textContent = "--";
  els.snapshotText.textContent = "--";
  els.profileSummary.className = "profile-summary empty-state";
  els.profileSummary.innerHTML = "<span>输入查询值后开始验证</span>";
  els.jsonOutput.textContent = "{}";
}

function renderLoading() {
  const isStrict = state.mode === "strict";
  els.statusBadge.className = "status-badge running";
  els.statusBadge.textContent = "查询中";
  els.queryIdText.textContent = isStrict ? "正在创建任务…" : "同步请求";
  els.sourceText.textContent = isStrict ? "strict_id_chain" : "live";
  els.resolvedText.textContent = "--";
  els.pathText.textContent = isStrict ? "chanmama_then_douyin" : "strict_sales_lookup";
  els.snapshotText.textContent = "--";
  els.profileSummary.className = "profile-summary empty-state is-loading";
  els.profileSummary.innerHTML = "<span>正在进行严格身份校验…</span>";
  els.jsonOutput.textContent = "{}";
}

function renderResponse(response) {
  state.lastResponse = response;
  state.currentQueryId = response.query_id || state.currentQueryId;
  els.jsonOutput.textContent = JSON.stringify(response, null, 2);
  renderStatus(response);
  renderProfile(response);
}

function renderStatus(response) {
  const status = response.status || "failed";
  els.statusBadge.className = "status-badge " + status;
  els.statusBadge.textContent = STATUS_LABELS[status] || status;
  els.queryIdText.textContent = response.query_id || (
    state.mode === "sales" ? "同步请求" : state.currentQueryId || "暂无任务"
  );
  els.sourceText.textContent = response.source || "--";
  els.modeText.textContent = MODES[state.mode].label;
  els.resolvedText.textContent = response.resolved_as || "--";
  els.pathText.textContent = response.resolution_path || "--";
  els.snapshotText.textContent = response.snapshot_date || "--";
}

function renderProfile(response) {
  const data = response.data;
  if (!data) {
    let message = "暂时没有可展示的数据。";
    if (response.status === "pending" || response.status === "running") {
      message = "任务已提交，正在严格校验目标 ID…";
    } else if (response.status === "not_found") {
      message = "未找到与输入 ID 严格一致的达人。";
    } else if (response.error_detail) {
      message = response.error_detail;
    }
    els.profileSummary.className = "profile-summary empty-state";
    els.profileSummary.innerHTML =
      '<div><strong class="empty-title">' +
      escapeHtml(STATUS_LABELS[response.status] || "查询结果") +
      "</strong><span>" +
      escapeHtml(message) +
      "</span></div>";
    return;
  }

  const nickname = data.nickname || data.name || "未知昵称";
  const douyinId =
    data.canonical_douyin_id ||
    data.douyin_id ||
    data.unique_id ||
    data.short_id ||
    data.sec_uid ||
    "--";
  const metrics = buildMetrics(data, response);

  els.profileSummary.className = "profile-summary";
  els.profileSummary.innerHTML =
    renderAvatar(data.avatar_url || data.avatar || "", nickname) +
    '<div class="profile-identity">' +
    "<strong>" +
    escapeHtml(nickname) +
    "</strong>" +
    '<span class="profile-id">' +
    escapeHtml(douyinId) +
    "</span>" +
    '<span class="identity-note">' +
    escapeHtml(identityNote(data, response)) +
    "</span>" +
    "</div>" +
    '<div class="metric-grid">' +
    metrics.map((metric) => renderMetric(metric.label, metric.value, metric.emphasis)).join("") +
    "</div>";

  const image = els.profileSummary.querySelector("img");
  if (image) {
    image.addEventListener("error", () => {
      image.hidden = true;
      const fallback = image.parentElement.querySelector(".avatar-fallback");
      if (fallback) {
        fallback.hidden = false;
      }
    });
  }
}

function buildMetrics(data, response) {
  const metrics = [];
  if (data.fans_count !== null && data.fans_count !== undefined) {
    metrics.push({ label: "粉丝", value: formatNumber(data.fans_count) });
  }

  if (state.mode === "sales" || data.sales_volume_text !== undefined) {
    const days = data.request_window && data.request_window.range_days;
    metrics.push({
      label: days ? String(days) + " 天销量" : "30 天销量",
      value: data.sales_volume_text || "--",
      emphasis: true,
    });
    metrics.push({
      label: "统计窗口",
      value: formatRequestWindow(data.request_window),
    });
  } else {
    metrics.push({
      label: "命中来源",
      value: data.provider || response.source || "--",
    });
    metrics.push({
      label: "命中字段",
      value: matchedIdTypeLabel(data.matched_id_type) || "--",
    });
  }
  return metrics;
}

function identityNote(data, response) {
  if (state.mode === "sales") {
    return "基础资料与销量均来自同一严格匹配达人";
  }
  const provider = data.provider || response.source;
  return provider ? "严格校验通过 · " + provider : "严格校验通过";
}

function renderAvatar(url, alt) {
  const fallback =
    '<span class="avatar-fallback"' +
    (url ? " hidden" : "") +
    ">" +
    escapeHtml(String(alt || "?").slice(0, 1).toUpperCase()) +
    "</span>";
  const image = url
    ? '<img src="' +
      escapeAttribute(url) +
      '" alt="' +
      escapeAttribute(alt) +
      '" loading="eager" />'
    : "";
  return '<div class="avatar-frame">' + image + fallback + "</div>";
}

function renderMetric(label, value, emphasis) {
  return (
    '<div class="metric' +
    (emphasis ? " metric-emphasis" : "") +
    '"><span>' +
    escapeHtml(label) +
    "</span><strong>" +
    escapeHtml(value === null || value === undefined ? "--" : value) +
    "</strong></div>"
  );
}

function formatRequestWindow(windowValue) {
  if (!windowValue) {
    return "--";
  }
  if (typeof windowValue === "string") {
    return windowValue;
  }
  const start = windowValue.start_date || "--";
  const end = windowValue.end_date || "--";
  const days = windowValue.range_days ? "（" + windowValue.range_days + " 天）" : "";
  return start + " 至 " + end + days;
}

function matchedIdTypeLabel(value) {
  const labels = {
    unique_id: "抖音号",
    short_id: "数字短号",
    sec_uid: "sec_uid",
    author_id: "达人 ID",
  };
  return value ? labels[value] || value : null;
}

async function checkHealth() {
  try {
    const health = await getJson("/health");
    const parts = [
      "API " + (health.status === "ok" ? "ok" : health.status || "unknown"),
      "DB " + (health.database || "unknown"),
      "Redis " + (health.redis || "unknown"),
    ];
    if (health.chanmama_auth) {
      parts.push("认证 " + health.chanmama_auth);
    }
    els.healthText.textContent = parts.join(" · ");
  } catch (error) {
    els.healthText.textContent = "API 未连接";
  }
}

function renderError(error) {
  const backend = error && typeof error === "object" ? error.responseData : null;
  const detail = backend && (backend.error_detail || backend.detail);
  const message =
    typeof error === "string"
      ? error
      : detail || (error && error.message) || "请求失败";
  const errorCode =
    (backend && backend.error_code) ||
    (error && error.status ? "http_" + error.status : "frontend_error");
  renderResponse({
    status: "failed",
    source: state.mode === "strict" ? "strict_id_chain" : "live",
    error_code: String(errorCode),
    error_detail: typeof message === "string" ? message : JSON.stringify(message),
    input_mode: "id",
    resolution_path: "failed",
  });
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return readJsonResponse(response);
}

async function getJson(url) {
  const response = await fetch(url, { cache: "no-store" });
  return readJsonResponse(response);
}

async function readJsonResponse(response) {
  const text = await response.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch (error) {
    data = { detail: text };
  }

  if (!response.ok) {
    const message = data.error_detail || data.detail || "HTTP " + response.status;
    const error = new Error(
      typeof message === "string" ? message : JSON.stringify(message),
    );
    error.status = response.status;
    error.responseData = data;
    throw error;
  }
  return data;
}

function setBusy(isBusy) {
  els.submitButton.disabled = isBusy;
  els.modeButtons.forEach((button) => {
    button.disabled = isBusy;
  });
  setButtonLabel(els.submitButton, isBusy ? "查询中…" : "查询");
}

async function copyJson() {
  const text = JSON.stringify(state.lastResponse || {}, null, 2);
  try {
    await navigator.clipboard.writeText(text);
    setButtonLabel(els.copyJsonButton, "已复制");
  } catch (error) {
    setButtonLabel(els.copyJsonButton, "复制失败");
  }
  window.setTimeout(() => {
    setButtonLabel(els.copyJsonButton, "复制 JSON");
  }, 1200);
}

function setButtonLabel(button, text) {
  const label = button.querySelector("[data-button-label]");
  if (label) {
    label.textContent = text;
  }
}

function formatNumber(value) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return String(value);
  }
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(number);
}

function escapeHtml(value) {
  return String(value === null || value === undefined ? "" : value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll(String.fromCharCode(96), "&#096;");
}
