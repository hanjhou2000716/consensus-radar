from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WIDTHS = (320, 360, 375, 390, 412, 430, 768, 1024, 1440, 1920)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: object) -> None:
        pass


class ConsensusRadarBrowserAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            partial(QuietHandler, directory=str(ROOT)),
        )
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/"
        cls.playwright = sync_playwright().start()
        cls.browser: Browser = cls.playwright.chromium.launch(headless=True)
        cls.artifacts = Path(
            os.environ.get("CR_UI_ARTIFACTS", str(Path(tempfile.gettempdir()) / "cr-ui-artifacts"))
        )
        cls.artifacts.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join(timeout=3)

    def setUp(self) -> None:
        self.page_errors: list[str] = []
        self.context, self.page = self.new_page()
        self.load_app(self.page)

    def tearDown(self) -> None:
        self.context.close()

    def new_page(self, telegram: dict | None = None, *, service_workers: str = "allow") -> tuple[BrowserContext, Page]:
        context = self.browser.new_context(viewport={"width": 1440, "height": 900}, service_workers=service_workers)
        page = context.new_page()
        page.set_default_timeout(10000)
        page.set_default_navigation_timeout(15000)
        original_wait_for_function = page.wait_for_function

        def bounded_wait_for_function(*args, **kwargs):
            kwargs.setdefault("timeout", 10000)
            return original_wait_for_function(*args, **kwargs)

        page.wait_for_function = bounded_wait_for_function
        page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        page.route(
            "https://telegram.org/**",
            lambda route: route.fulfill(status=200, content_type="application/javascript", body=""),
        )
        page.route("https://query1.finance.yahoo.com/**", lambda route: route.abort())
        page.route("https://api.allorigins.win/**", lambda route: route.abort())
        if telegram is not None:
            page.add_init_script(self.telegram_stub(telegram))
        return context, page

    @staticmethod
    def telegram_stub(config: dict) -> str:
        encoded = json.dumps(config, ensure_ascii=False)
        return r"""
(() => {
  const cfg = __CONFIG__;
  if (cfg.legacy) localStorage.setItem("consensus-radar.watchlist.v1", JSON.stringify(cfg.legacy));
  const account = new URLSearchParams(location.search).get("account") || cfg.account || "default";
  const cloudStorageKey = "__cr_mock_cloud_" + account;
  const readCloud = () => {
    try { return JSON.parse(localStorage.getItem(cloudStorageKey) || "{}"); }
    catch (_) { return {}; }
  };
  const writeCloud = (state) => localStorage.setItem(cloudStorageKey, JSON.stringify(state));
  if (cfg.seed) {
    const state = readCloud();
    state["consensus-radar_watchlist_v1"] = JSON.stringify(cfg.seed);
    writeCloud(state);
  }
  window.Telegram = { WebApp: {
    initData: cfg.handshake === false ? "" : "query_id=mocked-init-data",
    version: cfg.version || "6.9",
    isVersionAtLeast: () => cfg.supported !== false,
    ready() {},
    expand() {},
    CloudStorage: {
      getItem(key, callback) {
        if (cfg.mode === "timeout") return;
        setTimeout(() => {
          if (cfg.mode === "read-error") { callback("mock read failure"); return; }
          callback(null, readCloud()[key] ?? null);
        }, 0);
      },
      setItem(key, value, callback) {
        const countKey = "__cr_mock_writes_" + account;
        const count = Number(localStorage.getItem(countKey) || 0) + 1;
        localStorage.setItem(countKey, String(count));
        setTimeout(() => {
          if (cfg.mode === "write-error") { callback("mock write failure"); return; }
          const state = readCloud();
          state[key] = value;
          writeCloud(state);
          callback(null, true);
        }, 0);
      }
    }
  }};
})();
""".replace("__CONFIG__", encoded)

    def load_app(self, page: Page, url: str | None = None) -> None:
        page.goto(url or self.base_url, wait_until="load")
        page.wait_for_selector("#overview", timeout=15000)
        page.wait_for_selector("#highlights", timeout=15000)
        page.locator("[data-tab=watch]").click()
        page.wait_for_selector("#watchlist-section")

    def test_brand_navigation_content_and_responsive_widths(self) -> None:
        page = self.page
        logos = page.locator(".brand-lockup img")
        self.assertEqual(logos.count(), 2)
        self.assertEqual(
            [logos.nth(i).get_attribute("alt") for i in range(2)],
            ["PRStK", "CR"],
        )
        self.assertTrue(all(logos.nth(i).evaluate("(img) => img.complete && img.naturalWidth > 0") for i in range(2)))
        self.assertEqual(page.locator(".detector-return").get_attribute("target"), None)
        self.assertIn("prstklab-stk-detector", page.locator(".detector-return").get_attribute("href") or "")
        self.assertEqual(page.locator(".quick-nav a").count(), 4)
        self.assertEqual([page.locator(".quick-nav a").nth(i).inner_text() for i in range(4)], ["重點", "族群", "標的", "節目"])
        expected = ["#highlights", "#sectors", "#list", "#episodes"]
        self.assertEqual(
            [page.locator(".quick-nav a").nth(i).get_attribute("href") for i in range(4)],
            expected,
        )
        for anchor in expected:
            self.assertTrue(page.locator(anchor).count(), f"missing quick navigation target {anchor}")
        for obsolete in ("Telegram Mini App", "PRStK LAB · D.INV", "市場指數", "追蹤集數", "標的總數", "Telegram 自選已讀取"):
            self.assertNotIn(obsolete, page.locator("body").inner_text())
        self.assertEqual(page.locator(".quote-panel").count(), 0)
        self.assertEqual(page.locator(".stat-card, .stats-grid, #highlights-title").count(), 0)
        self.assertEqual(page.locator(".creator-card").count(), 4)
        self.assertEqual(page.locator("#list #watchlist-section").count(), 1)
        self.assertEqual(page.locator("#network-status").evaluate("(el) => getComputedStyle(el).display"), "none")
        self.assertTrue(all(page.locator(anchor).evaluate("(el) => el.tagName === 'SECTION'") for anchor in ("#sectors", "#list", "#episodes")))
        logo_heights = [logos.nth(i).evaluate("(img) => Math.round(img.getBoundingClientRect().height)") for i in range(2)]
        self.assertLessEqual(max(logo_heights) - min(logo_heights), 3, f"brand logo heights differ: {logo_heights}")
        page.locator("[data-tab=consensus]").click()
        page.screenshot(path=str(self.artifacts / "consensus-radar-desktop-1440.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(self.artifacts / "consensus-radar-mobile-390.png"), full_page=True)

        self.assertEqual(page.locator(".hero-kicker").inner_text(), "Consensus Radar")
        self.assertEqual(page.locator("h1").inner_text(), "共識雷達")
        self.assertEqual(page.locator(".hero-subtitle").inner_text(), "股癌 × 游庭皓 × 財女珍妮 × 老余")
        self.assertEqual(page.locator("#foot").inner_text(), "@2026 PRStK Lab & D.INV | All right reserved.")
        page.locator(".detector-return").focus()
        page.keyboard.press("Tab")
        self.assertTrue(page.locator(".quick-nav a").first.evaluate(
            "e => e.matches(':focus-visible') && getComputedStyle(e).outlineStyle !== 'none'"))
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(40)
            metrics = page.evaluate(
                """() => ({
                  aligned: (() => {
                    const titles = [...document.querySelectorAll('.hero-kicker,h1,.hero-subtitle')];
                    const links = [...document.querySelectorAll('.quick-nav a')];
                    const box = e => e.getBoundingClientRect();
                    return titles.every((e,i) => e.scrollWidth <= e.clientWidth &&
                      (!i || box(e).top >= box(titles[i-1]).bottom)) &&
                      links.every((e,i) => box(e).height >= 44 && box(e).top === box(links[0]).top &&
                        Math.abs(box(e).width-box(links[0]).width)<1 &&
                        (!i || box(e).left >= box(links[i-1]).right)) &&
                      document.querySelector('#foot').scrollWidth <= document.querySelector('#foot').clientWidth;
                  })(),
                  viewport: innerWidth,
                  document: document.documentElement.scrollWidth,
                  body: document.body.scrollWidth,
                  logos: [...document.querySelectorAll(".brand-lockup img")].map((el) => {
                    const r = el.getBoundingClientRect();
                    return {right: r.right, left: r.left, width: r.width};
                  }),
                  nav: [...document.querySelectorAll(".quick-nav a")].map((el) => {
                    const r = el.getBoundingClientRect();
                    return {right: r.right, left: r.left, width: r.width};
                  })
                })"""
            )
            self.assertLessEqual(metrics["document"], width, f"document overflow at {width}px: {metrics}")
            self.assertLessEqual(metrics["body"], width, f"body overflow at {width}px: {metrics}")
            self.assertTrue(metrics["aligned"], f"layout failed at {width}px")
            self.assertEqual(len(metrics["logos"]), 2)
            self.assertEqual(len(metrics["nav"]), 4)
            self.assertTrue(
                all(x["left"] >= 0 and x["right"] <= width + 1 for x in metrics["logos"] + metrics["nav"]),
                f"header or navigation clipped at {width}px: {metrics}",
            )
        page.set_viewport_size({"width": 844, "height": 390})
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 844)
        page.evaluate("document.documentElement.style.fontSize = '125%'")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 844)
        for link, panel in [("族群", "#sectors"), ("標的", "#list"), ("節目", "#episodes")]:
            page.get_by_role("link", name=link).click()
            if panel == "#list":
                self.assertTrue(page.locator("#targetTabs [aria-selected=true]").is_visible())
            else:
                self.assertTrue(page.locator(panel + " details.disclosure").first.get_attribute("open") is not None, f"{link} navigation did not expand its first card")
        self.assertEqual(self.page_errors, [])

    def test_highlight_navigation_and_independent_disclosures(self):
        page = self.page
        targets = page.locator("#highlight-targets")
        creators = page.locator("#creators")
        self.assertEqual(targets.locator("summary .card-title").inner_text(), "重點標的")
        self.assertEqual(creators.locator("> summary .card-title").inner_text(), "創作者洞見")
        self.assertTrue(targets.evaluate("e => e.open"))
        self.assertTrue(creators.evaluate("e => e.open"))
        page.locator('.quick-nav a[href="#highlights"]').click()
        page.wait_for_selector("#highlights .focus-target")
        targets.locator("summary").click()
        self.assertFalse(targets.evaluate("e => e.open"))
        self.assertTrue(creators.evaluate("e => e.open"))
        creators.locator("> summary").click()
        self.assertFalse(creators.evaluate("e => e.open"))
        creators.locator("> summary").press("Enter")
        self.assertTrue(creators.evaluate("e => e.open"))
        self.assertGreater(page.locator("details.disclosure > summary").count(), 8)
        self.assertTrue(page.locator("#creators > summary").evaluate(
            "e => getComputedStyle(e, '::after').content !== 'none'"))

    def test_search_filter_sort_drawer_watchlist_and_episode_details(self) -> None:
        page = self.page
        first_symbol = self.data["cards"][0]["symbol"]
        search = page.get_by_role("searchbox", name="搜尋代號或名稱")
        search.fill(first_symbol)
        visible = page.locator("#rows .trow")
        self.assertGreater(visible.count(), 0)
        self.assertTrue(any(first_symbol in visible.nth(i).inner_text() for i in range(visible.count())))
        search.fill("no-such-stock")
        self.assertIn("沒有符合的標的", page.locator("#rows").inner_text())
        search.fill("")
        page.locator("[data-tab='creator:yutinghao']").click()
        page.locator("#filterToggle").click()
        candidates = [c for c in self.data["cards"] if any(v["creator"] == "yutinghao" for v in c["creatorViews"])]

        directions = {}
        for card in candidates:
            directions[card["direction"]] = directions.get(card["direction"], 0) + 1
        common_direction = max(directions, key=directions.get)
        page.locator("#f").select_option(common_direction)
        rows = page.locator("#rows .trow")
        self.assertEqual(rows.count(), directions[common_direction])
        self.assertCountEqual(rows.evaluate_all("rows => rows.map(r => r.dataset.sym)"),
                              [c["symbol"] for c in candidates if c["direction"] == common_direction])
        page.locator("#f").select_option("")

        page.locator("#sort").select_option("recent")
        recent = sorted(candidates, key=lambda card: str(card.get("latestDate") or ""), reverse=True)
        self.assertEqual(page.locator("#rows .trow").first.get_attribute("data-sym"), recent[0]["symbol"])
        page.locator("#sort").select_option("change")
        changed = sorted(
            candidates,
            key=lambda card: card.get("changePct") if card.get("changePct") is not None else -999,
            reverse=True,
        )
        self.assertEqual(page.locator("#rows .trow").first.get_attribute("data-sym"), changed[0]["symbol"])

        search.fill(first_symbol)
        target = page.locator(f'#rows [data-sym="{first_symbol}"]')
        target.click()
        page.wait_for_selector("#drawer.open")
        page.get_by_role("button", name="☆ 加入自選").click()
        page.wait_for_function(
            "() => document.querySelector('#cr-watch-button')?.getAttribute('aria-pressed') === 'true'"
        )
        page.get_by_role("button", name="關閉標的詳細資料").click()
        self.assertEqual(page.locator("#drawer").get_attribute("aria-hidden"), "true")
        search.fill("")
        page.locator("[data-tab=watch]").click()
        page.wait_for_selector(f'#watchRows [aria-label^="{first_symbol}"]')
        search.fill(first_symbol)

        page.locator(f'#rows [data-sym="{first_symbol}"]').click()
        page.wait_for_selector("#drawer.open")
        page.keyboard.press("Escape")
        self.assertEqual(page.locator("#drawer").get_attribute("aria-hidden"), "true")
        page.reload(wait_until="load")
        page.wait_for_selector("#overview")
        page.locator("[data-tab=watch]").click()
        page.wait_for_selector("#watchlist-section")
        page.wait_for_selector(f'#watchRows [aria-label^="{first_symbol}"]')
        page.locator(f'#watchRows [aria-label^="{first_symbol}"]').click()
        page.wait_for_selector("#drawer.open")
        page.get_by_role("button", name="★ 已加入自選").click()
        page.wait_for_function(
            "() => document.querySelector('#cr-watch-button')?.getAttribute('aria-pressed') === 'false'"
        )
        self.assertEqual(page.locator("#watchRows .row").count(), 0)
        page.get_by_role("button", name="關閉標的詳細資料").click()

        page.locator("#creator-yutinghao > summary").click()
        summary = page.locator("#creator-yutinghao .episode-item summary").first
        details = page.locator("#creator-yutinghao .episode-item").first
        summary.click()
        self.assertTrue(details.get_attribute("open") is not None)
        summary.click()
        self.assertIsNone(details.get_attribute("open"))
        self.assertEqual(self.page_errors, [])

    def test_browser_legacy_watchlist_migrates_without_losing_saved_symbols(self) -> None:
        page = self.page
        symbol = self.data["cards"][0]["symbol"]
        page.evaluate(
            """(symbol) => localStorage.setItem(
              "consensus-radar.watchlist.v1",
              JSON.stringify([symbol])
            )""",
            symbol,
        )
        page.reload(wait_until="load")
        page.wait_for_selector("#overview")
        page.locator("[data-tab=watch]").click()
        page.wait_for_selector("#watchlist-section")
        page.wait_for_selector(f'#watchRows [aria-label^="{symbol}"]')
        stored = page.evaluate("localStorage.getItem('consensus-radar_watchlist_v1')")
        self.assertEqual(json.loads(stored or "[]"), [symbol])
        self.assertEqual(self.page_errors, [])

    def test_telegram_cloud_success_failure_timeout_and_account_isolation(self) -> None:
        symbol = self.data["cards"][0]["symbol"]
        success_context, success_page = self.new_page({"mode": "success", "account": "account-a"}, service_workers="block")
        try:
            self.load_app(success_page, self.base_url + "?account=account-a")
            success_page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent === '' && document.querySelector('#watchRows .empty-state')?.textContent.includes('在標的詳情加入追蹤')"
            )
            success_page.locator("#q").fill(symbol)
            success_page.locator(f'#rows [data-sym="{symbol}"]').click()
            success_page.wait_for_selector("#drawer.open")
            success_page.get_by_role("button", name="☆ 加入自選").click()
            success_page.keyboard.press("Escape")
            success_page.locator("#q").fill("")
            success_page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent === '' && document.querySelector('#watchRows .row')"
            )
            self.assertIsNone(
                success_page.evaluate("localStorage.getItem('consensus-radar_watchlist_v1')")
            )
            # The row renders optimistically before CloudStorage.setItem's callback.
            # Wait for the mock's durable value before testing reload restoration.
            success_page.wait_for_function(
                """symbol => {
                  const raw = localStorage.getItem("__cr_mock_cloud_account-a");
                  if (!raw) return false;
                  try {
                    const state = JSON.parse(raw);
                    return JSON.parse(state["consensus-radar_watchlist_v1"] || "[]").includes(symbol);
                  } catch (_) { return false; }
                }""",
                arg=symbol,
            )
            success_page.reload(wait_until="load")
            success_page.locator("[data-tab=watch]").click()
            try:
                success_page.wait_for_selector(f'#watchRows [aria-label^="{symbol}"]')
            except Exception as error:
                diagnostic = success_page.evaluate("""() => ({
                  url: location.href,
                  cloud: localStorage.getItem("__cr_mock_cloud_account-a"),
                  rows: document.querySelector("#watchRows")?.innerHTML,
                  status: document.querySelector(".watchlist-status")?.textContent,
                  pageErrors: window.__crTestErrors || []
                })""")
                self.fail(f"CloudStorage reload did not restore saved symbol: {diagnostic}; {type(error).__name__}")

            isolated_context, isolated_page = self.new_page({"mode": "success", "account": "account-b"}, service_workers="block")
            try:
                self.load_app(isolated_page, self.base_url + "?account=account-b")
                isolated_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent === '' && document.querySelector('#watchRows .empty-state')?.textContent.includes('在標的詳情加入追蹤')"
                )
                self.assertEqual(isolated_page.locator("#watchRows .row").count(), 0)
            finally:
                isolated_context.close()

            failed_context, failed_page = self.new_page(
                {"mode": "read-error", "account": "account-read-error", "legacy": [symbol]}, service_workers="block"
            )
            try:
                self.load_app(failed_page, self.base_url + "?account=account-read-error")
                failed_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent.includes('雲端讀取失敗或逾時')"
                )
                self.assertEqual(failed_page.locator("#watchRows .row").count(), 0)
                self.assertEqual(
                    failed_page.evaluate("Number(localStorage.getItem('__cr_mock_writes_account-read-error') || 0)"),
                    0,
                )
            finally:
                failed_context.close()

            timeout_context, timeout_page = self.new_page(
                {"mode": "timeout", "account": "account-timeout"}
            )
            try:
                self.load_app(timeout_page, self.base_url + "?account=account-timeout")
                timeout_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent.includes('雲端讀取失敗或逾時')",
                    timeout=10000,
                )
            finally:
                timeout_context.close()

            write_context, write_page = self.new_page(
                {"mode": "write-error", "account": "account-write-error"}
            )
            try:
                self.load_app(write_page, self.base_url + "?account=account-write-error")
                write_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent === '' && document.querySelector('#watchRows .empty-state')?.textContent.includes('在標的詳情加入追蹤')"
                )
                write_page.locator("#q").fill(symbol)
                write_page.locator(f'#rows [data-sym="{symbol}"]').click()
                write_page.wait_for_selector("#drawer.open")
                write_page.get_by_role("button", name="☆ 加入自選").click()
                write_page.keyboard.press("Escape")
                write_page.locator("#q").fill("")
                write_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent.includes('上次自選同步失敗')"
                )
                self.assertNotIn("自選已同步至", write_page.locator(".watchlist-status").inner_text())
            finally:
                write_context.close()
        finally:
            success_context.close()

    def test_telegram_legacy_import_requires_explicit_action_and_no_handshake_uses_browser_storage(self) -> None:
        symbol = self.data["cards"][0]["symbol"]
        context, page = self.new_page(
            {"mode": "success", "account": "legacy-import", "legacy": [symbol]}
        )
        try:
            self.load_app(page, self.base_url + "?account=legacy-import")
            page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent.includes('只有按下匯入')"
            )
            self.assertEqual(
                page.evaluate("Number(localStorage.getItem('__cr_mock_writes_legacy-import') || 0)"),
                0,
            )
            page.get_by_role("button", name="匯入舊版自選至此帳號").click()
            page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent === '' && document.querySelector('#watchRows .row')"
            )
            self.assertEqual(page.locator(f'#watchRows [aria-label^="{symbol}"]').count(), 1)
        finally:
            context.close()

        browser_context, browser_page = self.new_page(
            {"mode": "success", "handshake": False, "account": "no-handshake", "legacy": [symbol]}
        )
        try:
            self.load_app(browser_page, self.base_url + "?account=no-handshake")
            self.assertEqual(browser_page.locator(".watchlist-status").inner_text(), "")
            self.assertEqual(browser_page.locator(f'#watchRows [aria-label^="{symbol}"]').count(), 1)
            self.assertIsNone(
                browser_page.evaluate("localStorage.getItem('__cr_mock_cloud_no-handshake')")
            )
        finally:
            browser_context.close()
        self.assertEqual(self.page_errors, [])

    def test_pwa_service_worker_caches_watchlist_and_offline_snapshot(self) -> None:
        page = self.page
        worker_ready = page.evaluate(
            """async () => {
              await caches.open("prstklab-detector-preserve-test");
              return Promise.race([
                navigator.serviceWorker.ready.then(() => true),
                new Promise((resolve) => setTimeout(() => resolve(false), 10000))
              ]);
            }"""
        )
        self.assertTrue(worker_ready, "service worker registration did not become ready within 10 seconds")
        page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=10000)
        cache_state = page.evaluate(
            """async () => {
              const names = await caches.keys();
              const shell = await caches.open("consensus-radar-shell-v6");
              const watchlist = await shell.match(new URL("watchlist.js", location.href).href);
              return {names, hasWatchlist: Boolean(watchlist)};
            }"""
        )
        self.assertIn("prstklab-detector-preserve-test", cache_state["names"])
        self.assertIn("consensus-radar-shell-v6", cache_state["names"])
        self.assertNotIn("consensus-radar-shell-v2", cache_state["names"])
        self.assertIn("consensus-radar-data-v2", cache_state["names"])
        self.assertTrue(cache_state["hasWatchlist"])
        page.evaluate(
            "(symbol) => localStorage.setItem('consensus-radar_watchlist_v1', JSON.stringify([symbol]))",
            self.data["cards"][0]["symbol"],
        )
        self.context.set_offline(True)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#overview", timeout=15000)
        page.wait_for_selector("#highlights", timeout=15000)
        page.locator("[data-tab=watch]").click()
        page.wait_for_selector("#watchlist-section")
        self.assertEqual(page.locator(".quote-panel").count(), 0)
        self.assertIn("離線", page.locator("#network-status").inner_text())
        self.assertEqual(page.locator("#watchRows .row").count(), 1)
        self.assertIn(
            "prstklab-detector-preserve-test",
            page.evaluate("caches.keys()"),
        )
        self.context.set_offline(False)
        self.assertEqual(self.page_errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
