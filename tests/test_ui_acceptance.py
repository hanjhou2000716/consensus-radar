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

    def new_page(self, telegram: dict | None = None) -> tuple[BrowserContext, Page]:
        context = self.browser.new_context(viewport={"width": 1440, "height": 900})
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
        page.wait_for_function("document.querySelectorAll('#quotes .q').length === 5", timeout=15000)
        page.wait_for_selector("#rows .row", timeout=15000)
        page.wait_for_selector("#watchlist-section")

    def test_brand_navigation_market_and_responsive_widths(self) -> None:
        page = self.page
        logos = page.locator(".brand-lockup img")
        self.assertEqual(logos.count(), 3)
        self.assertEqual(
            [logos.nth(i).get_attribute("alt") for i in range(3)],
            ["PRStK", "D.inv", "CR"],
        )
        self.assertTrue(all(logos.nth(i).evaluate("(img) => img.complete && img.naturalWidth > 0") for i in range(3)))
        self.assertEqual(page.locator(".detector-return").get_attribute("target"), None)
        self.assertIn("prstklab-stk-detector", page.locator(".detector-return").get_attribute("href") or "")
        self.assertEqual(page.locator(".quick-nav a").count(), 4)
        expected = ["#overview", "#list", "#watchlist", "#eps"]
        self.assertEqual(
            [page.locator(".quick-nav a").nth(i).get_attribute("href") for i in range(4)],
            expected,
        )
        for anchor in expected:
            self.assertTrue(page.locator(anchor).count(), f"missing quick navigation target {anchor}")
        for obsolete in ("Telegram Mini App", "PRStK LAB · D.INV"):
            self.assertNotIn(obsolete, page.locator("body").inner_text())
        self.assertEqual(page.locator("#quotes .q").count(), 5)
        self.assertEqual(
            [page.locator("#quotes .q").nth(i).locator(".n").inner_text() for i in range(5)],
            [quote["name"] for quote in self.data["quotes"]],
        )
        up_color = page.locator("#quotes .q .c.up").first.evaluate("(el) => getComputedStyle(el).color")
        down_color = page.locator("#quotes .q .c.down").first.evaluate("(el) => getComputedStyle(el).color")
        self.assertNotEqual(up_color, down_color)
        page.screenshot(path=str(self.artifacts / "consensus-radar-desktop-1440.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(self.artifacts / "consensus-radar-mobile-390.png"), full_page=True)

        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(40)
            metrics = page.evaluate(
                """() => ({
                  viewport: innerWidth,
                  document: document.documentElement.scrollWidth,
                  body: document.body.scrollWidth,
                  quotes: [...document.querySelectorAll("#quotes .q")].map((el) => {
                    const r = el.getBoundingClientRect();
                    return {right: r.right, left: r.left, width: r.width};
                  })
                })"""
            )
            self.assertLessEqual(metrics["document"], width, f"document overflow at {width}px: {metrics}")
            self.assertLessEqual(metrics["body"], width, f"body overflow at {width}px: {metrics}")
            self.assertEqual(len(metrics["quotes"]), 5)
            self.assertTrue(
                all(q["left"] >= 0 and q["right"] <= width + 1 for q in metrics["quotes"]),
                f"market quote clipped at {width}px: {metrics}",
            )
        page.set_viewport_size({"width": 844, "height": 390})
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 844)
        page.evaluate("document.documentElement.style.fontSize = '125%'")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 844)
        self.assertEqual(self.page_errors, [])

    def test_search_filter_sort_drawer_watchlist_and_episode_details(self) -> None:
        page = self.page
        first_symbol = self.data["cards"][0]["symbol"]
        search = page.get_by_role("searchbox", name="搜尋股票代號或名稱")
        search.fill(first_symbol)
        visible = page.locator("#rows .row")
        self.assertGreater(visible.count(), 0)
        self.assertTrue(any(first_symbol in visible.nth(i).inner_text() for i in range(visible.count())))
        search.fill("no-such-stock")
        self.assertIn("沒有符合的標的", page.locator("#rows").inner_text())
        search.fill("")

        directions = {}
        for card in self.data["cards"]:
            directions[card["direction"]] = directions.get(card["direction"], 0) + 1
        common_direction = max(directions, key=directions.get)
        page.locator("#f").select_option(common_direction)
        rows = page.locator("#rows .row")
        self.assertEqual(rows.count(), directions[common_direction])
        self.assertTrue(all(rows.nth(i).locator(".badge").get_attribute("class").endswith(common_direction) for i in range(rows.count())))
        page.locator("#f").select_option("")

        page.locator("#sort").select_option("recent")
        recent = sorted(self.data["cards"], key=lambda card: str(card.get("latestDate") or ""), reverse=True)
        self.assertEqual(page.locator("#rows .row").first.get_attribute("data-sym"), recent[0]["symbol"])
        page.locator("#sort").select_option("change")
        changed = sorted(
            self.data["cards"],
            key=lambda card: card.get("changePct") if card.get("changePct") is not None else -999,
            reverse=True,
        )
        self.assertEqual(page.locator("#rows .row").first.get_attribute("data-sym"), changed[0]["symbol"])

        target = page.locator(f'#rows [data-sym="{first_symbol}"]')
        target.click()
        page.wait_for_selector("#drawer.open")
        page.get_by_role("button", name="☆ 加入自選").click()
        page.wait_for_function(
            "() => document.querySelector('#cr-watch-button')?.getAttribute('aria-pressed') === 'true'"
        )
        page.wait_for_selector(f'#watchRows [aria-label^="{first_symbol}"]')
        page.get_by_role("button", name="關閉標的詳細資料").click()
        self.assertEqual(page.locator("#drawer").get_attribute("aria-hidden"), "true")

        page.locator(f'#rows [data-sym="{first_symbol}"]').click()
        page.wait_for_selector("#drawer.open")
        page.keyboard.press("Escape")
        self.assertEqual(page.locator("#drawer").get_attribute("aria-hidden"), "true")
        page.reload(wait_until="load")
        page.wait_for_selector("#overview")
        page.wait_for_selector(f'#watchRows [aria-label^="{first_symbol}"]')
        page.locator(f'#rows [data-sym="{first_symbol}"]').click()
        page.wait_for_selector("#drawer.open")
        page.get_by_role("button", name="★ 已加入自選").click()
        page.wait_for_function(
            "() => document.querySelector('#cr-watch-button')?.getAttribute('aria-pressed') === 'false'"
        )
        self.assertEqual(page.locator("#watchRows .row").count(), 0)
        page.get_by_role("button", name="關閉標的詳細資料").click()

        summary = page.locator("#episodes details summary").first
        details = page.locator("#episodes details").first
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
        page.wait_for_selector(f'#watchRows [aria-label^="{symbol}"]')
        stored = page.evaluate("localStorage.getItem('consensus-radar_watchlist_v1')")
        self.assertEqual(json.loads(stored or "[]"), [symbol])
        self.assertEqual(self.page_errors, [])

    def test_telegram_cloud_success_failure_timeout_and_account_isolation(self) -> None:
        symbol = self.data["cards"][0]["symbol"]
        success_context, success_page = self.new_page({"mode": "success", "account": "account-a"})
        try:
            self.load_app(success_page, self.base_url + "?account=account-a")
            success_page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent.includes('已讀取此 Telegram 帳號的雲端自選')"
            )
            success_page.locator(f'#rows [data-sym="{symbol}"]').click()
            success_page.wait_for_selector("#drawer.open")
            success_page.get_by_role("button", name="☆ 加入自選").click()
            success_page.wait_for_function(
                "() => document.querySelector('.watchlist-status')?.textContent.includes('已同步至目前 Telegram 帳號')"
            )
            self.assertIsNone(
                success_page.evaluate("localStorage.getItem('consensus-radar_watchlist_v1')")
            )
            success_page.reload(wait_until="load")
            success_page.wait_for_selector(f'#watchRows [aria-label^="{symbol}"]')

            isolated_context, isolated_page = self.new_page({"mode": "success", "account": "account-b"})
            try:
                self.load_app(isolated_page, self.base_url + "?account=account-b")
                isolated_page.wait_for_function(
                    "() => document.querySelector('.watchlist-status')?.textContent.includes('已讀取此 Telegram 帳號的雲端自選')"
                )
                self.assertEqual(isolated_page.locator("#watchRows .row").count(), 0)
            finally:
                isolated_context.close()

            failed_context, failed_page = self.new_page(
                {"mode": "read-error", "account": "account-read-error", "legacy": [symbol]}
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
                    "() => document.querySelector('.watchlist-status')?.textContent.includes('已讀取此 Telegram 帳號的雲端自選')"
                )
                write_page.locator(f'#rows [data-sym="{symbol}"]').click()
                write_page.wait_for_selector("#drawer.open")
                write_page.get_by_role("button", name="☆ 加入自選").click()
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
                "() => document.querySelector('.watchlist-status')?.textContent.includes('已同步至目前 Telegram 帳號')"
            )
            self.assertEqual(page.locator(f'#watchRows [aria-label^="{symbol}"]').count(), 1)
        finally:
            context.close()

        browser_context, browser_page = self.new_page(
            {"mode": "success", "handshake": False, "account": "no-handshake", "legacy": [symbol]}
        )
        try:
            self.load_app(browser_page, self.base_url + "?account=no-handshake")
            self.assertIn("舊版清單已自動遷移", browser_page.locator(".watchlist-status").inner_text())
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
              const shell = await caches.open("consensus-radar-shell-v2");
              const watchlist = await shell.match(new URL("watchlist.js", location.href).href);
              return {names, hasWatchlist: Boolean(watchlist)};
            }"""
        )
        self.assertIn("prstklab-detector-preserve-test", cache_state["names"])
        self.assertIn("consensus-radar-data-v2", cache_state["names"])
        self.assertTrue(cache_state["hasWatchlist"])
        page.evaluate(
            "(symbol) => localStorage.setItem('consensus-radar_watchlist_v1', JSON.stringify([symbol]))",
            self.data["cards"][0]["symbol"],
        )
        self.context.set_offline(True)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#overview", timeout=15000)
        page.wait_for_selector("#quotes .q", timeout=15000)
        self.assertEqual(page.locator("#quotes .q").count(), 5)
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
