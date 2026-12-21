"use strict";

const csrf = document.querySelector('meta[name="csrf-token"]').content;
const signedIn = document.body.dataset.signedIn === "true";
const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");

const revealObserver = !motionPreference.matches && "IntersectionObserver" in window
  ? new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      const order = Number(target.style.getPropertyValue("--reveal-order")) || 0;
      target.classList.add("is-visible");
      revealObserver.unobserve(target);
      window.setTimeout(() => {
        target.classList.remove("is-visible");
        target.removeAttribute("data-reveal");
        target.style.removeProperty("--reveal-order");
      }, 950 + order * 65);
    }
  }, { rootMargin: "40px 0px -30px", threshold: .06 })
  : null;

function prepareReveals(root = document) {
  if (!revealObserver) return;
  const elements = root.querySelectorAll(".hero, .page-heading, .playlist-card, .account-layout, .dashboard-stats > div, .chart-panel");
  const fresh = [...elements].filter((element) => !element.dataset.revealReady);
  if (!fresh.length) return;
  document.documentElement.classList.add("motion-ready");
  fresh.forEach((element, index) => {
    element.dataset.revealReady = "true";
    element.dataset.reveal = "";
    element.style.setProperty("--reveal-order", String(index % 4));
    revealObserver.observe(element);
  });
}

const topbar = document.querySelector(".topbar");
let scrollFrame;
function syncScrollUI() {
  topbar?.classList.toggle("is-scrolled", window.scrollY > 8);
  const distance = document.documentElement.scrollHeight - window.innerHeight;
  const progress = distance > 0 ? Math.min(window.scrollY / distance, 1) : 0;
  document.documentElement.style.setProperty("--scroll-progress", String(progress));
  scrollFrame = null;
}
function requestScrollSync() {
  if (!scrollFrame) scrollFrame = requestAnimationFrame(syncScrollUI);
}
syncScrollUI();
window.addEventListener("scroll", requestScrollSync, { passive: true });
window.addEventListener("resize", requestScrollSync, { passive: true });

const expressiveMotion = !motionPreference.matches && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
if (expressiveMotion) {
  let pointerFrame;
  document.addEventListener("pointermove", (event) => {
    if (pointerFrame) cancelAnimationFrame(pointerFrame);
    pointerFrame = requestAnimationFrame(() => {
      document.documentElement.style.setProperty("--pointer-x", `${event.clientX}px`);
      document.documentElement.style.setProperty("--pointer-y", `${event.clientY}px`);
    });
  }, { passive: true });

  document.addEventListener("pointermove", (event) => {
    const card = event.target instanceof Element ? event.target.closest(".playlist-card") : null;
    if (!card) return;
    const bounds = card.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width;
    const y = (event.clientY - bounds.top) / bounds.height;
    card.style.setProperty("--card-rx", `${(.5 - y) * 5}deg`);
    card.style.setProperty("--card-ry", `${(x - .5) * 5}deg`);
    card.style.setProperty("--shine-x", `${x * 100}%`);
    card.style.setProperty("--shine-y", `${y * 100}%`);
  }, { passive: true });
  document.addEventListener("pointerout", (event) => {
    const card = event.target instanceof Element ? event.target.closest(".playlist-card") : null;
    if (!card || (event.relatedTarget instanceof Node && card.contains(event.relatedTarget))) return;
    for (const property of ["--card-rx", "--card-ry", "--shine-x", "--shine-y"]) card.style.removeProperty(property);
  }, { passive: true });
}

const searchInput = document.querySelector("#catalog-search");
if (searchInput) {
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const isTyping = target instanceof HTMLElement && (target.matches("input, textarea, select") || target.isContentEditable);
    if (event.key === "/" && !isTyping && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    }
    if (event.key === "Escape" && document.activeElement === searchInput && searchInput.value) {
      searchInput.value = "";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
}

const hero = document.querySelector(".hero");
if (hero && expressiveMotion) {
  let frame;
  hero.addEventListener("pointermove", (event) => {
    if (frame) cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const bounds = hero.getBoundingClientRect();
      const x = (event.clientX - bounds.left) / bounds.width - .5;
      const y = (event.clientY - bounds.top) / bounds.height - .5;
      hero.style.setProperty("--feature-x", `${x * 9}px`);
      hero.style.setProperty("--feature-y", `${y * 9}px`);
      hero.style.setProperty("--glow-x", `${x * 38}px`);
      hero.style.setProperty("--glow-y", `${y * 38}px`);
    });
  });
  hero.addEventListener("pointerleave", () => {
    if (frame) cancelAnimationFrame(frame);
    for (const property of ["--feature-x", "--feature-y", "--glow-x", "--glow-y"]) hero.style.removeProperty(property);
  });
}

function animateCounters() {
  if (motionPreference.matches) return;
  const formatter = new Intl.NumberFormat("zh-CN");
  for (const element of document.querySelectorAll("[data-count]")) {
    const target = Number(element.dataset.count);
    if (!Number.isFinite(target) || target < 1) continue;
    const startedAt = performance.now();
    const tick = (now) => {
      const progress = Math.min((now - startedAt) / 750, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      element.textContent = formatter.format(Math.round(target * eased));
      if (progress < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
}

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
    params.delete("song_page");
    return params;
  }

  async function update(params, options = {}) {
    cancel();
    const controller = new AbortController();
    active = controller;
    lastAttempt = { params, options };
    error.hidden = true;
    result.setAttribute("aria-busy", "true");
    announcement.textContent = "正在更新搜索结果。";
    try {
      const response = await fetch(section.dataset.endpoint + "?" + params, { signal: controller.signal });
      if (!response.ok) throw new Error("Catalog request failed");
      const data = await response.json();
      if (controller.signal.aborted || active !== controller) return;
      result.innerHTML = data.fragment;
      prepareReveals(result);
      hero.hidden = Boolean(data.q);
      announcement.textContent = data.q ? `找到 ${data.song_total} 首歌曲、${data.total} 份歌单。` : `找到 ${data.total} 份歌单。`;
      if (options.syncInput) input.value = data.q;
      const clean = new URLSearchParams();
      if (data.q) clean.set("q", data.q);
      if (data.tag) clean.set("tag", data.tag);
      if (data.sort !== "popular") clean.set("sort", data.sort);
      if (data.page > 1) clean.set("page", String(data.page));
      if (data.song_page > 1) clean.set("song_page", String(data.song_page));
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
      if (options.scroll) (document.getElementById(options.scroll.slice(1)) || section).scrollIntoView({ block: "start" });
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
      params.delete("song_page");
    }
    update(params, {
      push: true, syncInput: true, scroll: link.closest(".pagination") ? (link.hash || "#explore") : null,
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

// 只预热公开数据，短暂停留或开启省流时不发送请求。
const warmed = new Set();
let warmTimer;
function warmPlaylist(event) {
  if (navigator.connection?.saveData || warmed.size >= 4) return;
  const link = event.target.closest('a[href^="/playlists/"]');
  if (!link || link.origin !== location.origin || !/^\/playlists\/[\w-]+$/.test(link.pathname)) return;
  if (warmed.has(link.pathname) || link.contains(event.relatedTarget)) return;
  clearTimeout(warmTimer);
  warmTimer = setTimeout(async () => {
    if (!link.matches(":hover, :focus") || warmed.has(link.pathname)) return;
    warmed.add(link.pathname);
    try {
      await fetch("/api" + link.pathname, { method: "HEAD", credentials: "omit", priority: "low" });
    } catch { /* 预热失败时保留普通链接导航。 */ }
  }, 180);
}
document.addEventListener("pointerover", warmPlaylist);
document.addEventListener("focusin", warmPlaylist);

const trackList = document.querySelector(".track-list");
if (trackList) {
  const player = document.querySelector("#track-player");
  if (player) {
    const frameSlot = player.querySelector("[data-player-frame]");
    let activeButton;
    const closePlayer = (restoreFocus = false) => {
      frameSlot.replaceChildren();
      player.hidden = true;
      activeButton?.setAttribute("aria-expanded", "false");
      if (restoreFocus) activeButton?.focus();
      activeButton = null;
    };
    player.querySelector("[data-close-player]").addEventListener("click", () => closePlayer(true));
    for (const button of trackList.querySelectorAll("[data-player-source]")) button.hidden = false;
    trackList.addEventListener("click", (event) => {
      const button = event.target.closest("[data-player-source]");
      if (!button) return;
      if (button === activeButton) {
        closePlayer();
        return;
      }
      const { playerSource, playerTitle, playerAlternate } = button.dataset;
      if (!/^\d+$/.test(playerSource)) return;
      closePlayer();
      activeButton = button;
      button.setAttribute("aria-expanded", "true");
      player.querySelector("[data-now-playing]").textContent = playerTitle;
      player.querySelector("[data-player-version]").textContent = playerAlternate === "true" ? " · 网易云同曲其他专辑" : " · 网易云音乐";
      player.querySelector("[data-player-link]").href = `https://music.163.com/song?id=${playerSource}`;
      const frame = document.createElement("iframe");
      frame.title = `${playerTitle} · 网易云音乐播放器`;
      frame.allow = "autoplay";
      frame.referrerPolicy = "no-referrer";
      frame.src = `https://music.163.com/outchain/player?type=2&id=${playerSource}&auto=0&height=66`;
      button.closest("li").append(player);
      frameSlot.replaceChildren(frame);
      player.hidden = false;
      // The mobile floating navigation and account controls must not cover the player.
      player.scrollIntoView({ block: window.innerWidth <= 650 ? "center" : "nearest" });
    });
    // 防止返回页面时继续播放已经离开的曲目。
    window.addEventListener("pagehide", () => closePlayer());
  }
  trackList.addEventListener("toggle", async (event) => {
    const box = event.target;
    if (!box.open || !box.dataset.commentsUrl || box.hasAttribute("aria-busy")) return;
    const fallback = box.querySelector("[data-all-comments]");
    box.setAttribute("aria-busy", "true");
    fallback.textContent = "正在加载其余短评…";
    try {
      const response = await fetch(box.dataset.commentsUrl, { credentials: "omit" });
      if (!response.ok) throw new Error("comments");
      const template = document.createElement("template");
      template.innerHTML = await response.text();
      if (!template.content.querySelector(".song-comment")) throw new Error("comments");
      box.querySelector(".song-comment").replaceWith(template.content);
      fallback.remove();
      delete box.dataset.commentsUrl;
    } catch {
      fallback.textContent = "加载失败，点此查看完整短评";
    } finally {
      box.removeAttribute("aria-busy");
    }
  }, true);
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
  button.classList.add("is-loading");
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
    const card = form.closest(".rating-card");
    if (card) {
      card.classList.replace("rating-" + form.dataset.confirmed, "rating-" + data.stars);
      card.style.setProperty("--rating", String(data.stars));
      const notes = JSON.parse(card.parentElement.dataset.ratingNotes);
      card.querySelector("[data-rating-note]").textContent = `${data.stars} STAR · ${notes[data.stars]}`;
      const date = card.querySelector("[data-rating-date]");
      date.dateTime = data.saved_at.slice(0, 10);
      date.textContent = date.dateTime;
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
    button.classList.remove("is-loading");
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
    refreshButton.classList.add("is-loading");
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
      prepareReveals(result);
      setStatus(status, "推荐已更新，共 " + data.count + " 份歌单。", "success");
    } catch {
      setStatus(status, "暂时无法更新推荐，原列表已保留。请重试。", "error");
    } finally {
      result.removeAttribute("aria-busy");
      refreshButton.disabled = false;
      refreshButton.classList.remove("is-loading");
    }
  });
}

prepareReveals();
animateCounters();
