const state = {
  mode: "resolve",
  currentQueryId: null,
  pollTimer: null,
  pollKind: null,
  fallbackStartedFor: null,
  lastResponse: null,
  activeSection: "commerce",
  confirmingCandidateId: null,
  history: loadHistory(),
};

const qs = (selector) => document.querySelector(selector);
const qsa = (selector) => Array.from(document.querySelectorAll(selector));

const els = {
  form: qs("#queryForm"),
  input: qs("#queryInput"),
  modeButtons: qsa(".mode-button"),
  submitButton: qs("#submitButton"),
  healthText: qs("#healthText"),
  statusBadge: qs("#statusBadge"),
  statusText: qs("#statusText"),
  queryIdText: qs("#queryIdText"),
  sourceText: qs("#sourceText"),
  inputModeText: qs("#inputModeText") || qs("#modeText"),
  resolvedText: qs("#resolvedText"),
  pathText: qs("#pathText"),
  snapshotText: qs("#snapshotText"),
  completenessText: qs("#completenessText"),
  candidateSection: qs("#candidateSection"),
  candidateCount: qs("#candidateCount"),
  candidateGrid: qs("#candidateGrid") || qs("#candidateList"),
  resultSummary: qs("#resultSummary") || qs("#profileSummary"),
  sectionTabs: qs("#sectionTabs"),
  sectionPanel: qs("#sectionPanel"),
  jsonOutput: qs("#jsonOutput"),
  copyJson: qs("#copyJson") || qs("#copyJsonButton"),
  historyList: qs("#historyList"),
  clearHistory: qs("#clearHistory") || qs("#clearHistoryButton"),
  examples: qsa(".example, [data-example]"),
};

const terminalStatuses = new Set([
  "succeeded",
  "partial",
  "failed",
  "not_found",
  "needs_confirmation",
]);

const statusLabels = {
  pending: "等待采集",
  running: "采集中",
  succeeded: "成功",
  partial: "部分成功",
  failed: "失败",
  not_found: "未找到",
  needs_confirmation: "需要确认",
};

const endpoints = {
  resolve: "/api/v1/influencer-queries/resolve",
  id: "/api/v1/influencer-queries/by-id",
  nickname: "/api/v1/influencer-queries/by-nickname",
  douyin: "/api/v1/douyin-profile-search/by-id",
};

init();

function init() {
  els.form.addEventListener("submit", handleSubmit);
  els.copyJson.addEventListener("click", copyJson);
  els.clearHistory.addEventListener("click", clearHistory);

  els.modeButtons.forEach((button) => {
    button.addEventListener("click", () => setMode(button.dataset.mode));
  });

  els.examples.forEach((button) => {
    button.addEventListener("click", () => {
      els.input.value = button.dataset.value || button.dataset.example || "";
      els.input.focus();
    });
  });

  if (els.sectionTabs) {
    els.sectionTabs.addEventListener("click", (event) => {
      const button = event.target.closest("[data-section-tab]");
      if (!button) {
        return;
      }
      state.activeSection = button.dataset.sectionTab;
      renderSectionPanel(state.lastResponse?.data || null);
    });
  }

  renderHistory();
  checkHealth();
}

function setMode(mode) {
  state.mode = mode;
  els.modeButtons.forEach((button) => {
    const active = button.dataset.mode === mode;
    button.classList.toggle("active", active);
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function handleSubmit(event) {
  event.preventDefault();
  const douyinId = els.input.value.trim();
  if (!douyinId) {
    renderError("请输入抖音号、主页链接或昵称。");
    return;
  }

  stopPolling();
  state.fallbackStartedFor = null;
  setBusy(true);

  try {
    const kind = state.mode === "douyin" ? "douyin" : "chanmama";
    const response = await postJson(endpoints[state.mode], { douyin_id: douyinId });
    renderResponse(response, douyinId);
    await continueQueryFlow(response, douyinId, kind);
  } catch (error) {
    renderError(error, "请求失败");
  } finally {
    if (!state.pollTimer) {
      setBusy(false);
    }
  }
}

async function checkHealth() {
  try {
    const health = await getJson("/health");
    const db = health.database === "ok" ? "DB ok" : "DB 异常";
    const redis = health.redis === "ok" ? "Redis ok" : "Redis 异常";
    const auth = health.chanmama_auth || "unknown";
    els.healthText.textContent = `API ok · ${db} · ${redis} · 登录态 ${auth}`;
  } catch (error) {
    els.healthText.textContent = "API 未连接";
  }
}

async function pollQuery(queryId) {
  try {
    const response = await getJson(`/api/v1/influencer-queries/${queryId}`);
    renderResponse(response, els.input.value.trim());
    if (terminalStatuses.has(response.status)) {
      stopPolling();
      await continueQueryFlow(response, els.input.value.trim(), "chanmama");
    }
  } catch (error) {
    stopPolling();
    setBusy(false);
    renderError(error, "轮询失败");
  }
}

async function pollDouyinFallback(queryId) {
  try {
    const response = await getJson(`/api/v1/douyin-profile-search/${queryId}`);
    renderResponse(response, els.input.value.trim());
    if (terminalStatuses.has(response.status)) {
      stopPolling();
      setBusy(false);
    }
  } catch (error) {
    stopPolling();
    setBusy(false);
    renderError(error, "抖音降级轮询失败");
  }
}

async function continueQueryFlow(response, originalInput, kind) {
  if (!terminalStatuses.has(response.status)) {
    maybePoll(response, kind);
    return;
  }

  setBusy(false);
}

function maybePoll(response, kind = "chanmama") {
  const queryId = response.query_id || response.task_id;
  if (!queryId || terminalStatuses.has(response.status)) {
    return;
  }

  state.currentQueryId = queryId;
  state.pollKind = kind;
  setBusy(true, "轮询中");
  const poller = kind === "douyin" ? pollDouyinFallback : pollQuery;
  state.pollTimer = window.setInterval(() => poller(queryId), kind === "douyin" ? 3000 : 2000);
}

function stopPolling() {
  if (state.pollTimer) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
  state.pollKind = null;
}

function renderResponse(response, originalInput = "") {
  state.lastResponse = response;
  const queryId = response.query_id || response.task_id || null;
  if (queryId) {
    state.currentQueryId = queryId;
  }

  renderStatus(response);
  renderCandidates(response);
  renderResult(response);
  renderSections(response);
  saveHistoryEntry(response, originalInput);
}

function renderStatus(response) {
  const status = response.status || "unknown";
  const label = statusLabels[status] || status;

  els.statusBadge.className = `status-badge ${status}`;
  els.statusBadge.textContent = label;
  if (els.statusText) {
    els.statusText.textContent = response.error_code
      ? `${label} · ${response.error_code}`
      : label;
  }
  els.queryIdText.textContent = response.query_id || response.task_id || "--";
  els.sourceText.textContent = response.source || "--";
  els.inputModeText.textContent = response.input_mode || "--";
  els.resolvedText.textContent = response.resolved_as || "--";
  if (els.pathText) {
    els.pathText.textContent = response.resolution_path || "--";
  }
  els.snapshotText.textContent = response.snapshot_date || "--";
  els.completenessText.textContent =
    response.completeness === null || response.completeness === undefined
      ? "--"
      : `${Number(response.completeness).toFixed(1)}%`;
}

function renderCandidates(response) {
  const canConfirm = response.status === "needs_confirmation";
  const candidates = canConfirm && Array.isArray(response.candidates) ? response.candidates : [];
  if (candidates.length === 0) {
    state.confirmingCandidateId = null;
  }
  els.candidateSection.hidden = candidates.length === 0;
  els.candidateSection.classList.toggle("is-hidden", candidates.length === 0);
  els.candidateCount.textContent = candidates.length ? `${candidates.length} 个候选` : "--";
  els.candidateGrid.innerHTML = "";

  candidates.forEach((candidate) => {
    const isConfirming = state.confirmingCandidateId === candidate.candidate_id;
    const isBusy = Boolean(state.confirmingCandidateId);
    const card = document.createElement("article");
    card.className = "candidate-card";
    card.innerHTML = `
      ${renderAvatar(candidate.avatar_url, candidate.nickname)}
      <div class="candidate-body">
        <div class="candidate-title">${escapeHtml(candidate.nickname || "未知昵称")}</div>
        <div class="candidate-meta">
          ${escapeHtml(candidate.canonical_douyin_id || candidate.douyin_id || "--")}<br>
          ${formatNumber(candidate.fans_count)} 粉丝 · score ${candidate.score ?? "--"}
        </div>
        <div class="candidate-meta">${escapeHtml(candidate.bio || "暂无简介")}</div>
        <div class="tag-row">
          ${renderTags(candidate.category_tags)}
        </div>
        <button class="candidate-action confirm-button" type="button" data-candidate-id="${escapeAttribute(candidate.candidate_id || "")}" ${isBusy ? "disabled" : ""}>
          ${isConfirming ? "确认中" : "选择"}
        </button>
      </div>
    `;

    const button = card.querySelector(".confirm-button");
    button.addEventListener("click", () => confirmCandidate(candidate.candidate_id));
    els.candidateGrid.appendChild(card);
  });
}

async function confirmCandidate(candidateId) {
  if (!state.currentQueryId || !candidateId) {
    renderError("缺少 query_id 或 candidate_id，不能确认候选。");
    return;
  }

  stopPolling();
  state.confirmingCandidateId = candidateId;
  setCandidateButtonsBusy(candidateId, true);
  setBusy(true);

  try {
    const response = await postJson(
      `/api/v1/influencer-queries/${state.currentQueryId}/confirm`,
      { candidate_id: candidateId },
    );
    renderResponse(response, els.input.value.trim());
    maybePoll(response);
  } catch (error) {
    if (isQueryNotConfirmable(error) && state.currentQueryId) {
      try {
        const response = await getJson(`/api/v1/influencer-queries/${state.currentQueryId}`);
        renderResponse(response, els.input.value.trim());
        maybePoll(response);
        return;
      } catch (recoverError) {
        renderError(recoverError, "确认状态恢复失败");
      }
    } else {
      renderError(error, "确认候选失败");
    }
    setBusy(false);
    setCandidateButtonsBusy(null, false);
  }
}

function setCandidateButtonsBusy(candidateId, isBusy) {
  state.confirmingCandidateId = isBusy ? candidateId : null;
  qsa(".confirm-button").forEach((button) => {
    button.disabled = isBusy;
    button.textContent =
      isBusy && button.dataset.candidateId === candidateId ? "确认中" : "选择";
  });
}

function renderResult(response) {
  const data = response.data || null;
  els.jsonOutput.textContent = JSON.stringify(response, null, 2);

  if (!data) {
    const detail = response.error_detail || response.message || "还没有可展示的数据。";
    els.resultSummary.className = "profile-summary empty-state";
    els.resultSummary.innerHTML = `<div class="empty-state">${escapeHtml(detail)}</div>`;
    renderSectionPanel(null);
    return;
  }

  const nickname = data.nickname || data.name || data.author_name || "未知昵称";
  const douyinId = data.douyin_id || data.canonical_douyin_id || data.sec_uid || "--";
  const bio = data.bio || data.description || data.signature || "暂无简介";
  const avatar = data.avatar_url || data.avatar || "";
  const verificationText = data.verification
    ? (data.verification.result === "correct" ? "正确" : "错误")
    : null;

  els.resultSummary.className = "profile-summary";
  els.resultSummary.innerHTML = `
    ${renderAvatar(avatar, nickname)}
    <div class="profile-name">
      <strong>${escapeHtml(nickname)}</strong>
      <span>${escapeHtml(douyinId)}</span>
      <span>${escapeHtml(bio)}</span>
    </div>
    ${renderMetric("粉丝", formatNumber(data.fans_count))}
    ${renderMetric("获赞", formatNumber(data.total_likes_received))}
    ${renderMetric("作品", formatNumber(data.total_videos))}
    ${renderMetric("带货商品", formatNumber(data.total_products))}
    ${verificationText ? renderMetric("校验", verificationText) : ""}
  `;
}

function renderSections(response) {
  const data = response.data || null;
  const hasSections = Boolean(data && data.sections);
  if (els.sectionTabs) {
    els.sectionTabs.classList.toggle("is-hidden", !hasSections);
  }
  if (els.sectionPanel) {
    els.sectionPanel.classList.toggle("is-hidden", !hasSections);
  }
  if (hasSections) {
    renderSectionPanel(data);
  }
}

function renderSectionPanel(data) {
  if (!els.sectionPanel || !els.sectionTabs) {
    return;
  }
  const hasSections = Boolean(data && data.sections);
  els.sectionTabs.classList.toggle("is-hidden", !hasSections);
  els.sectionPanel.classList.toggle("is-hidden", !hasSections);
  if (!hasSections) {
    els.sectionPanel.innerHTML = "";
    return;
  }

  const available = new Set([...Object.keys(data.sections), "raw"]);
  if (!available.has(state.activeSection)) {
    state.activeSection = "commerce";
  }

  qsa("[data-section-tab]").forEach((button) => {
    const active = button.dataset.sectionTab === state.activeSection;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", String(active));
  });

  const value = state.activeSection === "raw" ? state.lastResponse : data.sections[state.activeSection];
  const cards = sectionCards(state.activeSection, data);
  els.sectionPanel.innerHTML = `
    <div class="section-card-grid">
      ${cards.map((item) => renderSectionCard(item.label, item.value)).join("")}
    </div>
    <pre class="section-json">${escapeHtml(JSON.stringify(value ?? {}, null, 2))}</pre>
  `;
}

function sectionCards(section, data) {
  const sections = data.sections || {};
  const commerce = sections.commerce || {};
  const video = sections.video || {};
  const live = sections.live || {};
  const fans = sections.fans || {};
  const ad = sections.ad || {};
  const diagnosis = sections.diagnosis || {};
  const meta = data._meta?.section_status?.[section] || null;

  if (section === "basic") {
    return [
      { label: "粉丝", value: formatNumber(data.fans_count) },
      { label: "作品", value: formatNumber(data.total_videos) },
      { label: "获赞", value: formatNumber(data.total_likes_received) },
      { label: "接口状态", value: meta?.status || "--" },
    ];
  }
  if (section === "commerce") {
    return [
      { label: "商品数量", value: formatNumber(commerce.product_count) },
      { label: "视频带货商品", value: formatNumber(commerce.video_product_count) },
      { label: "直播带货商品", value: formatNumber(commerce.live_product_count) },
      { label: "累计销量", value: commerce.sales_volume_text || formatNumber(commerce.sales_volume) },
      { label: "带货品类", value: formatNumber(commerce.category_count) },
      { label: "带货品牌", value: formatNumber(commerce.brand_count) },
    ];
  }
  if (section === "video") {
    const summary = video.summary || {};
    return [
      { label: "视频数", value: formatNumber(summary.aweme_count || data.total_videos) },
      { label: "平均播放", value: formatNumber(summary.avg_play_count || data.avg_video_views) },
      { label: "平均点赞", value: formatNumber(summary.avg_digg || data.avg_video_likes) },
      { label: "平均评论", value: formatNumber(summary.avg_comment || data.avg_video_comments) },
      { label: "平均分享", value: formatNumber(summary.avg_share || data.avg_video_shares) },
      { label: "记录数", value: formatNumber((video.records || []).length) },
    ];
  }
  if (section === "live") {
    const rooms = live.room_records || [];
    return [
      { label: "直播记录", value: formatNumber(rooms.length) },
      { label: "直播场次", value: formatNumber(data.total_live_sessions) },
      { label: "平均观看", value: formatNumber(data.avg_live_viewers) },
      { label: "峰值观看", value: formatNumber(data.peak_live_viewers) },
    ];
  }
  if (section === "fans") {
    return [
      { label: "男性占比", value: formatPercent(data.audience_gender_male_pct) },
      { label: "女性占比", value: formatPercent(data.audience_gender_female_pct) },
      { label: "年龄段", value: formatNumber(Object.keys(data.audience_age_distribution || {}).length) },
      { label: "地域项", value: formatNumber((data.audience_top_cities || []).length) },
    ];
  }
  if (section === "ad") {
    const product = ad.product_indicate || {};
    return [
      { label: "投放商品", value: formatNumber(product.ad_product_count) },
      { label: "投放视频", value: formatNumber(product.ad_bring_product_aweme_count) },
      { label: "投放销量", value: product.ad_bring_product_aweme_volume_text || "--" },
      { label: "投放销售额", value: product.ad_bring_product_aweme_amount_text || "--" },
    ];
  }
  if (section === "diagnosis") {
    return [
      { label: "类目", value: diagnosis.overview?.category || "--" },
      { label: "类目树", value: formatNumber((diagnosis.category?.category_tree || []).length) },
      { label: "接口状态", value: meta?.status || "--" },
    ];
  }
  return [
    { label: "状态", value: data.status || state.lastResponse?.status || "--" },
    { label: "完整度", value: data.completeness || state.lastResponse?.completeness || "--" },
  ];
}

function renderSectionCard(label, value) {
  return `
    <div class="section-card">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value ?? "--")}</strong>
    </div>
  `;
}

function renderMetric(label, value) {
  return `
    <div class="metric">
      <span>${label}</span>
      <strong>${value}</strong>
    </div>
  `;
}

function renderAvatar(url, alt = "") {
  if (url) {
    return `<img src="${escapeAttribute(url)}" alt="${escapeAttribute(alt || "avatar")}" loading="lazy">`;
  }
  return `<div class="avatar avatar-fallback">${escapeHtml((alt || "?").slice(0, 1).toUpperCase())}</div>`;
}

function renderTags(tags) {
  if (!Array.isArray(tags) || tags.length === 0) {
    return "";
  }
  return tags.slice(0, 4).map((tag) => `<span>${escapeHtml(String(tag))}</span>`).join("");
}

function renderError(error, fallback = "请求失败") {
  const hasBackendData = Boolean(error && typeof error === "object" && error.responseData);
  const detail = hasBackendData
    ? error.responseData.error_detail || error.responseData.detail || error.message || fallback
    : (typeof error === "string" ? error : error?.message) || fallback;
  const code = hasBackendData
    ? error.responseData.error_code || error.responseData.detail || `http_${error.status || "error"}`
    : "frontend_error";
  const response = {
    status: "failed",
    error_code: String(code),
    error_detail: typeof detail === "string" ? detail : JSON.stringify(detail),
  };
  state.lastResponse = response;
  renderStatus(response);
  renderCandidates(response);
  renderResult(response);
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
  const response = await fetch(url);
  return readJsonResponse(response);
}

async function readJsonResponse(response) {
  const text = await response.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch (error) {
    data = { detail: text };
  }

  if (!response.ok) {
    const message = data.detail || data.error_detail || `HTTP ${response.status}`;
    const error = new Error(typeof message === "string" ? message : JSON.stringify(message));
    error.status = response.status;
    error.responseData = data;
    throw error;
  }
  return data;
}

function isQueryNotConfirmable(error) {
  const data = error?.responseData || {};
  return (
    data.detail === "query_not_confirmable" ||
    data.error_code === "query_not_confirmable" ||
    error?.message === "query_not_confirmable"
  );
}

function setBusy(isBusy, label = "查询中") {
  els.submitButton.disabled = isBusy;
  setButtonText(els.submitButton, isBusy ? label : "查询");
}

function copyJson() {
  if (!state.lastResponse) {
    return;
  }
  navigator.clipboard.writeText(JSON.stringify(state.lastResponse, null, 2)).then(() => {
    setButtonText(els.copyJson, "已复制");
    window.setTimeout(() => {
      setButtonText(els.copyJson, "JSON");
    }, 1200);
  });
}

function loadHistory() {
  try {
    return JSON.parse(localStorage.getItem("chanmama_query_history") || "[]");
  } catch (error) {
    return [];
  }
}

function saveHistoryEntry(response, originalInput) {
  const queryId = response.query_id || response.task_id;
  if (!queryId && !originalInput) {
    return;
  }

  const data = response.data || {};
  const entry = {
    query: originalInput || els.input.value.trim() || data.douyin_id || "--",
    mode: response.input_mode || state.mode,
    status: response.status || "--",
    source: response.source || "--",
    nickname: data.nickname || data.author_name || "",
    query_id: queryId || "",
    at: new Date().toLocaleString("zh-CN", { hour12: false }),
  };

  const rest = state.history.filter((item) => {
    if (entry.query_id) {
      return item.query_id !== entry.query_id;
    }
    return !(item.query === entry.query && item.mode === entry.mode);
  });
  state.history = [entry, ...rest].slice(0, 8);
  localStorage.setItem("chanmama_query_history", JSON.stringify(state.history));
  renderHistory();
}

function renderHistory() {
  if (state.history.length === 0) {
    els.historyList.innerHTML = `<div class="empty-state">暂无历史记录</div>`;
    return;
  }

  els.historyList.innerHTML = "";
  state.history.forEach((entry) => {
    const item = document.createElement("div");
    item.className = "history-item";
    item.innerHTML = `
      <strong>${escapeHtml(entry.nickname || entry.query)}</strong>
      <span>${escapeHtml(entry.mode)} · ${escapeHtml(entry.status)} · ${escapeHtml(entry.at)}</span>
      <button type="button">查看</button>
    `;
    item.querySelector("button").addEventListener("click", () => {
      els.input.value = entry.query;
      if (entry.query_id) {
        loadHistoryQuery(entry.query_id, entry.source);
      }
    });
    els.historyList.appendChild(item);
  });
}

async function loadHistoryQuery(queryId, source = "") {
  stopPolling();
  setBusy(true);
  try {
    const kind = source === "douyin_search" ? "douyin" : "chanmama";
    const response = await getJson(
      kind === "douyin"
        ? `/api/v1/douyin-profile-search/${queryId}`
        : `/api/v1/influencer-queries/${queryId}`,
    );
    renderResponse(response, els.input.value.trim());
    await continueQueryFlow(response, els.input.value.trim(), kind);
  } catch (error) {
    renderError(error, "读取历史查询失败");
  } finally {
    if (!state.pollTimer) {
      setBusy(false);
    }
  }
}

function clearHistory() {
  state.history = [];
  localStorage.removeItem("chanmama_query_history");
  renderHistory();
}

function formatNumber(value) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return String(value);
  }
  if (Math.abs(number) >= 100000000) {
    return `${(number / 100000000).toFixed(1)}亿`;
  }
  if (Math.abs(number) >= 10000) {
    return `${(number / 10000).toFixed(1)}万`;
  }
  return number.toLocaleString("zh-CN");
}

function formatMoney(value) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return String(value);
  }
  if (Math.abs(number) >= 100000000) {
    return `${(number / 100000000).toFixed(1)}亿`;
  }
  if (Math.abs(number) >= 10000) {
    return `${(number / 10000).toFixed(1)}万`;
  }
  return number.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

function formatPercent(value) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return String(value);
  }
  return `${number.toFixed(1)}%`;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll("`", "&#096;");
}

function setButtonText(button, text) {
  const textNode = Array.from(button.childNodes).find((node) => {
    return node.nodeType === Node.TEXT_NODE && node.textContent.trim();
  });

  if (textNode) {
    textNode.textContent = ` ${text}`;
    return;
  }

  let label = button.querySelector("[data-button-label]");
  if (!label) {
    label = document.createElement("span");
    label.dataset.buttonLabel = "true";
    button.appendChild(label);
  }
  label.textContent = text;
}
