(() => {
  const TOKEN_KEY = "pa_access_token";
  const USER_KEY = "pa_user";

  const state = {
    papers: [],
    dimensions: [],
    selected: new Set(),
    dimSelected: new Set(),
    analysisMode: "compare", // compare | ask
    lastAskResult: null,
    quickTag: "",
    taskId: localStorage.getItem("pa_task_id") || "",
    task: null,
    report: null,
    history: [],
    pollTimer: null,
    folds: { analysis: true, appendix: true, cards: false },
    filterTask: "",
    filterMethod: "",
    filterName: "",
    filterDataset: "",
    cellStore: {},
    askCitations: [],
    reportExpandAll: false,
    token: localStorage.getItem(TOKEN_KEY) || "",
    user: null,
    authMode: "login",
  };

  try {
    state.user = JSON.parse(localStorage.getItem(USER_KEY) || "null");
  } catch {
    state.user = null;
  }

  const $ = (id) => document.getElementById(id);

  function setAuth(token, user) {
    state.token = token || "";
    state.user = user || null;
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
    if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
    else localStorage.removeItem(USER_KEY);
    const label = $("user-label");
    if (label) {
      label.textContent = user
        ? user.email || user.username || `用户 #${user.id}`
        : "";
    }
  }

  function showAuthGate(show) {
    const gate = $("auth-gate");
    const shell = $("app-shell");
    if (gate) gate.classList.toggle("hidden", !show);
    if (shell) shell.style.display = show ? "none" : "";
  }

  function setAuthMode(mode) {
    state.authMode = mode === "register" ? "register" : "login";
    $("auth-tab-login")?.classList.toggle("active", state.authMode === "login");
    $("auth-tab-register")?.classList.toggle(
      "active",
      state.authMode === "register"
    );
    $("auth-username")?.closest("label")?.classList.toggle(
      "hidden",
      state.authMode !== "register"
    );
    if ($("auth-submit")) {
      $("auth-submit").textContent =
        state.authMode === "register" ? "注册并进入" : "登录";
    }
    if ($("auth-status")) $("auth-status").textContent = "";
  }

  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.token) {
      headers.Authorization = `Bearer ${state.token}`;
    }
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(path, { ...options, headers });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      setAuth("", null);
      showAuthGate(true);
      const err = new Error("请先登录");
      err.status = 401;
      throw err;
    }
    if (!res.ok) {
      const detail = data.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : detail?.message || JSON.stringify(detail || data) || res.statusText;
      const err = new Error(msg);
      err.status = res.status;
      err.detail = detail;
      throw err;
    }
    return data;
  }

  async function ensureSession() {
    if (!state.token) {
      showAuthGate(true);
      return false;
    }
    try {
      const me = await api("/api/auth/me");
      setAuth(state.token, me);
      showAuthGate(false);
      return true;
    } catch {
      setAuth("", null);
      showAuthGate(true);
      return false;
    }
  }

  async function submitAuth(e) {
    e.preventDefault();
    const email = ($("auth-email")?.value || "").trim();
    const password = $("auth-password")?.value || "";
    const username = ($("auth-username")?.value || "").trim();
    const status = $("auth-status");
    if (status) status.textContent = "提交中…";
    try {
      const path =
        state.authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      const body =
        state.authMode === "register"
          ? { email, password, username: username || undefined }
          : { email, password };
      const res = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = data.detail;
        throw new Error(
          typeof detail === "string"
            ? detail
            : detail?.message || JSON.stringify(detail || data) || res.statusText
        );
      }
      setAuth(data.access_token, data.user);
      showAuthGate(false);
      if (status) status.textContent = "";
      await bootApp();
    } catch (err) {
      if (status) status.textContent = err.message || String(err);
    }
  }

  function logout() {
    setAuth("", null);
    state.taskId = "";
    localStorage.removeItem("pa_task_id");
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    showAuthGate(true);
    setAuthMode("login");
  }

  async function loadSettings() {
    const data = await api("/api/settings/llm");
    if ($("set-provider")) $("set-provider").value = data.provider || "openai";
    if ($("set-base-url")) $("set-base-url").value = data.base_url || "";
    if ($("set-model-id")) $("set-model-id").value = data.model_id || "";
    if ($("set-api-key")) {
      $("set-api-key").value = "";
      $("set-api-key").placeholder = data.has_api_key
        ? "留空则保留已保存的 Key"
        : "请输入论文分析用的 API Key";
    }
    if ($("settings-masked")) {
      $("settings-masked").textContent = data.has_api_key
        ? `已保存 Key：${data.api_key_masked}`
        : "";
    }
    if ($("settings-source")) {
      $("settings-source").textContent = data.configured
        ? "状态：已配置。生成对比报告将使用你的 Key。"
        : "状态：未配置。请先填写并保存，否则无法生成对比报告。";
    }
    if ($("settings-status")) $("settings-status").textContent = "";
  }

  async function saveSettings(e) {
    e.preventDefault();
    const status = $("settings-status");
    if (status) status.textContent = "保存中…";
    try {
      const apiKey = ($("set-api-key")?.value || "").trim();
      const modelId = ($("set-model-id")?.value || "").trim();
      const baseUrl = ($("set-base-url")?.value || "").trim();
      if (!baseUrl) throw new Error("请填写 Base URL");
      if (!modelId) throw new Error("请填写 Model ID");
      const body = {
        provider: ($("set-provider")?.value || "openai").trim() || "openai",
        base_url: baseUrl,
        model_id: modelId,
      };
      if (apiKey) body.api_key = apiKey;
      const maskedHint = $("settings-masked")?.textContent || "";
      if (!apiKey && !maskedHint.includes("已保存")) {
        throw new Error("请填写 API Key");
      }
      await api("/api/settings/llm", {
        method: "PUT",
        body: JSON.stringify(body),
      });
      if (status) status.textContent = "已保存。";
      await loadSettings();
    } catch (err) {
      if (status) status.textContent = err.message || String(err);
    }
  }

  async function testSettings() {
    const status = $("settings-status");
    if (status) status.textContent = "测试中…";
    try {
      const res = await api("/api/settings/llm/test", { method: "POST", body: "{}" });
      if (status) {
        status.textContent = `连通成功 · model=${res.model} · reply=${res.reply || ""}`;
      }
    } catch (err) {
      if (status) status.textContent = err.message || String(err);
    }
  }

  function promptApiConfig(message) {
    const msg =
      message ||
      "尚未配置 API。请先在「API 配置」中填写 API Key 与 Model ID。";
    window.alert(msg);
    showView("settings");
  }

  function badgeClass(status) {
    if (status === "ready" || status === "completed") return "badge";
    if (status === "failed") return "badge failed";
    return "badge pending";
  }

  const VIEWS = new Set(["workspace", "reports", "report", "settings"]);

  const VIEW_TITLES = {
    workspace: "Workspace",
    reports: "Reports",
    report: "报告详情",
    settings: "Settings",
  };

  function normalizeViewAlias(view) {
    // Legacy hashes from v0.8 / v0.9
    if (view === "library" || view === "config" || view === "progress") {
      return "workspace";
    }
    if (view === "history") return "reports";
    return view;
  }

  function parseHash() {
    const raw = (location.hash || "").replace(/^#\/?/, "").trim();
    if (!raw) return { view: "workspace", taskId: "" };
    const parts = raw.split("/").filter(Boolean);
    let view = normalizeViewAlias(parts[0] || "workspace");
    if (!VIEWS.has(view)) return { view: "workspace", taskId: "" };
    const taskId = view === "report" && parts[1] ? parts[1] : "";
    return { view, taskId };
  }

  function hashFor(view, taskId) {
    view = normalizeViewAlias(view);
    if (view === "report" && taskId) {
      return `#/report/${encodeURIComponent(taskId)}`;
    }
    if (view === "report") return "#/reports";
    return `#/${view}`;
  }

  function applyView(name) {
    name = normalizeViewAlias(name);
    if (!VIEWS.has(name) || !$(`view-${name}`)) name = "workspace";
    document.querySelectorAll(".view").forEach((el) => el.classList.remove("active"));
    document.querySelectorAll("#tabs button").forEach((btn) => {
      const tab = btn.dataset.view;
      const active =
        tab === name || (name === "report" && tab === "reports");
      btn.classList.toggle("active", active);
    });
    $(`view-${name}`).classList.add("active");
    document.title = `PaperAgent · ${VIEW_TITLES[name] || name}`;
    if (name === "reports") {
      refreshHistory().catch(() => {
        $("history-list").innerHTML = `<p class="muted">Reports 加载失败。</p>`;
      });
    }
    if (name === "settings") {
      loadSettings().catch((err) => {
        if ($("settings-status")) {
          $("settings-status").textContent = err.message || String(err);
        }
      });
    }
    if (name === "workspace") {
      updateResultPanel();
    }
  }

  /** Programmatic navigation — updates URL hash (shareable / refreshable). */
  function navigate(view, { taskId, replace = false } = {}) {
    view = normalizeViewAlias(view);
    const tid =
      taskId || (view === "report" && state.taskId ? state.taskId : "");
    const next = hashFor(view, tid);
    const current = location.hash || "";
    if (replace) {
      history.replaceState(null, "", next);
      applyRoute().catch(() => {});
      return;
    }
    if (current === next) {
      applyRoute().catch(() => {});
      return;
    }
    location.hash = next;
  }

  /** Compat: existing call sites keep using showView(name). */
  function showView(name) {
    navigate(name);
  }

  async function applyRoute() {
    let { view, taskId } = parseHash();
    if (!location.hash || location.hash === "#" || location.hash === "#/") {
      history.replaceState(null, "", hashFor("workspace", ""));
      view = "workspace";
      taskId = "";
    }
    const canon = hashFor(view, taskId);
    if (
      (location.hash || "") !== canon &&
      ["history", "config", "progress", "library"].some((x) =>
        (location.hash || "").includes(x)
      )
    ) {
      history.replaceState(null, "", canon);
    }

    if (taskId && taskId !== state.taskId) {
      state.taskId = taskId;
      localStorage.setItem("pa_task_id", taskId);
      state.report = null;
      try {
        await refreshTask({ navigateOnComplete: false });
      } catch {
        /* keep view */
      }
      if (view === "report" && state.task && state.task.status !== "completed") {
        history.replaceState(null, "", hashFor("workspace", ""));
        view = "workspace";
      }
      if (
        state.task &&
        !["completed", "failed"].includes(state.task.status || "")
      ) {
        startPoll({ papers: true, task: true });
      }
    }

    applyView(view);
    updateResultPanel();
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function withCites(text) {
    return escapeHtml(text).replace(
      /\[(\d+)\]/g,
      '<button type="button" class="cite-ref" data-cite="$1">[$1]</button>'
    );
  }

  function getDocument() {
    const r = state.report;
    if (!r) return null;
    if (r.document && r.document.schema_version) return r.document;
    if (r.data?.document?.schema_version) return r.data.document;
    return null;
  }

  function paperMeta(p) {
    return p.meta || {};
  }

  function syncFilterOptions() {
    const tasks = new Set();
    const methods = new Set();
    const datasets = new Set();
    state.papers.forEach((p) => {
      const m = paperMeta(p);
      if (m.task) tasks.add(m.task);
      if (m.method) methods.add(m.method);
      (m.datasets || []).forEach((d) => datasets.add(d));
    });
    const fill = (sel, values, current, emptyLabel = "全部") => {
      if (!sel) return;
      const cur = current || "";
      sel.innerHTML =
        `<option value="">${escapeHtml(emptyLabel)}</option>` +
        [...values]
          .sort()
          .map(
            (v) =>
              `<option value="${escapeHtml(v)}" ${
                v === cur ? "selected" : ""
              }>${escapeHtml(v)}</option>`
          )
          .join("");
    };
    fill($("filter-task"), tasks, state.filterTask, "Task · 全部");
    fill($("filter-method"), methods, state.filterMethod, "Method · 全部");
    fill($("filter-dataset"), datasets, state.filterDataset, "Dataset · 全部");
  }

  function shortPaperName(p) {
    const m = paperMeta(p);
    return m.short_name || m.display_title || p.title || p.filename;
  }

  function formatMainOa(meta) {
    const results = meta?.facts?.results || [];
    const main = results.find((r) => r.role === "main");
    if (!main?.values?.length) return "";
    return main.values
      .map((v) => `${v.dataset} ${v.value}${v.unit || "%"}`)
      .join(" · ");
  }

  function matchesName(p, query) {
    const q = String(query || "")
      .trim()
      .toLowerCase();
    if (!q) return true;
    const m = paperMeta(p);
    const blob = [m.short_name, m.display_title, p.title, p.filename]
      .filter(Boolean)
      .join("\n")
      .toLowerCase();
    return q.split(/\s+/).every((token) => blob.includes(token));
  }

  function activeFilterLabels() {
    const bits = [];
    if (state.filterName.trim()) bits.push(`名称=${state.filterName.trim()}`);
    if (state.filterDataset) bits.push(`Dataset=${state.filterDataset}`);
    if (state.filterTask) bits.push(`Task=${state.filterTask}`);
    if (state.filterMethod) bits.push(`Method=${state.filterMethod}`);
    if (state.quickTag) bits.push(`标签=${state.quickTag}`);
    return bits;
  }

  function paperBlob(p) {
    const m = paperMeta(p);
    return [
      m.short_name,
      m.display_title,
      p.title,
      p.filename,
      m.task,
      m.method,
      ...(m.datasets || []),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
  }

  function matchesQuickTag(p) {
    const tag = state.quickTag;
    if (!tag || tag === "all") return true;
    const m = paperMeta(p);
    const blob = paperBlob(p);
    if (tag === "hsi") return /\bhsi\b|hyperspectral|高光谱/.test(blob);
    if (tag === "mamba") return /mamba/.test(blob);
    if (tag === "2024+") {
      const y = Number(m.year);
      return Number.isFinite(y) && y >= 2024;
    }
    return true;
  }

  function computeQuickTagStats() {
    const all = state.papers.length;
    let hsi = 0;
    let mamba = 0;
    let y2024 = 0;
    state.papers.forEach((p) => {
      const m = paperMeta(p);
      const blob = paperBlob(p);
      if (/\bhsi\b|hyperspectral|高光谱/.test(blob)) hsi += 1;
      if (/mamba/.test(blob)) mamba += 1;
      const y = Number(m.year);
      if (Number.isFinite(y) && y >= 2024) y2024 += 1;
    });
    return { all, hsi, mamba, y2024 };
  }

  function renderQuickTags() {
    const el = $("quick-tags");
    if (!el) return;
    if (!state.papers.length) {
      el.innerHTML = "";
      return;
    }
    const st = computeQuickTagStats();
    const tags = [
      { id: "all", label: `全部 ${st.all}` },
      { id: "hsi", label: `HSI ${st.hsi}` },
      { id: "mamba", label: `Mamba ${st.mamba}` },
      { id: "2024+", label: `2024+ ${st.y2024}` },
    ];
    const cur = state.quickTag || "all";
    el.innerHTML = tags
      .map(
        (t) =>
          `<button type="button" class="quick-tag${
            cur === t.id ? " active" : ""
          }" data-tag="${escapeHtml(t.id)}">${escapeHtml(t.label)}</button>`
      )
      .join("");
    el.querySelectorAll("[data-tag]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-tag") || "all";
        state.quickTag = id === "all" ? "" : id;
        renderPapers();
      });
    });
  }

  function filteredLibraryPapers() {
    return state.papers.filter((p) => {
      const m = paperMeta(p);
      if (state.filterTask && m.task !== state.filterTask) return false;
      if (state.filterMethod && m.method !== state.filterMethod) return false;
      if (state.filterDataset && !(m.datasets || []).includes(state.filterDataset)) {
        return false;
      }
      if (!matchesName(p, state.filterName)) return false;
      if (!matchesQuickTag(p)) return false;
      return true;
    });
  }

  function formatWhen(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 19);
    return d.toLocaleString("zh-CN", { hour12: false });
  }

  function renderPaperCard(p) {
    const m = paperMeta(p);
    const name = shortPaperName(p);
    const datasets = (m.datasets || []).length
      ? (m.datasets || []).slice(0, 4).join(" · ")
      : "—";
    const oa = formatMainOa(m) || "—";
    const canSelect = p.status === "ready";
    const checked = state.selected.has(p.id) ? "checked" : "";
    const disabled = canSelect ? "" : "disabled";
    return `
      <article class="paper-card${
        state.selected.has(p.id) ? " is-selected" : ""
      }" data-id="${escapeHtml(p.id)}">
        <label class="paper-card-main">
          <input type="checkbox" data-select-id="${escapeHtml(
            p.id
          )}" ${checked} ${disabled} />
          <div class="paper-card-body">
            <header class="paper-card-head">
              <h3 class="paper-card-title" title="${escapeHtml(name)}">${escapeHtml(
      name
    )}</h3>
              <span class="${badgeClass(p.status)}">${escapeHtml(p.status)}</span>
            </header>
            <p class="paper-card-meta">${escapeHtml(m.year || "—")} · ${escapeHtml(
      m.task || "—"
    )} · ${escapeHtml(m.method || "—")}</p>
            <p class="paper-card-meta"><span class="k">Dataset</span> ${escapeHtml(
      datasets
    )}</p>
            <p class="paper-card-meta"><span class="k">Main OA</span> ${escapeHtml(
      oa
    )}</p>
          </div>
        </label>
      </article>`;
  }

  function renderLibraryEmpty() {
    return `
      <div class="empty-guide">
        <h3>上传论文开始</h3>
        <ol class="empty-steps">
          <li><strong>选论文</strong> 上传 2–5 篇相关 PDF</li>
          <li><strong>提问 / 对比</strong> 在中间选择分析方式</li>
          <li><strong>看证据</strong> 在右侧跟踪结果并打开报告</li>
        </ol>
        <p class="muted">使用上方「+ 上传论文」开始。</p>
      </div>`;
  }

  function setAnalysisMode(mode) {
    state.analysisMode = mode === "ask" ? "ask" : "compare";
    document.querySelectorAll(".mode-card").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === state.analysisMode);
    });
    const scope = $("compare-scope-block");
    if (scope) scope.classList.toggle("hidden", state.analysisMode !== "compare");
    renderAnalysisPanel();
  }

  function selectedPaperNames() {
    return state.papers
      .filter((p) => state.selected.has(p.id))
      .map((p) => shortPaperName(p));
  }

  function updateResultPanel() {
    const empty = $("result-empty");
    const ask = $("result-ask");
    const running = $("result-running");
    const done = $("result-done");
    const failed = $("result-failed");
    if (!empty) return;

    const hideAll = () => {
      [empty, ask, running, done, failed].forEach((el) =>
        el?.classList.add("hidden")
      );
    };

    const t = state.task;
    const hasRunning =
      state.taskId &&
      t &&
      !["completed", "failed"].includes(String(t.status || ""));
    const isDone = state.taskId && t && t.status === "completed";
    const isFailed = state.taskId && t && t.status === "failed";

    if (hasRunning) {
      hideAll();
      running?.classList.remove("hidden");
      renderWorkflow();
      renderTask();
      return;
    }

    if (state.lastAskResult && state.analysisMode === "ask") {
      hideAll();
      ask?.classList.remove("hidden");
      return;
    }

    if (isDone) {
      hideAll();
      done?.classList.remove("hidden");
      const title = $("result-done-title");
      const names = (t.paper_names || [])
        .map((n) => {
          const base = String(n).split(/[/\\]/).pop().replace(/\.pdf$/i, "");
          return base.split(/[\s_]/)[0] || base;
        })
        .slice(0, 5);
      if (title) {
        title.textContent =
          names.length >= 2
            ? names.join(" vs ")
            : names.join(" · ") || "对比报告已就绪";
      }
      return;
    }

    if (isFailed) {
      hideAll();
      failed?.classList.remove("hidden");
      const msg = $("result-failed-msg");
      if (msg) msg.textContent = t.error || "任务失败，请重试或检查 API 配置。";
      renderWorkflow();
      return;
    }

    if (state.lastAskResult) {
      hideAll();
      ask?.classList.remove("hidden");
      return;
    }

    hideAll();
    empty?.classList.remove("hidden");
  }

  function renderPapers() {
    syncFilterOptions();
    renderQuickTags();
    const filtered = filteredLibraryPapers();
    const ready = state.papers.filter((p) => p.status === "ready");
    const countEl = $("library-count");
    if (countEl) {
      countEl.textContent = `${state.papers.length} papers`;
    }
    const foot = $("library-footer");
    if (foot) {
      foot.textContent = state.papers.length
        ? `共 ${state.papers.length} 篇论文 · 显示 ${filtered.length} · ${ready.length} ready`
        : "";
    }
    const hint = $("search-hint");
    const filtersEl = $("library-filters");
    if (hint) {
      const labels = activeFilterLabels();
      hint.textContent = labels.length
        ? `当前条件：${labels.join(" · ")} → ${filtered.length} 篇`
        : "";
    }
    if (filtersEl) {
      filtersEl.classList.toggle("hidden", state.papers.length === 0);
    }

    const readyIds = new Set(ready.map((p) => p.id));
    for (const id of [...state.selected]) {
      if (!readyIds.has(id)) state.selected.delete(id);
    }

    const list = $("paper-list");
    if (!state.papers.length) {
      list.innerHTML = renderLibraryEmpty();
      list.className = "paper-list-empty";
    } else {
      list.className = "paper-list-col";
      list.innerHTML = filtered.length
        ? filtered.map(renderPaperCard).join("")
        : `<p class="muted">没有符合条件的论文。</p>`;
    }

    list.querySelectorAll("input[data-select-id]").forEach((input) => {
      input.addEventListener("change", () => {
        const id = input.getAttribute("data-select-id");
        if (!id) return;
        if (input.checked) {
          if (state.selected.size >= 5 && !state.selected.has(id)) {
            input.checked = false;
            window.alert("最多选择 5 篇论文");
            return;
          }
          state.selected.add(id);
        } else {
          state.selected.delete(id);
        }
        const card = input.closest(".paper-card");
        if (card) card.classList.toggle("is-selected", input.checked);
        renderAnalysisPanel();
      });
    });
    renderAnalysisPanel();
  }

  function renderHistory() {
    const root = $("history-list");
    if (!root) return;
    if (!state.history.length) {
      root.innerHTML = `<p class="muted">还没有报告。在 Workspace 勾选论文并生成对比后会出现在这里。</p>`;
      return;
    }
    root.innerHTML = state.history
      .map((t) => {
        const names = (t.paper_names || [])
          .map((n) => {
            const base = String(n).split(/[/\\]/).pop().replace(/\.pdf$/i, "");
            return base.split(/[\s_]/)[0] || base;
          })
          .slice(0, 5);
        const dims = (t.dimensions || []).join(" · ") || "默认维度";
        const preview = t.thesis_preview
          ? `<p class="history-thesis">${escapeHtml(t.thesis_preview)}</p>`
          : "";
        const action =
          t.status === "completed"
            ? "Open"
            : t.status === "failed"
            ? "查看失败"
            : "查看进度";
        const active = t.id === state.taskId ? " active" : "";
        return `
        <article class="history-card${active}" data-id="${escapeHtml(t.id)}">
          <header class="history-card-head">
            <div>
              <h3>${escapeHtml(names.join(" · ") || "对比任务")}</h3>
              <p class="meta">${escapeHtml(formatWhen(t.created_at))} · ${
          t.paper_count || names.length
        } 篇 · ${escapeHtml(dims)}</p>
            </div>
            <span class="${badgeClass(t.status)}">${escapeHtml(t.status)}</span>
          </header>
          ${preview}
          ${
            t.error
              ? `<p class="history-error">${escapeHtml(t.error)}</p>`
              : ""
          }
          <div class="history-actions">
            <button type="button" class="btn" data-open-history="${escapeHtml(
              t.id
            )}">${action}</button>
            <button type="button" class="btn danger" data-delete-history="${escapeHtml(
              t.id
            )}">删除</button>
          </div>
        </article>`;
      })
      .join("");
    root.querySelectorAll("[data-open-history]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openHistoryTask(btn.getAttribute("data-open-history"));
      });
    });
    root.querySelectorAll("[data-delete-history]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deleteHistoryTask(btn.getAttribute("data-delete-history")).catch(
          (err) => {
            window.alert(err.message || String(err));
          }
        );
      });
    });
  }

  async function refreshHistory() {
    state.history = await api("/api/comparisons");
    renderHistory();
  }

  async function deleteHistoryTask(taskId) {
    if (!taskId) return;
    const ok = window.confirm(
      "确定删除这份报告？\n\n将同时删除数据库记录与本地报告文件，且不可恢复。"
    );
    if (!ok) return;
    await api(`/api/comparisons/${taskId}`, { method: "DELETE" });
    if (state.taskId === taskId) {
      state.taskId = "";
      state.task = null;
      state.report = null;
      localStorage.removeItem("pa_task_id");
      stopPoll();
      updateResultPanel();
      const body = $("report-body");
      if (body) {
        body.innerHTML =
          `<p class="muted">当前报告已删除。可从 Reports 打开其他任务，或回到 Workspace 重新生成。</p>`;
      }
      navigate("reports", { replace: true });
    }
    await refreshHistory();
  }

  async function openHistoryTask(taskId) {
    if (!taskId) return;
    state.taskId = taskId;
    localStorage.setItem("pa_task_id", taskId);
    state.report = null;
    await refreshTask({ navigateOnComplete: false });
    if (state.task?.status === "completed") {
      navigate("report", { taskId });
    } else {
      // Incomplete / failed → workspace with inline progress
      navigate("workspace");
      updateResultPanel();
      if (!["failed"].includes(state.task?.status || "")) {
        startPoll({ papers: true, task: true });
      }
    }
    renderHistory();
  }

  function renderDimensions() {
    const root = $("dim-list");
    if (!root) return;
    if (!state.dimensions.length) {
      root.innerHTML = "";
      return;
    }
    if (state.dimSelected.size === 0) {
      state.dimensions.forEach((d) => state.dimSelected.add(d.key));
    }
    root.innerHTML = state.dimensions
      .map((d) => {
        const checked = state.dimSelected.has(d.key) ? "checked" : "";
        const label = d.title || d.key;
        const short = String(label)
          .replace(/（.*?）/g, "")
          .replace(/\(.*?\)/g, "")
          .trim();
        return `<label class="dim-chip"><input type="checkbox" data-key="${
          d.key
        }" ${checked}/> ${escapeHtml(short || label)}</label>`;
      })
      .join("");
    root.querySelectorAll("input").forEach((input) => {
      input.addEventListener("change", () => {
        if (input.checked) state.dimSelected.add(input.dataset.key);
        else state.dimSelected.delete(input.dataset.key);
        renderAnalysisPanel();
      });
    });
    renderAnalysisPanel();
  }

  function renderAnalysisPanel() {
    const count = state.selected.size;
    if ($("select-count")) $("select-count").textContent = `(${count})`;

    const papers = state.papers.filter((p) => state.selected.has(p.id));
    const summary = $("selected-summary");
    if (summary) {
      if (!papers.length) {
        summary.innerHTML = `<span class="muted">尚未勾选论文</span>`;
      } else {
        summary.innerHTML = papers
          .map((p) => {
            const name = shortPaperName(p);
            return `<button type="button" class="sel-chip" data-remove-id="${escapeHtml(
              p.id
            )}" title="移除">${escapeHtml(name)} <span aria-hidden="true">×</span></button>`;
          })
          .join("");
        summary.querySelectorAll("[data-remove-id]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const id = btn.getAttribute("data-remove-id");
            if (!id) return;
            state.selected.delete(id);
            renderPapers();
          });
        });
      }
    }

    const btn = $("btn-primary-action");
    const dims = state.dimensions.filter((d) => state.dimSelected.has(d.key));
    const askMode = state.analysisMode === "ask";

    if (btn) {
      if (askMode) {
        // Stage-2A: single-paper Ask is allowed (backend paper_ids min=1)
        const canAsk = count >= 1 && count <= 5;
        btn.disabled = !canAsk;
        btn.textContent = canAsk
          ? "开始提问"
          : count < 1
          ? "请先勾选论文"
          : "最多选择 5 篇";
      } else {
        const canRun = count >= 2 && count <= 5 && dims.length > 0;
        btn.disabled = !canRun;
        if (count < 2) btn.textContent = `再选 ${2 - count} 篇后生成`;
        else if (count > 5) btn.textContent = "最多选择 5 篇";
        else if (!dims.length) btn.textContent = "请选择分析范围";
        else btn.textContent = "生成对比报告";
      }
    }

    const hint = document.querySelector(".action-hint");
    if (hint) {
      hint.textContent = askMode
        ? "确定性工具优先 · 暂不支持的问题会明确告知"
        : "预计耗时 1–3 分钟 · 基于 Evidence 生成";
    }

    updateResultPanel();
  }

  function workflowState(status, stage) {
    // User-facing labels (not internal pipeline jargon)
    const labels = [
      "准备论文",
      "寻找证据",
      "正在分析论文",
      "核对引用",
      "生成报告",
    ];
    let idx = 0;
    if (status === "failed") idx = -1;
    else if (status === "completed") idx = 4;
    else if (status === "reviewing" || stage === "evidence check") idx = 3;
    else if (status === "analyzing") idx = 2;
    else if (status === "retrieving") idx = 1;
    else if (status === "parsing") idx = 0;
    else if (status === "pending" || !status) idx = 0;
    else idx = 0;

    return labels.map((label, i) => {
      if (status === "failed") {
        return { label, state: i === 0 ? "active" : "todo" };
      }
      if (!status || status === "pending") {
        return { label, state: "todo" };
      }
      if (i < idx) return { label, state: "done" };
      if (i === idx)
        return { label, state: status === "completed" ? "done" : "active" };
      return { label, state: "todo" };
    });
  }

  function renderWorkflow() {
    const el = $("workflow-steps");
    if (!el) return;
    const steps = workflowState(state.task?.status || "", state.task?.stage || "");
    el.innerHTML = steps
      .map((s) => {
        const mark = s.state === "done" ? "✓" : s.state === "active" ? "●" : "○";
        return `<li class="${s.state}"><span class="mark">${mark}</span><span>${escapeHtml(
          s.label
        )}</span></li>`;
      })
      .join("");
  }

  function renderTask() {
    renderWorkflow();
    const card = $("task-card");
    if (!card) return;
    const t = state.task;
    if (!t) {
      card.className = "card empty";
      card.textContent = "尚未创建对比任务";
      return;
    }
    card.className = "card";
    card.innerHTML = `
      <div><strong>任务</strong> ${escapeHtml(t.id)}</div>
      <div><strong>状态</strong> <span class="${badgeClass(t.status)}">${escapeHtml(
        t.status
      )}</span></div>
      <div><strong>阶段</strong> ${escapeHtml(t.stage || "-")}</div>
      <div><strong>论文</strong> ${escapeHtml((t.paper_names || []).join(" · "))}</div>
      ${t.error ? `<div style="color:var(--danger)"><strong>错误</strong> ${escapeHtml(t.error)}</div>` : ""}
    `;
  }

  function extractCiteIds(text) {
    return [...String(text || "").matchAll(/\[(\d+)\]/g)].map((m) => m[1]);
  }

  function truncateCell(text, max = 140) {
    const t = String(text || "").trim();
    if (!t) return "—";
    if (t.length <= max) return t;
    return t.slice(0, max).replace(/\s+\S*$/, "") + "…";
  }

  function splitTextByPapers(text, shortNames) {
    const sentences = String(text || "")
      .split(/(?<=[。！？；\n])/)
      .map((s) => s.trim())
      .filter(Boolean);
    const byPaper = Object.fromEntries(shortNames.map((n) => [n, []]));
    const cross = [];
    for (const sent of sentences) {
      const hits = shortNames.filter((n) => sent.includes(n));
      if (hits.length === 1) byPaper[hits[0]].push(sent);
      else if (hits.length > 1) {
        hits.forEach((n) => byPaper[n].push(sent));
      } else if (/两篇|三篇|各篇|均|都|横向|对比/.test(sent)) {
        cross.push(sent);
      } else {
        // unassigned comparative residue → cross
        cross.push(sent);
      }
    }
    const cells = {};
    shortNames.forEach((n) => {
      cells[n] = byPaper[n].join("") || (cross.length ? cross.join("") : "—");
    });
    return { cells, cross: cross.join("") };
  }

  function buildInsightMap(matrix, shortNames, productDims) {
    // Map model "leader" hints onto product table dimensions for ★ marks.
    const aliases = {
      创新点: ["创新", "contribution", "innovation", "方法"],
      Backbone: ["backbone", "架构", "网络", "结构"],
      数据集: ["数据", "dataset"],
      实验结果: ["实验", "精度", "结果", "性能", "oa", "kappa"],
      优缺点: ["优缺", "优势", "局限", "效率", "参数", "部署"],
    };
    const raw = [];
    (matrix || []).forEach((row) => {
      const dim = row.dimension || "";
      const leader = row.leader || "";
      if (!dim || !leader || String(leader).startsWith("（")) return;
      const paper =
        shortNames.find(
          (n) =>
            n.toLowerCase() === leader.toLowerCase() ||
            leader.toLowerCase().includes(n.toLowerCase()) ||
            n.toLowerCase().includes(leader.toLowerCase())
        ) || "";
      if (!paper) return;
      raw.push({
        dim,
        paper,
        reason: row.reason || "",
        eids: (row.evidence_ids || []).map(String),
      });
    });

    const map = {};
    const dims = productDims || [];
    raw.forEach((item) => {
      let target = dims.find((d) => d === item.dim);
      if (!target) {
        const low = item.dim.toLowerCase();
        target = dims.find((d) => {
          const keys = aliases[d] || [d];
          return keys.some((a) => low.includes(String(a).toLowerCase()));
        });
      }
      if (!target) {
        const r = item.reason;
        if (/OA|AA|Kappa|精度|提升|%/i.test(r)) target = dims.find((d) => d === "实验结果");
        else if (/参数|FLOP|效率|局限|优势/i.test(r))
          target = dims.find((d) => d === "优缺点");
        else if (/数据集|Pavia|Indian|Salinas|Houston/i.test(r))
          target = dims.find((d) => d === "数据集");
        else target = dims.find((d) => d === "创新点") || dims[0];
      }
      if (target && !map[target]) {
        map[target] = {
          paper: item.paper,
          reason: `${item.dim}：${item.reason}`.trim(),
          eids: item.eids,
        };
      }
    });
    return map;
  }

  function countEvidence(doc) {
    const ev = doc?.evidence || {};
    return Object.keys(ev).length;
  }

  function classifyDim(dim) {
    const d = String(dim || "");
    if (/局限|limit/i.test(d)) return "extra";
    if (/创新|contribution|innovation|研究贡献/i.test(d)) return "core";
    if (/backbone|方法结构|架构|网络|结构/i.test(d)) return "core";
    if (/数据|dataset|任务/i.test(d)) return "core";
    if (/实验|结果|results|表现|精度/i.test(d)) return "core";
    return "core";
  }

  function buildAiSummary(doc, shortNames, insightMap, dims) {
    const ov = doc.overview || {};
    const highlights = doc.highlights || [];
    const matrix = doc.matrix || [];
    const overview =
      ov.thesis ||
      ov.takeaway ||
      (shortNames.length
        ? `${shortNames.join("、")} 在所选维度上存在方法路线与实验表现差异。`
        : "暂无总结。");

    const findings = [];
    // Performance finding from Results-like insight
    const perfDim = dims.find((d) => /实验|结果|results|表现/i.test(d));
    if (perfDim && insightMap[perfDim]) {
      findings.push({
        title: "性能",
        text: `${insightMap[perfDim].paper} 在「${perfDim}」上相对突出：${
          insightMap[perfDim].reason || "见对照表"
        }`,
      });
    }
    if (highlights.length) {
      findings.push({
        title: "方法",
        text: highlights
          .slice(0, 3)
          .map((h) => `${h.paper}：${h.advantage}`)
          .join("；"),
      });
    } else if (matrix.length) {
      findings.push({
        title: "方法",
        text: matrix
          .slice(0, 3)
          .map((r) => `${r.dimension} → ${r.leader}`)
          .join("；"),
      });
    }
    const task = ov.task;
    if (task) {
      findings.push({
        title: "研究方向",
        text: `共同关注：${task}`,
      });
    }
    if (!findings.length) {
      findings.push({
        title: "关键发现",
        text: "请结合对照表与 Evidence 核对各篇差异。",
      });
    }

    const recommendations = [];
    highlights.slice(0, 3).forEach((h) => {
      recommendations.push({
        goal: h.advantage || "相对优势",
        paper: h.paper,
      });
    });
    if (!recommendations.length && insightMap[perfDim || ""]) {
      recommendations.push({
        goal: "追求更高实验表现",
        paper: insightMap[perfDim].paper,
      });
    }

    return { overview, findings, recommendations };
  }

  function renderTrustStatus(doc, review) {
    const root = $("trust-status");
    if (!root) return;
    const nEv = countEvidence(doc);
    const errors = Number(review.error_count || 0);
    const warns = Number(review.warn_count || 0);
    const ok = review.ok !== false && errors === 0;
    const items = [
      { ok: nEv > 0, label: `Evidence ${nEv || 0}` },
      {
        ok: true,
        label: review.fixed
          ? `已自动修复 (${review.fix_mode || "rules"})`
          : "引用核验已执行",
      },
      {
        ok,
        label: ok
          ? "引用检查通过"
          : `发现问题：错误 ${errors} · 警告 ${warns}`,
      },
    ];
    if (warns > 0) {
      items.push({ ok: false, warn: true, label: `${warns} 个待确认` });
    }
    root.innerHTML = `
      <ul class="trust-list">
        ${items
          .map((it) => {
            const mark = it.warn ? "⚠" : it.ok ? "✓" : "✕";
            const cls = it.warn ? "warn" : it.ok ? "ok" : "bad";
            return `<li class="${cls}"><span class="mark">${mark}</span>${escapeHtml(
              it.label
            )}</li>`;
          })
          .join("")}
      </ul>
      ${
        review.summary
          ? `<p class="muted trust-summary">${escapeHtml(review.summary)}</p>`
          : ""
      }
    `;
    const badge = $("evidence-count-badge");
    if (badge) badge.textContent = nEv ? String(nEv) : "";
  }

  function showCellDetail(payload) {
    const { dim, paper, full, reason, eids } = payload;
    const hint = $("evidence-hint");
    if (hint) hint.textContent = paper && dim ? `${paper} · ${dim}` : "Evidence";
    const ids = eids && eids.length ? eids : extractCiteIds(full);
    const doc = getDocument();
    const evidence = doc?.evidence || {};
    const cites = state.report?.citations || [];

    const resolveHit = (id) =>
      evidence[String(id)] ||
      cites.find((c) => Number(c.index) === Number(id));

    const primary = ids.length ? resolveHit(ids[0]) : null;
    const sourceBlock = primary
      ? `
      <dl class="evidence-meta">
        <div><dt>来源论文</dt><dd>${escapeHtml(
          primary.paper || primary.source || paper || "—"
        )}</dd></div>
        <div><dt>章节</dt><dd>${escapeHtml(primary.section || "—")}</dd></div>
        <div><dt>页码</dt><dd>Page ${escapeHtml(
          String(primary.page ?? "?")
        )}</dd></div>
        <div><dt>引用编号</dt><dd>[${escapeHtml(
          String(primary.index ?? ids[0])
        )}]</dd></div>
      </dl>
      <div class="quote-block">
        <div class="label">原文</div>
        <blockquote>${escapeHtml(primary.snippet || "（无摘录）")}</blockquote>
      </div>`
      : `<p class="muted">该单元格暂无可用 Evidence 条目。</p>`;

    const related = ids
      .slice(1, 5)
      .map((id) => {
        const hit = resolveHit(id);
        if (!hit) return "";
        return `<button type="button" class="related-ev" data-cite="${escapeHtml(
          String(id)
        )}">[${escapeHtml(String(hit.index ?? id))}] ${escapeHtml(
          hit.section || "相关证据"
        )} · p.${escapeHtml(String(hit.page ?? "?"))}</button>`;
      })
      .filter(Boolean)
      .join("");

    const panel = $("evidence-panel");
    if (!panel) return;
    panel.innerHTML = `
      <div class="claim-box">
        <div class="label">当前选择</div>
        <p><strong>${escapeHtml(paper || "—")}</strong> · ${escapeHtml(
      dim || "—"
    )}</p>
        <p class="claim-text">${withCites(full || "—")}</p>
      </div>
      ${
        reason
          ? `<div class="claim-box soft"><div class="label">突出标记</div><p>${withCites(
              reason
            )}</p></div>`
          : ""
      }
      ${sourceBlock}
      ${
        related
          ? `<div class="related-block"><div class="label">相关证据</div>${related}</div>`
          : ""
      }
      ${
        primary?.page != null
          ? `<p class="muted evidence-pdf-hint">原文页码：第 ${escapeHtml(
              String(primary.page)
            )} 页（请对照本地 PDF）</p>`
          : ""
      }
    `;
    panel.querySelectorAll(".cite-ref, .related-ev").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        showCellDetail({
          dim,
          paper,
          full,
          reason,
          eids: [btn.dataset.cite || btn.getAttribute("data-cite")],
        });
      });
    });
  }

  function showCitation(index, claimText) {
    showCellDetail({
      dim: "引用",
      paper: `[${index}]`,
      full: claimText || "",
      reason: "",
      eids: [String(index)],
    });
  }

  function renderCompareTable(opts) {
    const {
      title,
      hint,
      rowKeys,
      shortNames,
      filenames,
      getCell,
      insightMap,
      tableClass,
      storePrefix,
      expandControl,
    } = opts;
    if (!rowKeys.length || !shortNames.length) {
      return `<section class="block"><h3>${escapeHtml(
        title
      )}</h3><p class="muted">无数据</p></section>`;
    }
    const head =
      '<tr><th class="sticky-col">对比项</th>' +
      shortNames.map((n) => `<th>${escapeHtml(n)}</th>`).join("") +
      "</tr>";
    const body = rowKeys
      .map((dim, ri) => {
        const insight = (insightMap && insightMap[dim]) || null;
        const cells = shortNames
          .map((name, i) => {
            const filename = filenames[i];
            const full = getCell(dim, filename, name) || "";
            const preview = truncateCell(full, 130);
            const hot = insight && insight.paper === name;
            const eids = extractCiteIds(full);
            if (hot && insight.eids?.length) {
              insight.eids.forEach((id) => {
                if (!eids.includes(String(id))) eids.push(String(id));
              });
            }
            const cellId = `${storePrefix || "t"}-${ri}-${i}`;
            state.cellStore[cellId] = {
              dim,
              paper: name,
              full,
              reason: hot ? insight.reason || "" : "",
              eids,
            };
            return `<td class="cmp-cell ${
              hot ? "cell-hot" : ""
            }" data-cell-id="${cellId}" title="点击查看完整内容与证据">
              ${hot ? '<span class="hot-mark" title="该维相对突出">★</span>' : ""}
              <div class="cell-preview">${withCites(preview)}</div>
            </td>`;
          })
          .join("");
        return `<tr><th scope="row" class="sticky-col">${escapeHtml(
          dim
        )}</th>${cells}</tr>`;
      })
      .join("");
    return `
      <section class="block matrix-block">
        <div class="block-head row between">
          <h3>${escapeHtml(title)}</h3>
          ${expandControl || ""}
        </div>
        ${hint ? `<p class="muted tight">${escapeHtml(hint)}</p>` : ""}
        <div class="table-wrap wide">
          <table class="compare-table ${tableClass || ""}">
            <thead>${head}</thead>
            <tbody>${body}</tbody>
          </table>
        </div>
      </section>`;
  }

  function bindReportInteractions(root) {
    root.querySelectorAll(".cite-ref").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        showCitation(btn.dataset.cite);
      });
    });
    root.querySelectorAll(".cmp-cell").forEach((el) => {
      el.addEventListener("click", () => {
        root.querySelectorAll(".cmp-cell.active").forEach((c) =>
          c.classList.remove("active")
        );
        el.classList.add("active");
        const payload = state.cellStore[el.dataset.cellId] || {};
        showCellDetail(payload);
      });
    });
    root.querySelectorAll("details.report-acc").forEach((det) => {
      /* native accordion */
    });
    const expandBtn = root.querySelector("[data-expand-dims]");
    if (expandBtn) {
      expandBtn.addEventListener("click", () => {
        state.reportExpandAll = !state.reportExpandAll;
        const doc = getDocument();
        if (doc) renderWorkbench(doc);
      });
    }
    const askBtn = root.querySelector("#btn-report-ask");
    const askInput = root.querySelector("#report-ask-input");
    if (askBtn) {
      askBtn.addEventListener("click", () => {
        runReportAsk(askInput?.value || "").catch(() => {});
      });
    }
    if (askInput) {
      askInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          runReportAsk(askInput.value || "").catch(() => {});
        }
      });
    }
    root.querySelectorAll("[data-report-q]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const q = btn.getAttribute("data-report-q") || "";
        if (askInput) askInput.value = q;
        runReportAsk(q).catch(() => {});
      });
    });
  }

  function showAskEvidence(cite, { question } = {}) {
    const panel = $("evidence-panel");
    const hint = $("evidence-hint");
    if (!panel) return;
    if (!cite) {
      panel.innerHTML = `<p class="muted">未找到该引用对应的 Evidence。</p>`;
      return;
    }
    if (hint) {
      hint.textContent = `${cite.source || "Ask"} · [${cite.index}]`;
    }
    panel.innerHTML = `
      <div class="claim-box">
        <div class="label">Ask Evidence</div>
        <p><strong>[${escapeHtml(String(cite.index))}]</strong>
        ${question ? ` · ${escapeHtml(truncateCell(question, 80))}` : ""}</p>
      </div>
      <dl class="evidence-meta">
        <div><dt>来源论文</dt><dd>${escapeHtml(cite.source || "—")}</dd></div>
        <div><dt>章节</dt><dd>${escapeHtml(cite.section || "—")}</dd></div>
        <div><dt>页码</dt><dd>Page ${escapeHtml(String(cite.page ?? "?"))}</dd></div>
        <div><dt>引用编号</dt><dd>[${escapeHtml(String(cite.index))}]</dd></div>
      </dl>
      <div class="quote-block">
        <div class="label">原文</div>
        <blockquote>${escapeHtml(cite.snippet || "（无摘录）")}</blockquote>
      </div>
      ${
        cite.page != null
          ? `<p class="muted evidence-pdf-hint">原文页码：第 ${escapeHtml(
              String(cite.page)
            )} 页（请对照本地 PDF）</p>`
          : ""
      }
    `;
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function bindAskCitationClicks(root, citations, question) {
    if (!root) return;
    const byIndex = Object.fromEntries(
      (citations || []).map((c) => [String(c.index), c])
    );
    const open = (idx) => {
      const cite = byIndex[String(idx)];
      if (cite) {
        showAskEvidence(cite, { question });
        return;
      }
      // Fallback: compare-report evidence bank (different numbering)
      showCitation(idx, question || "");
    };
    root.querySelectorAll(".cite-ref").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        open(btn.dataset.cite);
      });
    });
    root.querySelectorAll("[data-ask-cite]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        open(el.getAttribute("data-ask-cite"));
      });
    });
  }

  async function runReportAsk(question) {
    const status = $("report-ask-status");
    const result = $("report-ask-result");
    const q = String(question || "").trim();
    const ids = state.task?.paper_ids || [];
    if (ids.length < 2) {
      if (status)
        status.textContent =
          "当前报告缺少 paper_ids，请从 Workspace 重新生成后再追问。";
      return;
    }
    if (!q) {
      if (status) status.textContent = "请输入问题，或点推荐问题。";
      return;
    }
    if (status) status.textContent = "正在分析…";
    try {
      const data = await api("/api/research/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paper_ids: ids, question: q }),
      });
      if (status) {
        status.textContent =
          data.intent === "open_qa" ? "完成 · Evidence 问答" : "完成";
      }
      if (result) {
        result.classList.remove("hidden");
        const citations = data.citations || [];
        state.askCitations = citations;
        const cites = citations
          .map(
            (c) =>
              `<button type="button" class="cite-item ask-cite-btn" data-ask-cite="${escapeHtml(
                String(c.index)
              )}">
              <div><span class="badge">[${escapeHtml(
                String(c.index)
              )}]</span> <span class="muted">${escapeHtml(
                c.source || ""
              )} · ${escapeHtml(c.section || "")} · p.${escapeHtml(
                String(c.page ?? "?")
              )}</span></div>
              <p class="snippet">${escapeHtml(c.snippet || "")}</p>
            </button>`
          )
          .join("");
        result.innerHTML = `
          <p class="rq-answer">${withCites(data.answer || "")}</p>
          <p class="rq-meta muted">intent=${escapeHtml(
            data.intent || "—"
          )} · ${data.needs_llm ? "LLM + Evidence" : "确定性工具"}
          ${citations.length ? ` · 点击 [n] 或下方条目在右侧查看原文` : ""}</p>
          ${cites ? `<div class="rq-cites">${cites}</div>` : ""}
        `;
        bindAskCitationClicks(result, citations, q);
        // Auto-open first citation in the right panel
        if (citations[0]) showAskEvidence(citations[0], { question: q });
      }
    } catch (err) {
      if (status) status.textContent = err.message || String(err);
      if (result) {
        result.classList.remove("hidden");
        result.innerHTML = `<p class="muted">${escapeHtml(
          err.message || String(err)
        )}</p>`;
      }
    }
  }

  function renderWorkbench(doc) {
    state.cellStore = {};
    const papers = doc.papers || [];
    const shortNames = papers.map((p) => p.short_name || p.filename);
    const filenames = papers.map((p) => p.filename);
    const ov = doc.overview || {};
    const matrix = doc.matrix || [];
    const cards = doc.paper_cards || [];
    const analysis = doc.analysis || {};
    const table = doc.table || {};
    const dims = doc.dimensions?.length ? doc.dimensions : Object.keys(table);
    const insightMap = buildInsightMap(matrix, shortNames, dims);
    const review = state.report?.review || doc.review || {};
    const nEv = countEvidence(doc);
    const summary = buildAiSummary(doc, shortNames, insightMap, dims);

    const title =
      shortNames.length >= 2
        ? `${shortNames.slice(0, 2).join(" vs ")}${
            shortNames.length > 2 ? ` 等 ${shortNames.length} 篇` : ""
          }对比报告`
        : shortNames[0] || "对比报告";
    if ($("report-title")) $("report-title").textContent = title;
    const when = formatWhen(state.task?.created_at || state.task?.updated_at);
    if ($("report-meta")) {
      $("report-meta").textContent = [
        when !== "—" ? when : "",
        `${shortNames.length} 篇论文`,
        `${dims.length} 个分析维度`,
        `${nEv} 条 Evidence`,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    renderTrustStatus(doc, review);

    const coreDims = dims.filter((d) => classifyDim(d) === "core");
    const extraDims = dims.filter((d) => classifyDim(d) === "extra");
    const visibleDims = state.reportExpandAll
      ? dims
      : coreDims.length
      ? coreDims
      : dims;
    const expandLabel = state.reportExpandAll
      ? "收起附加维度 ▲"
      : `展开全部维度 ▼${extraDims.length ? `（+${extraDims.length}）` : ""}`;
    const expandControl = dims.length
      ? `<button type="button" class="btn-text" data-expand-dims>${escapeHtml(
          expandLabel
        )}</button>`
      : "";

    const mainTable = renderCompareTable({
      title: "核心比较 Matrix",
      hint: "默认展示核心维度。点击单元格在右侧验证 Evidence。★ 表示该维相对突出。",
      rowKeys: visibleDims,
      shortNames,
      filenames,
      insightMap,
      tableClass: "main-compare",
      storePrefix: "main",
      expandControl,
      getCell: (dim, filename) => (table[dim] || {})[filename] || "",
    });

    const methodRows = ["核心思想", "关键词"];
    const cardBy = Object.fromEntries((cards || []).map((c) => [c.paper, c]));
    const methodTable = renderCompareTable({
      title: "方法差异对照",
      hint: "",
      rowKeys: methodRows,
      shortNames,
      filenames,
      insightMap: {},
      tableClass: "method-compare",
      storePrefix: "method",
      getCell: (dim, filename, shortName) => {
        const card = cardBy[shortName];
        if (dim === "核心思想") {
          return (
            card?.idea ||
            (table["创新点"] || {})[filename] ||
            (table["Backbone"] || {})[filename] ||
            ""
          );
        }
        if (dim === "关键词") {
          return (card?.keywords || []).join(" · ") || "—";
        }
        return "";
      },
    });

    const analysisKeys = Object.keys(analysis);
    const analysisSplits = {};
    analysisKeys.forEach((key) => {
      analysisSplits[key] = splitTextByPapers(analysis[key] || "", shortNames);
    });
    const analysisTable = analysisKeys.length
      ? renderCompareTable({
          title: "深度分析对照",
          hint: "",
          rowKeys: analysisKeys,
          shortNames,
          filenames,
          insightMap: {},
          tableClass: "analysis-compare",
          storePrefix: "analysis",
          getCell: (dim, _filename, shortName) =>
            (analysisSplits[dim]?.cells || {})[shortName] || "—",
        })
      : "";

    const findingsHtml = summary.findings
      .map(
        (f, i) =>
          `<li><strong>${escapeHtml(f.title || `发现 ${i + 1}`)}</strong> — ${escapeHtml(
            f.text
          )}</li>`
      )
      .join("");
    const recHtml = summary.recommendations.length
      ? `<div class="rec-row">${summary.recommendations
          .map(
            (r) =>
              `<button type="button" class="rec-chip" disabled title="来自报告亮点">${escapeHtml(
                r.goal
              )} → <strong>${escapeHtml(r.paper)}</strong></button>`
          )
          .join("")}</div>`
      : "";

    const askExamples = [
      { q: "这几篇论文有什么共同点？", label: "共同点？" },
      { q: "这几篇共同用了哪些数据集？", label: "共同数据集？" },
      { q: "这些论文的方法有什么区别？", label: "方法差异？" },
    ];

    $("report-body").innerHTML = `
      <section class="ai-summary card-soft">
        <h3>AI Summary</h3>
        <p class="muted section-lead">快速理解这几篇论文的核心差异</p>
        <div class="summary-block">
          <h4>一句话结论</h4>
          <p class="summary-overview">${withCites(summary.overview)}</p>
        </div>
        <div class="summary-block">
          <h4>关键发现</h4>
          <ol class="findings-list">${findingsHtml}</ol>
        </div>
        ${
          recHtml
            ? `<div class="summary-block"><h4>推荐选择</h4>${recHtml}</div>`
            : ""
        }
      </section>

      ${mainTable}

      <div class="report-accordions">
        <details class="report-acc">
          <summary>方法差异对照</summary>
          <div class="acc-body">${methodTable}</div>
        </details>
        ${
          analysisTable
            ? `<details class="report-acc"><summary>深度分析对照</summary><div class="acc-body">${analysisTable}</div></details>`
            : ""
        }
        <details class="report-acc">
          <summary>图例与阅读提示</summary>
          <div class="acc-body">
            <p class="muted legend">★ 高亮单元格 = 模型在该维度上的相对突出提示，不是最终排名。点击单元格在右侧核对原文 Evidence。</p>
          </div>
        </details>
      </div>

      <section class="ask-agent-box">
        <h3>Ask PaperAgent</h3>
        <p class="muted">继续探索这些论文</p>
        <div class="query-row">
          <input id="report-ask-input" type="text" placeholder="例如：哪篇论文在小样本场景下表现更好？为什么？" autocomplete="off" />
          <button type="button" id="btn-report-ask" class="btn primary">Ask</button>
        </div>
        <p class="muted research-examples">
          推荐：
          ${askExamples
            .map(
              (ex) =>
                `<button type="button" class="example-link" data-report-q="${escapeHtml(
                  ex.q
                )}">${escapeHtml(ex.label)}</button>`
            )
            .join(" · ")}
        </p>
        <p id="report-ask-status" class="muted"></p>
        <div id="report-ask-result" class="research-result hidden"></div>
      </section>
    `;

    bindReportInteractions($("report-body"));
    const panel = $("evidence-panel");
    if (panel) {
      panel.innerHTML = `
        <div class="evidence-empty">
          <p class="muted">点击左侧 Matrix 单元格或引用编号 [n]，这里展示来源论文、章节、页码与原文摘录。</p>
        </div>`;
    }
  }

  function renderReport() {
    const body = $("report-body");
    if (!state.report) {
      body.innerHTML = `<p class="muted">报告生成后显示在这里。</p>`;
      return;
    }
    const doc = getDocument();
    if (doc) {
      const thesis = doc.overview?.thesis || "";
      if (thesis.includes("not valid JSON")) {
        body.innerHTML = `
          <div class="card" style="border-color:var(--danger)">
            <strong>报告解析失败</strong>
            <p class="muted" style="margin:.5rem 0 0">模型输出不完整。请重新生成；刷新本页也可能自动修复。</p>
          </div>`;
        return;
      }
      renderWorkbench(doc);
      return;
    }
    body.innerHTML = `<pre class="legacy-md">${escapeHtml(state.report.markdown || "")}</pre>`;
  }

  async function refreshPapers() {
    state.papers = await api("/api/papers");
    renderPapers();
  }

  async function refreshTask({ navigateOnComplete = false } = {}) {
    if (!state.taskId) return;
    const prevStatus = state.task?.status || "";
    state.task = await api(`/api/comparisons/${state.taskId}`);
    updateResultPanel();
    if (state.task.status === "completed") {
      state.report = await api(`/api/comparisons/${state.taskId}/report`);
      renderReport();
      // Only leave the current view when a running compare just finished.
      // Do not jump here for an old completed task while the user is uploading.
      if (navigateOnComplete && prevStatus && prevStatus !== "completed") {
        stopPoll();
        refreshHistory().catch(() => {});
        navigate("report", { taskId: state.taskId });
      }
    } else if (state.task.status === "failed") {
      if (navigateOnComplete) stopPoll();
    }
  }

  function papersStillProcessing() {
    return state.papers.some(
      (p) => !["ready", "failed"].includes(String(p.status || ""))
    );
  }

  function startPoll({ papers = true, task = false } = {}) {
    stopPoll();
    state.pollTimer = setInterval(() => {
      const jobs = [];
      if (papers) {
        jobs.push(
          refreshPapers()
            .then(() => {
              // Upload-only polls should stop once ingest settles.
              if (!task && !papersStillProcessing()) stopPoll();
            })
            .catch(() => {})
        );
      }
      if (task) {
        jobs.push(refreshTask({ navigateOnComplete: true }).catch(() => {}));
      }
      return Promise.all(jobs);
    }, 2500);
  }

  function stopPoll() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || "");
        resolve(dataUrl.split(",")[1] || "");
      };
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }

  function findLocalDuplicate(filename) {
    const key = String(filename || "").split(/[/\\]/).pop().toLowerCase();
    return state.papers.find(
      (p) => String(p.filename || "").split(/[/\\]/).pop().toLowerCase() === key
    );
  }

  async function uploadFiles(files) {
    const status = $("upload-status");
    status.textContent = "上传中…";
    let uploaded = 0;
    const skipped = [];
    for (const file of files) {
      const local = findLocalDuplicate(file.name);
      if (local) {
        skipped.push(file.name);
        continue;
      }
      try {
        const content_base64 = await fileToBase64(file);
        await api("/api/papers/upload", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: file.name, content_base64 }),
        });
        uploaded += 1;
      } catch (err) {
        if (err.status === 409 || err.detail?.code === "duplicate_filename") {
          skipped.push(file.name);
          continue;
        }
        throw err;
      }
    }

    if (uploaded) {
      status.textContent =
        `新上传 ${uploaded} 个文件，后台解析中…完成后可到「对比配置」勾选生成报告。`;
    } else if (skipped.length) {
      status.textContent = "未上传新文件（存在同名论文）。";
    } else {
      status.textContent = "没有可上传的文件。";
    }

    if (skipped.length) {
      const names = skipped.map((n, i) => `${i + 1}. ${n}`).join("\n");
      // Native browser dialog: overlays the page, blocks until OK.
      window.alert(
        "论文已入库\n\n" +
          "以下 PDF 已在论文库中，不会重复上传，也不会再次 Embedding：\n\n" +
          names +
          "\n\n请直接在列表中勾选使用。"
      );
    }

    await refreshPapers();
    // Only poll paper ingest status — never auto-open an old report.
    if (uploaded) startPoll({ papers: true, task: false });
  }

  function renderResearchResult(data) {
    const root = $("research-result");
    if (!root) return;
    if (!data) {
      root.classList.add("hidden");
      root.innerHTML = "";
      return;
    }
    root.classList.remove("hidden");
    const shared = new Set(data.shared_datasets || []);
    const hasTable = (data.per_paper || []).some(
      (p) =>
        (p.datasets || []).length ||
        p.task ||
        p.method ||
        p.main_oa ||
        p.year
    );
    const rows = (data.per_paper || [])
      .map((p) => {
        const tags = (p.datasets || [])
          .map((d) => {
            const cls = shared.has(d) ? "rq-tag shared" : "rq-tag";
            return `<span class="${cls}">${escapeHtml(d)}</span>`;
          })
          .join("") || `<span class="muted">—</span>`;
        const extra = [p.year, p.task, p.method, p.main_oa]
          .filter(Boolean)
          .join(" · ");
        return `<tr>
          <td><button type="button" class="btn-text rq-paper" data-paper-id="${escapeHtml(
            p.paper_id
          )}">${escapeHtml(p.short_name || p.filename || p.paper_id)}</button>
          ${extra ? `<div class="muted" style="font-size:.82rem">${escapeHtml(extra)}</div>` : ""}
          </td>
          <td>${tags}</td>
        </tr>`;
      })
      .join("");
    const citations = data.citations || [];
    const citesHtml = citations.length
      ? `<div class="rq-cites">
          <div class="label">Evidence</div>
          ${citations
            .map(
              (c) => `<div class="cite-item">
              <div><span class="badge">[${escapeHtml(
                String(c.index)
              )}]</span>
              <span class="muted"> ${escapeHtml(c.source || "")} · ${escapeHtml(
                c.section || ""
              )} · p.${escapeHtml(String(c.page ?? "?"))}</span></div>
              <p class="snippet">${escapeHtml(c.snippet || "")}</p>
            </div>`
            )
            .join("")}
        </div>`
      : "";
    const suggestions = (data.suggestions || [])
      .map(
        (s) =>
          `<button type="button" class="example-link rq-suggest" data-q="${escapeHtml(
            s
          )}">${escapeHtml(s)}</button>`
      )
      .join(" · ");
    const toolLabel = data.tool || data.intent || "—";
    const routed =
      data.intent === "open_qa"
        ? "Evidence 问答"
        : data.intent && data.intent !== "unknown"
        ? `路由：${escapeHtml(data.intent)}`
        : "未路由到工具";
    root.innerHTML = `
      <p class="rq-answer">${withCites(data.answer || "")}</p>
      <p class="rq-meta">${routed} · 工具：${escapeHtml(toolLabel)} · ${
        data.needs_llm ? "LLM + Evidence" : "确定性计算"
      }${data.source ? ` · ${escapeHtml(data.source)}` : ""}${
        data.hint ? ` · ${escapeHtml(data.hint)}` : ""
      }</p>
      ${citesHtml}
      ${
        suggestions
          ? `<p class="rq-suggestions muted">可试：${suggestions}</p>`
          : ""
      }
      ${
        hasTable
          ? `<table class="research-table">
        <thead><tr><th>论文</th><th>数据集</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`
          : ""
      }
    `;
    root.querySelectorAll(".rq-paper").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-paper-id");
        if (!id) return;
        state.selected.add(id);
        renderPapers();
        navigate("workspace");
        requestAnimationFrame(() => {
          const card = document.querySelector(
            `#paper-list input[data-select-id="${CSS.escape(id)}"]`
          );
          card?.closest(".paper-card, article, .card")?.scrollIntoView({
            behavior: "smooth",
            block: "center",
          });
        });
      });
    });
    root.querySelectorAll(".cite-ref").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const idx = btn.dataset.cite;
        const hit = citations.find((c) => String(c.index) === String(idx));
        if (!hit) return;
        const panel = $("research-result");
        const el = panel?.querySelector(".rq-cites");
        el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    });
    root.querySelectorAll(".rq-suggest").forEach((btn) => {
      btn.addEventListener("click", () => {
        runResearchQuery(btn.getAttribute("data-q") || "").catch(() => {});
      });
    });
  }

  async function runResearchQuery(question) {
    const status = $("research-status");
    const q = (question || $("research-question")?.value || "").trim();
    if ($("research-question") && question) $("research-question").value = q;
    if (state.selected.size < 1) {
      if (status) status.textContent = "请先勾选至少 1 篇论文。";
      return;
    }
    if (state.selected.size > 5) {
      if (status) status.textContent = "最多选择 5 篇论文。";
      return;
    }
    if (!q) {
      if (status) status.textContent = "请输入研究问题，或点下方示例。";
      return;
    }
    if (status) status.textContent = "正在分析…";
    setAnalysisMode("ask");
    try {
      const data = await api("/api/research/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          paper_ids: [...state.selected],
          question: q,
        }),
      });
      state.lastAskResult = data;
      renderResearchResult(data);
      updateResultPanel();
      if (status) {
        if (data.intent === "open_qa") status.textContent = "完成 · Evidence 问答";
        else if (
          data.tool ||
          ["dataset_intersection", "commonality"].includes(data.intent)
        )
          status.textContent = "完成";
        else status.textContent = "未匹配到确定性工具";
      }
    } catch (err) {
      state.lastAskResult = null;
      renderResearchResult(null);
      updateResultPanel();
      if (status) status.textContent = err.message || String(err);
    }
  }

  async function startCompare() {
    const status = $("config-status");
    const ids = [...state.selected];
    if (ids.length < 2 || ids.length > 5) {
      status.textContent = "请勾选 2–5 篇 ready 论文";
      return;
    }
    const dims = [...state.dimSelected];
    if (!dims.length) {
      status.textContent = "请至少选择一个对比维度";
      return;
    }
    try {
      const cfg = await api("/api/settings/llm");
      if (!cfg.configured || !cfg.has_api_key) {
        promptApiConfig(
          "尚未配置 API，无法生成对比报告。\n\n请先填写 API Key 与 Model ID 并保存。"
        );
        status.textContent = "请先完成 API 配置";
        return;
      }
    } catch (err) {
      status.textContent = err.message || String(err);
      return;
    }
    status.textContent = "创建任务…";
    $("btn-primary-action").disabled = true;
    try {
      const task = await api("/api/comparisons", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paper_ids: ids, dimensions: dims }),
      });
      state.taskId = task.id;
      localStorage.setItem("pa_task_id", task.id);
      state.task = task;
      state.report = null;
      state.lastAskResult = null;
      renderReport();
      status.textContent = `任务已创建：${task.id}`;
      setAnalysisMode("compare");
      navigate("workspace");
      updateResultPanel();
      const panel = $("result-panel");
      if (panel) panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
      startPoll({ papers: true, task: true });
    } catch (err) {
      if (err.detail?.code === "missing_api_config" || err.status === 400) {
        const msg =
          (typeof err.detail === "object" && err.detail?.message) ||
          err.message ||
          String(err);
        if (String(msg).includes("API") || err.detail?.code === "missing_api_config") {
          promptApiConfig(msg);
          status.textContent = "请先完成 API 配置";
        } else {
          status.textContent = msg;
        }
      } else {
        status.textContent = err.message || String(err);
      }
    } finally {
      $("btn-primary-action").disabled = false;
    }
  }

  function exportMd() {
    if (!state.report?.markdown) return;
    const blob = new Blob([state.report.markdown], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `compare-${state.taskId || "report"}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function exportJson() {
    const doc = getDocument();
    if (!doc) return;
    const blob = new Blob([JSON.stringify(doc, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `compare-${state.taskId || "report"}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function bind() {
    $("auth-tab-login")?.addEventListener("click", () => setAuthMode("login"));
    $("auth-tab-register")?.addEventListener("click", () =>
      setAuthMode("register")
    );
    $("auth-form")?.addEventListener("submit", (e) => {
      submitAuth(e).catch(() => {});
    });
    $("btn-logout")?.addEventListener("click", logout);
    $("settings-form")?.addEventListener("submit", (e) => {
      saveSettings(e).catch(() => {});
    });
    $("btn-test-settings")?.addEventListener("click", () => {
      testSettings().catch(() => {});
    });
    $("btn-toggle-key")?.addEventListener("click", () => {
      const input = $("set-api-key");
      const btn = $("btn-toggle-key");
      if (!input || !btn) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "隐藏" : "显示";
    });
    $("btn-user-menu")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const panel = $("user-menu-panel");
      const btn = $("btn-user-menu");
      if (!panel || !btn) return;
      const open = panel.classList.toggle("hidden") === false;
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    $("btn-open-settings")?.addEventListener("click", () => {
      $("user-menu-panel")?.classList.add("hidden");
      navigate("settings");
    });
    $("btn-settings-back")?.addEventListener("click", () => navigate("workspace"));
    $("btn-back-reports")?.addEventListener("click", () => navigate("reports"));
    $("btn-open-report")?.addEventListener("click", () => {
      if (state.taskId && state.task?.status === "completed") {
        navigate("report", { taskId: state.taskId });
      }
    });
    $("btn-clear-selection")?.addEventListener("click", () => {
      state.selected.clear();
      renderPapers();
    });
    $("btn-dim-all")?.addEventListener("click", () => {
      state.dimensions.forEach((d) => state.dimSelected.add(d.key));
      renderDimensions();
    });
    document.querySelectorAll(".mode-card").forEach((btn) => {
      btn.addEventListener("click", () => setAnalysisMode(btn.dataset.mode));
    });
    document.addEventListener("click", () => {
      $("user-menu-panel")?.classList.add("hidden");
      $("btn-user-menu")?.setAttribute("aria-expanded", "false");
    });
    $("user-menu-panel")?.addEventListener("click", (e) => e.stopPropagation());

    document.querySelectorAll("#tabs button").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.view));
    });
    window.addEventListener("hashchange", () => {
      applyRoute().catch(() => {});
    });
    $("file-input").addEventListener("change", (e) => {
      const files = [...(e.target.files || [])];
      if (files.length) {
        uploadFiles(files).catch((err) => {
          $("upload-status").textContent = err.message || String(err);
        });
      }
      e.target.value = "";
    });
    $("btn-primary-action")?.addEventListener("click", () => {
      if (state.analysisMode === "ask") runResearchQuery().catch(() => {});
      else startCompare();
    });
    $("btn-research-query")?.addEventListener("click", () => {
      runResearchQuery().catch(() => {});
    });
    $("research-question")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runResearchQuery().catch(() => {});
      }
    });
    document.querySelectorAll(".example-link").forEach((btn) => {
      btn.addEventListener("click", () => {
        runResearchQuery(btn.getAttribute("data-q") || "").catch(() => {});
      });
    });
    // Rotate Ask placeholders
    const qInput = $("research-question");
    if (qInput) {
      const tips = [
        "这几篇论文有什么共同点？",
        "哪些论文使用了相同数据集？",
        "这些论文的方法有什么区别？",
        "哪篇论文创新最大？",
      ];
      let tipIdx = 0;
      setInterval(() => {
        if (document.activeElement === qInput || qInput.value) return;
        tipIdx = (tipIdx + 1) % tips.length;
        qInput.placeholder = tips[tipIdx];
      }, 5000);
    }
    $("btn-export").addEventListener("click", exportMd);
    $("btn-export-json").addEventListener("click", exportJson);
    $("btn-refresh-history").addEventListener("click", () => {
      refreshHistory().catch((err) => {
        $("history-list").innerHTML = `<p class="muted">${escapeHtml(
          err.message || String(err)
        )}</p>`;
      });
    });
    const nameInput = $("filter-name");
    if (nameInput) {
      const applyName = () => {
        state.filterName = nameInput.value || "";
        renderPapers();
      };
      nameInput.addEventListener("input", applyName);
      nameInput.addEventListener("search", applyName);
      nameInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          applyName();
        }
      });
    }
    $("filter-dataset").addEventListener("change", (e) => {
      state.filterDataset = e.target.value;
      renderPapers();
    });
    $("filter-task").addEventListener("change", (e) => {
      state.filterTask = e.target.value;
      renderPapers();
    });
    $("filter-method").addEventListener("change", (e) => {
      state.filterMethod = e.target.value;
      renderPapers();
    });
    initWorkspaceSplitters();
  }

  /** Drag handles between Workspace columns; widths persist in localStorage. */
  function initWorkspaceSplitters() {
    const grid = $("ws-grid");
    const split0 = $("ws-split-0");
    const split1 = $("ws-split-1");
    if (!grid || !split0 || !split1) return;

    const KEY = "pa_ws_col_pct";
    const MIN = 16;
    const DEFAULT = [28, 44, 28];
    let cols = DEFAULT.slice();
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) || "null");
      if (
        Array.isArray(saved) &&
        saved.length === 3 &&
        saved.every((n) => Number.isFinite(Number(n)))
      ) {
        cols = saved.map(Number);
      }
    } catch {
      /* keep default */
    }

    const normalize = (arr) => {
      const next = arr.map((n) => Math.max(MIN, Number(n) || MIN));
      const sum = next[0] + next[1] + next[2];
      if (sum <= 0) return DEFAULT.slice();
      return next.map((n) => (n / sum) * 100);
    };

    const apply = (arr) => {
      cols = normalize(arr);
      grid.style.gridTemplateColumns = `${cols[0]}fr 8px ${cols[1]}fr 8px ${cols[2]}fr`;
    };

    const persist = () => {
      try {
        localStorage.setItem(KEY, JSON.stringify(cols.map((n) => Math.round(n * 10) / 10)));
      } catch {
        /* ignore */
      }
    };

    const canResize = () => window.matchMedia("(min-width: 1101px)").matches;

    apply(cols);

    const startDrag = (index, clientX) => {
      if (!canResize()) return null;
      const rect = grid.getBoundingClientRect();
      const total = Math.max(rect.width, 1);
      const startX = clientX;
      const startCols = cols.slice();
      grid.classList.add("is-resizing");
      const active = index === 0 ? split0 : split1;
      active.classList.add("is-active");
      return { index, total, startX, startCols, active };
    };

    const onMove = (drag, clientX) => {
      if (!drag) return;
      const dxPct = ((clientX - drag.startX) / drag.total) * 100;
      const next = drag.startCols.slice();
      if (drag.index === 0) {
        next[0] = drag.startCols[0] + dxPct;
        next[1] = drag.startCols[1] - dxPct;
      } else {
        next[1] = drag.startCols[1] + dxPct;
        next[2] = drag.startCols[2] - dxPct;
      }
      apply(next);
    };

    const endDrag = (drag) => {
      if (!drag) return;
      grid.classList.remove("is-resizing");
      drag.active.classList.remove("is-active");
      persist();
    };

    [split0, split1].forEach((el, index) => {
      el.addEventListener("pointerdown", (e) => {
        if (e.button != null && e.button !== 0) return;
        e.preventDefault();
        el.setPointerCapture?.(e.pointerId);
        let drag = startDrag(index, e.clientX);
        const move = (ev) => onMove(drag, ev.clientX);
        const up = () => {
          endDrag(drag);
          drag = null;
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", up);
          window.removeEventListener("pointercancel", up);
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
        window.addEventListener("pointercancel", up);
      });

      el.addEventListener("keydown", (e) => {
        if (!canResize()) return;
        const step = e.shiftKey ? 4 : 2;
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        const dir = e.key === "ArrowLeft" ? -step : step;
        const next = cols.slice();
        if (index === 0) {
          next[0] += dir;
          next[1] -= dir;
        } else {
          next[1] += dir;
          next[2] -= dir;
        }
        apply(next);
        persist();
      });
    });

    window.addEventListener("resize", () => {
      if (!canResize()) {
        grid.style.gridTemplateColumns = "";
      } else {
        apply(cols);
      }
    });
  }

  async function bootApp() {
    setAnalysisMode(state.analysisMode);
    try {
      state.dimensions = await api("/api/dimensions");
      renderDimensions();
      await refreshPapers();
      refreshHistory().catch(() => {});
      if (state.taskId) {
        await refreshTask({ navigateOnComplete: false });
        if (
          state.task &&
          !["completed", "failed"].includes(state.task.status)
        ) {
          startPoll({ papers: true, task: true });
        } else if (papersStillProcessing()) {
          startPoll({ papers: true, task: false });
        }
      } else if (papersStillProcessing()) {
        startPoll({ papers: true, task: false });
      }
      await applyRoute();
    } catch (err) {
      const el = $("upload-status");
      if (el) el.textContent = "API 未就绪：" + (err.message || err);
      await applyRoute();
    }
  }

  async function boot() {
    bind();
    setAuthMode("login");
    const ok = await ensureSession();
    if (ok) await bootApp();
  }

  boot();
})();
