"use strict";

const csrf = document.querySelector('meta[name="csrf-token"]').content;
const signedIn = document.body.dataset.signedIn === "true";

function setStatus(element, message, state) {
  element.textContent = message;
  element.classList.toggle("is-error", state === "error");
  element.classList.toggle("is-success", state === "success");
}

function markMissingImage(image) {
  if (image instanceof HTMLImageElement && image.closest(".cover-frame")) {
    image.closest(".cover-frame").classList.add("cover-missing");
  }
}

document.addEventListener("error", (event) => markMissingImage(event.target), true);
for (const image of document.querySelectorAll(".cover-frame img")) {
  if (image.complete && image.naturalWidth === 0) markMissingImage(image);
}

const firstInvalid = document.querySelector('[data-form-errors] [aria-invalid="true"]');
if (firstInvalid) firstInvalid.focus();

function sendSearch(endpoint, query, tag) {
  if (!signedIn || !query.trim() || !endpoint) return;
  fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify({ q: query, tag }),
    keepalive: true,
  }).catch(() => {});
}

function startCatalog() {
  const section = document.querySelector("[data-discovery]");
  const form = document.querySelector("[data-live-search]");
  if (!section || !form) return;
  const result = section.querySelector("[data-catalog-results]");
  const announcement = section.querySelector("[data-search-announcement]");
  const error = section.querySelector("[data-search-error]");
  const hero = document.querySelector("[data-discovery-hero]");
  const input = form.elements.q;
  let timer;
  let composing = false;
  let active;
  let lastAttempt;

  function cancel() {
    clearTimeout(timer);
    if (active) active.abort();
  }

  function paramsWithQuery() {
    const params = new URLSearchParams(location.search);
    const query = input.value.trim();
    if (query) params.set("q", query);
    else params.delete("q");
    params.delete("page");
    return params;
  }

  async function update(params, options = {}) {
    cancel();
    const controller = new AbortController();
    active = controller;
    lastAttempt = { params, options };
    error.hidden = true;
    result.setAttribute("aria-busy", "true");
    announcement.textContent = "正在更新歌单。";
    try {
      const response = await fetch(section.dataset.endpoint + "?" + params, { signal: controller.signal });
      if (!response.ok) throw new Error("Catalog request failed");
      const data = await response.json();
      if (controller.signal.aborted || active !== controller) return;
      result.innerHTML = data.fragment;
      hero.hidden = Boolean(data.q || data.tag || data.page > 1);
      announcement.textContent = "找到 " + data.total + " 份歌单。";
      if (options.syncInput) input.value = data.q;
      const clean = new URLSearchParams();
      if (data.q) clean.set("q", data.q);
      if (data.tag) clean.set("tag", data.tag);
      if (data.sort !== "popular") clean.set("sort", data.sort);
      if (data.page > 1) clean.set("page", String(data.page));
      const target = form.action + (clean.size ? "?" + clean : "");
      if (!options.restore && target !== location.href) {
        if (options.push) history.pushState(null, "", target);
        else history.replaceState(null, "", target);
      }
      for (const link of document.querySelectorAll("[data-login-return]")) {
        const login = new URL(link.href);
        login.searchParams.set("next", location.pathname + location.search);
        link.href = login.href;
      }
      if (options.record) sendSearch(section.dataset.historyEndpoint, data.q, data.tag);
      if (options.focus === "sort") result.querySelector("select").focus({ preventScroll: true });
      if (options.focus === "tag") result.querySelector(".chip-selected").focus({ preventScroll: true });
      if (options.scroll) section.scrollIntoView({ block: "start" });
    } catch (failure) {
      if (failure.name !== "AbortError" && active === controller) {
        error.hidden = false;
        announcement.textContent = "更新歌单失败。";
      }
    } finally {
      if (active === controller) {
        result.setAttribute("aria-busy", "false");
        active = null;
      }
    }
  }

  function schedule() {
    cancel();
    if (!composing) timer = setTimeout(() => update(paramsWithQuery()), 250);
  }

  input.addEventListener("compositionstart", () => { composing = true; cancel(); });
  input.addEventListener("compositionend", () => { composing = false; schedule(); });
  input.addEventListener("input", (event) => { if (!event.isComposing) schedule(); });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!composing) update(paramsWithQuery(), { push: true, record: true });
  });
  section.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-catalog-link]");
    if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const params = new URL(link.href).searchParams;
    if (link.classList.contains("chip")) {
      const query = input.value.trim();
      if (query) params.set("q", query);
      else params.delete("q");
      params.delete("page");
    }
    update(params, {
      push: true, syncInput: true, scroll: Boolean(link.closest(".pagination")),
      focus: link.classList.contains("chip") ? "tag" : null,
    });
  });
  section.addEventListener("change", (event) => {
    if (!event.target.matches("[data-catalog-sort] select")) return;
    const params = paramsWithQuery();
    params.set("sort", event.target.value);
    update(params, { push: true, focus: "sort" });
  });
  section.querySelector("[data-search-retry]").addEventListener("click", () => {
    if (lastAttempt) update(lastAttempt.params, lastAttempt.options);
  });
  window.addEventListener("popstate", () => {
    const params = new URLSearchParams(location.search);
    input.value = params.get("q") || "";
    update(params, { restore: true, syncInput: true });
  });
}

startCatalog();

const basicSearch = document.querySelector(".search-form:not([data-live-search])");
if (basicSearch) {
  basicSearch.addEventListener("submit", () => {
    sendSearch(basicSearch.dataset.historyEndpoint, basicSearch.elements.q.value, "");
  });
}

const trackList = document.querySelector(".track-list");
if (trackList) {
  // 旧收藏链接、数据分析页均可直达歌曲。展开后只保留一份正文。
  const openLinkedSong = () => {
    const target = document.getElementById(location.hash.slice(1));
    if (!target?.matches("details.song-discussion")) return;
    target.open = true;
    target.scrollIntoView({ block: "start" });
  };
  openLinkedSong();
  window.addEventListener("hashchange", openLinkedSong);
  for (const button of trackList.querySelectorAll("[data-collapse-comments]")) {
    button.hidden = false;
  }
  trackList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-collapse-comments]");
    if (!button) return;
    const discussion = button.closest("details");
    discussion.open = false;
    const header = discussion.querySelector("summary");
    header.focus({ preventScroll: true });
    header.scrollIntoView({ block: "nearest" });
  });
}

for (const stars of document.querySelectorAll(".stars")) {
  const clearPreview = () => stars.querySelector(".is-preview")?.classList.remove("is-preview");
  stars.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || stars.closest("fieldset").disabled) return;
    const option = event.target.closest(".star-option");
    if (option?.classList.contains("is-preview")) return;
    clearPreview();
    option?.classList.add("is-preview");
  });
  for (const type of ["pointerleave", "pointercancel", "pointerdown", "keydown", "change"]) {
    stars.addEventListener(type, clearPreview);
  }
  const form = stars.closest("form");
  stars.addEventListener("change", (event) => {
    const value = event.target.value;
    const saved = value === form.dataset.confirmed;
    setStatus(form.querySelector("[data-rating-status]"), saved ? "已评 " + value + " 星" : "已选 " + value + " 星，待保存");
  });
}

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-rating-form]");
  if (!form) return;
  event.preventDefault();
  if (form.getAttribute("aria-busy") === "true") return;
  const selected = form.querySelector('input[name="stars"]:checked');
  if (!selected) return;
  const fieldset = form.querySelector("fieldset");
  const button = form.querySelector('button[type="submit"]');
  const status = form.querySelector("[data-rating-status]");
  const refresh = form.querySelector("[data-rating-refresh]");
  const shouldRestoreFocus = document.activeElement === button;
  form.setAttribute("aria-busy", "true");
  fieldset.disabled = true;
  button.disabled = true;
  setStatus(status, "正在保存评分…");
  try {
    const response = await fetch(form.dataset.ratingApi, {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ stars: Number(selected.value) }),
    });
    const data = await response.json();
    if (!response.ok) {
      const previous = form.dataset.confirmed;
      const prefix = previous ? "当前保存的是 " + previous + " 星。" : "当前尚未保存评分。";
      setStatus(status, (data.error || "评分保存失败，请重试。") + " " + prefix, "error");
      return;
    }
    form.dataset.confirmed = String(data.stars);
    setStatus(status, "已保存 " + data.stars + " 星", "success");
    if (refresh && data.changed) refresh.hidden = false;
  } catch {
    setStatus(status, "暂时无法确认保存结果，请重试。", "error");
  } finally {
    form.removeAttribute("aria-busy");
    fieldset.disabled = false;
    button.disabled = false;
    if (shouldRestoreFocus && document.activeElement === document.body) button.focus({ preventScroll: true });
  }
});

const recommendationPage = document.querySelector("[data-recommendation-page]");
const refreshButton = recommendationPage?.querySelector("[data-refresh-recommendations]");
if (refreshButton) {
  refreshButton.addEventListener("click", async () => {
    const status = recommendationPage.querySelector("[data-recommendation-status]");
    const result = recommendationPage.querySelector("[data-recommendation-results]");
    refreshButton.disabled = true;
    result.setAttribute("aria-busy", "true");
    setStatus(status, "正在更新推荐…");
    try {
      const response = await fetch(recommendationPage.dataset.refreshUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ method: recommendationPage.dataset.method }),
      });
      if (!response.ok) throw new Error("Recommendation request failed");
      const data = await response.json();
      result.innerHTML = data.fragment;
      setStatus(status, "推荐已更新，共 " + data.count + " 份歌单。", "success");
    } catch {
      setStatus(status, "暂时无法更新推荐，原列表已保留。请重试。", "error");
    } finally {
      result.removeAttribute("aria-busy");
      refreshButton.disabled = false;
    }
  });
}
