(() => {
  const key = "consensus-radar_watchlist_v1";
  const legacyKey = "consensus-radar.watchlist.v1";
  const tg = window.Telegram && window.Telegram.WebApp;
  const cloud = tg && tg.CloudStorage;
  let symbols = new Set();
  let ready = false;
  let cloudSynced = false;
  try { if (tg) { tg.ready(); tg.expand(); } } catch (_) {}

  const parse = (value) => {
    try { const data = JSON.parse(value || "[]"); return Array.isArray(data) ? data.filter((item) => typeof item === "string") : []; }
    catch (_) { return []; }
  };
  const readLocal = () => { try { const current = localStorage.getItem(key); return parse(current === null ? localStorage.getItem(legacyKey) : current); } catch (_) { return []; } };
  const writeLocal = () => { try { localStorage.setItem(key, JSON.stringify([...symbols])); } catch (_) {} };
  const updateStatus = () => {
    const node = document.getElementById("network-status");
    if (!node) return;
    node.textContent = !navigator.onLine ? "離線快照" : (tg ? "Telegram Mini App" : "線上瀏覽");
    node.classList.toggle("offline", !navigator.onLine);
  };

  function renderWatchlist() {
    const app = document.getElementById("app");
    if (!app) return;
    let section = document.getElementById("watchlist-section");
    if (!section) {
      section = document.createElement("section");
      section.className = "watch-section";
      section.id = "watchlist-section";
      section.innerHTML = '<h2 id="watchlist">我的自選</h2><p class="small watchlist-status"></p><div class="watchlist-rows"></div>';
      const episodes = document.getElementById("eps");
      if (episodes) episodes.before(section); else app.append(section);
    }
    const status = section.querySelector(".watchlist-status");
    if (status) status.textContent = cloudSynced ? "自選已與 PRStK Lab 的 Telegram 帳號同步" : "自選僅儲存在此裝置";
    const list = section.querySelector(".watchlist-rows");
    if (!list) return;
    list.replaceChildren();
    const cards = typeof DATA !== "undefined" && Array.isArray(DATA.cards) ? DATA.cards : [];
    const saved = cards.filter((card) => symbols.has(card.symbol)).sort((a, b) => (b.score100 ?? 0) - (a.score100 ?? 0));
    if (!saved.length) {
      const empty = document.createElement("p");
      empty.className = "small";
      empty.textContent = "在標的詳情加入追蹤，這裡會顯示你的自選清單。";
      list.append(empty);
      return;
    }
    saved.forEach((card) => {
      const row = document.createElement("button");
      row.type = "button"; row.className = "row";
      row.setAttribute("aria-label", card.symbol + " " + card.name + "，開啟標的資訊");
      const symbol = document.createElement("span"); symbol.className = "sym"; symbol.textContent = "★ " + card.symbol;
      const name = document.createElement("span"); name.className = "nm"; name.textContent = card.name + "・" + (card.sector || "");
      const change = document.createElement("span");
      change.className = Number(card.changePct) > 0 ? "up" : Number(card.changePct) < 0 ? "down" : "flat";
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
      button = document.createElement("button"); button.type = "button"; button.id = "cr-watch-button"; button.className = "watch-button";
      title.insertAdjacentElement("afterend", button);
    }
    button.textContent = symbols.has(card.symbol) ? "★ 已加入自選" : "☆ 加入自選";
    button.setAttribute("aria-pressed", symbols.has(card.symbol) ? "true" : "false");
    button.onclick = () => {
      if (symbols.has(card.symbol)) symbols.delete(card.symbol); else symbols.add(card.symbol);
      writeLocal();
      if (cloud && cloud.setItem) cloud.setItem(key, JSON.stringify([...symbols]), (error) => { cloudSynced = !error; if (error) console.warn("PRStK Lab 自選同步失敗"); renderWatchlist(); });
      renderWatchlist(); syncDrawerButton();
    };
  }

  const app = document.getElementById("app");
  if (app) new MutationObserver(() => { renderWatchlist(); updateStatus(); }).observe(app, { childList: true });
  const drawer = document.getElementById("drawerPanel");
  if (drawer) new MutationObserver(syncDrawerButton).observe(drawer, { childList: true });

  if (cloud && cloud.getItem) {
    cloud.getItem(key, (error, value) => {
      const saved = !error && value ? parse(value) : readLocal();
      symbols = new Set(saved); ready = true; cloudSynced = !error; writeLocal(); renderWatchlist();
      if ((error || !value) && saved.length && cloud.setItem) cloud.setItem(key, JSON.stringify(saved), (writeError) => { cloudSynced = !writeError; renderWatchlist(); });
      updateStatus();
    });
  } else { symbols = new Set(readLocal()); ready = true; renderWatchlist(); updateStatus(); }

  window.addEventListener("online", updateStatus);
  window.addEventListener("offline", updateStatus);
  if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {}));
})();