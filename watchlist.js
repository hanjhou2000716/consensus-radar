(() => {
  const key = "consensus-radar_watchlist_v1";
  const legacyKey = "consensus-radar.watchlist.v1";
  const tg = window.Telegram && window.Telegram.WebApp;
  const hasTelegramHandshake = Boolean(tg && typeof tg.initData === "string" && tg.initData.trim());
  let cloud = null;
  try {
    if (hasTelegramHandshake && tg.CloudStorage && typeof tg.CloudStorage.getItem === "function" &&
        typeof tg.CloudStorage.setItem === "function" && typeof tg.isVersionAtLeast === "function" &&
        tg.isVersionAtLeast("6.9")) cloud = tg.CloudStorage;
  } catch (_) {}
  const isTelegram = hasTelegramHandshake;
  const cloudTimeoutMs = 6000;
  let symbols = new Set();
  let ready = false;
  let cloudReadable = false;
  let cloudState = isTelegram ? "loading" : "local";
  let cloudSynced = false;
  let migrationCandidates = [];
  let migrationAvailable = false;
  let writeRevision = 0;
  let writeQueue = Promise.resolve();

  if (isTelegram) {
    try { tg.ready(); tg.expand(); } catch (_) {}
  }

  const parse = (value) => {
    try {
      const data = JSON.parse(value || "[]");
      return Array.isArray(data) ? data.filter((item) => typeof item === "string") : [];
    } catch (_) { return []; }
  };
  const readLegacyForChoice = () => {
    try {
      const current = localStorage.getItem(key);
      const old = localStorage.getItem(legacyKey);
      return parse(current === null ? old : current);
    } catch (_) { return []; }
  };
  const readBrowser = () => {
    try {
      const current = localStorage.getItem(key);
      if (current !== null) return parse(current);
      const legacy = localStorage.getItem(legacyKey);
      const saved = parse(legacy);
      if (legacy !== null) localStorage.setItem(key, JSON.stringify(saved));
      return saved;
    } catch (_) { return []; }
  };
  const writeBrowser = () => {
    try { localStorage.setItem(key, JSON.stringify([...symbols])); } catch (_) {}
  };
  const callCloud = (method, ...args) => new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (error) reject(new Error(String(error)));
      else resolve(value);
    };
    const timer = setTimeout(() => finish(new Error("timeout")), cloudTimeoutMs);
    try {
      method(...args, (error, value) => finish(error, value));
    } catch (error) { finish(error); }
  });
  const updateStatus = () => {
    const node = document.getElementById("network-status");
    if (!node) return;
    let text = "線上瀏覽", kind = "";
    if (!navigator.onLine) { text = "離線"; kind = "offline"; }
    else if (isTelegram && !cloud) { text = "Telegram 雲端自選不可用"; kind = "error"; }
    else if (isTelegram && cloudState === "loading") { text = "正在同步自選"; }
    else if (isTelegram && cloudState === "error") { text = "Telegram 自選讀取失敗"; kind = "error"; }
    else if (isTelegram && cloudState === "write-error") { text = "Telegram 自選尚未確認保存"; kind = "error"; }
    else if (isTelegram && cloudState === "pending") { text = "正在同步自選"; }
    else if (isTelegram && cloudState === "loaded") { text = "Telegram 自選已讀取"; kind = "synced"; }
    else if (isTelegram && cloudState === "synced" && cloudSynced) { text = "Telegram 自選已同步"; kind = "synced"; }
    node.textContent = text;
    node.classList.toggle("offline", kind === "offline");
    node.classList.toggle("error", kind === "error");
    node.classList.toggle("synced", kind === "synced");
  };
  window.refreshNetworkStatus = updateStatus;

  function renderWatchlist() {
    const app = document.getElementById("app");
    if (!app) return;
    let section = document.getElementById("watchlist-section");
    if (!section) {
      section = document.createElement("section");
      section.className = "watch-section";
      section.id = "watchlist-section";
      section.setAttribute("aria-labelledby", "watchlist");
      section.innerHTML = '<div class="section-heading"><div><p class="eyebrow">SAVED ASSETS</p><h2 id="watchlist">我的自選</h2></div></div><p class="watchlist-status" aria-live="polite"></p><div class="watchlist-actions"></div><div id="watchRows" class="watchlist-rows"></div>';
      const episodes = document.getElementById("episodes");
      if (episodes) app.insertBefore(section, episodes); else app.append(section);
    }
    const status = section.querySelector(".watchlist-status");
    const actions = section.querySelector(".watchlist-actions");
    const list = section.querySelector(".watchlist-rows");
    if (!status || !actions || !list) return;
    actions.replaceChildren();
    status.classList.toggle("error", cloudState === "error" || cloudState === "write-error" || (isTelegram && !cloud));
    if (isTelegram && !cloud) {
      status.textContent = "此 Telegram 環境未提供支援版本的 CloudStorage；為避免帳號間共用資料，自選不會讀寫瀏覽器本機儲存。";
      const retry = document.createElement("button");
      retry.type = "button"; retry.className = "watchlist-action"; retry.textContent = "重新檢查同步";
      retry.onclick = () => location.reload();
      actions.append(retry);
    } else if (isTelegram && cloudState === "loading") {
      status.textContent = "正在讀取目前 Telegram 帳號的雲端自選…";
    } else if (isTelegram && cloudState === "error") {
      status.textContent = "雲端讀取失敗或逾時；為避免覆蓋舊資料，暫不載入或寫入自選。";
      const retry = document.createElement("button");
      retry.type = "button"; retry.className = "watchlist-action"; retry.textContent = "重新讀取 Telegram 自選";
      retry.onclick = loadCloud;
      actions.append(retry);
    } else if (isTelegram && cloudState === "write-error") {
      status.textContent = "上次自選同步失敗，變更尚未確認保存。重新讀取後可確認雲端狀態。";
      const retry = document.createElement("button");
      retry.type = "button"; retry.className = "watchlist-action"; retry.textContent = "重新讀取 Telegram 自選";
      retry.onclick = loadCloud;
      actions.append(retry);
    } else if (isTelegram && cloudState === "pending") {
      status.textContent = "自選變更同步中；成功後才會顯示同步完成。";
    } else if (isTelegram && migrationAvailable) {
      status.textContent = "找到此裝置的舊版自選資料。只有按下匯入，才會寫入目前 Telegram 帳號。";
      const importButton = document.createElement("button");
      importButton.type = "button"; importButton.className = "watchlist-action"; importButton.textContent = "匯入舊版自選至此帳號";
      importButton.onclick = importLegacy;
      actions.append(importButton);
    } else if (isTelegram && cloudSynced) {
      status.textContent = "自選已同步至目前 Telegram 帳號。";
    } else if (isTelegram && cloudState === "loaded") {
      status.textContent = "已讀取此 Telegram 帳號的雲端自選。";
    } else if (isTelegram) {
      status.textContent = "此 Telegram 帳號目前沒有已保存的自選。";
    } else {
      status.textContent = "自選儲存在此瀏覽器；舊版清單已自動遷移。";
    }
    list.replaceChildren();
    if (isTelegram && (!cloud || !cloudReadable)) {
      const message = document.createElement("p");
      message.className = "empty-state";
      message.textContent = cloudState === "error" ? "無法確認雲端資料，請稍後重新讀取。" : "雲端自選載入後會顯示於此。";
      list.append(message);
      return;
    }
    const cards = typeof DATA !== "undefined" && DATA && Array.isArray(DATA.cards) ? DATA.cards : [];
    const saved = cards.filter((card) => symbols.has(card.symbol)).sort((a, b) => (b.score100 ?? 0) - (a.score100 ?? 0));
    if (!saved.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = migrationAvailable ? "目前 Telegram 雲端仍為空；確認後可匯入此裝置的舊版清單。" : "在標的詳情加入追蹤，這裡會顯示你的自選清單。";
      list.append(empty);
      return;
    }
    saved.forEach((card) => {
      const row = document.createElement("button");
      row.type = "button"; row.className = "row";
      row.setAttribute("aria-label", card.symbol + " " + card.name + "，開啟標的資訊");
      const symbol = document.createElement("span"); symbol.className = "sym"; symbol.textContent = "★ " + card.symbol;
      const name = document.createElement("span"); name.className = "nm"; name.textContent = card.name + "・" + (card.sector || "");
      const change = document.createElement("span"); change.className = "watch-change " + (Number(card.changePct) > 0 ? "up" : Number(card.changePct) < 0 ? "down" : "flat");
      change.textContent = card.changePct == null ? "—" : (card.changePct > 0 ? "+" : "") + Number(card.changePct).toFixed(2) + "%";
      const score = document.createElement("span"); score.className = "badge " + (card.direction || "");
      score.textContent = (card.score100 > 0 ? "+" : "") + (card.score100 ?? "—");
      row.append(symbol, name, change, score);
      row.addEventListener("click", () => { if (typeof openCard === "function") openCard(card); });
      list.append(row);
    });
  }

  function syncDrawerButton() {
    const panel = document.getElementById("drawerPanel");
    const title = panel && panel.querySelector("h2");
    if (!title || typeof DATA === "undefined" || !Array.isArray(DATA.cards)) return;
    const card = DATA.cards.find((item) => title.textContent.startsWith(item.symbol + " "));
    if (!card) return;
    let button = panel.querySelector("#cr-watch-button");
    if (!button) {
      button = document.createElement("button");
      button.type = "button"; button.id = "cr-watch-button"; button.className = "watch-button";
      title.insertAdjacentElement("afterend", button);
    }
    const canEdit = ready && (!isTelegram || Boolean(cloud && cloudReadable));
    button.textContent = symbols.has(card.symbol) ? "★ 已加入自選" : "☆ 加入自選";
    button.setAttribute("aria-pressed", symbols.has(card.symbol) ? "true" : "false");
    button.disabled = !canEdit;
    button.onclick = () => {
      if (!canEdit || button.disabled) return;
      if (symbols.has(card.symbol)) symbols.delete(card.symbol); else symbols.add(card.symbol);
      if (isTelegram) queueCloudWrite();
      else { writeBrowser(); renderWatchlist(); syncDrawerButton(); }
    };
  }

  function queueCloudWrite() {
    if (!cloud || !cloudReadable) return;
    const revision = ++writeRevision;
    cloudState = "pending"; cloudSynced = false;
    renderWatchlist(); syncDrawerButton(); updateStatus();
    writeQueue = writeQueue.catch(() => {}).then(async () => {
      if (revision !== writeRevision) return;
      const snapshot = JSON.stringify([...symbols]);
      await callCloud(cloud.setItem.bind(cloud), key, snapshot);
      if (revision === writeRevision) {
        cloudState = "synced"; cloudSynced = true; migrationAvailable = false;
        renderWatchlist(); syncDrawerButton(); updateStatus();
      }
    }).catch(() => {
      if (revision === writeRevision) {
        cloudState = "write-error"; cloudSynced = false;
        renderWatchlist(); syncDrawerButton(); updateStatus();
      }
    });
  }

  async function importLegacy() {
    if (!cloud || !cloudReadable || cloudState === "pending" || !migrationCandidates.length) return;
    symbols = new Set(migrationCandidates);
    queueCloudWrite();
  }

  async function loadCloud() {
    if (!isTelegram || !cloud) { ready = true; cloudReadable = false; cloudState = "error"; renderWatchlist(); syncDrawerButton(); updateStatus(); return; }
    ready = false; cloudReadable = false; cloudSynced = false; cloudState = "loading";
    renderWatchlist(); syncDrawerButton(); updateStatus();
    try {
      const value = await callCloud(cloud.getItem.bind(cloud), key);
      symbols = new Set(parse(value));
      cloudReadable = true; ready = true; cloudSynced = false; cloudState = "loaded";
      migrationCandidates = readLegacyForChoice();
      migrationAvailable = symbols.size === 0 && migrationCandidates.length > 0;
    } catch (_) {
      symbols = new Set(); ready = true; cloudReadable = false; cloudSynced = false; cloudState = "error";
      migrationAvailable = false;
    }
    renderWatchlist(); syncDrawerButton(); updateStatus();
  }

  const app = document.getElementById("app");
  if (app) new MutationObserver(() => { renderWatchlist(); updateStatus(); }).observe(app, { childList: true });
  const drawer = document.getElementById("drawerPanel");
  if (drawer) new MutationObserver(syncDrawerButton).observe(drawer, { childList: true });

  if (isTelegram && cloud) loadCloud();
  else if (isTelegram) { ready = true; cloudState = "error"; renderWatchlist(); updateStatus(); }
  else { symbols = new Set(readBrowser()); ready = true; renderWatchlist(); updateStatus(); }

  window.addEventListener("online", updateStatus);
  window.addEventListener("offline", updateStatus);
  if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {}));
})();