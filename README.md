# Consensus Radar

PRStK ｜ D.inv ｜ CR。Consensus Radar 是 GitHub Pages 上的創作者觀點追蹤 App，支援手機、桌面瀏覽器、PWA 與 Telegram Mini App。

## 架構

- `index.html` — App 主畫面與資料瀏覽：方向量表、重點目標、創作者看法、族群趨勢、標的搜尋／篩選／排序、標的詳情與節目摘要。支援窄螢幕與桌面版。
- `watchlist.js` — 自選標的管理。Telegram Mini App 內透過 Telegram CloudStorage 同步，其他瀏覽器儲存在本機。
- `scripts/validate_app.py`、`tests/test_update_prices.py` — HTML、PWA 資源、資料及價格更新失敗情境驗證。
- `data.json` — 全部內容資料：`meta`、`overview`（方向指數與重點目標）、`creators`、`sectors`、`episodes`（節目摘要）、`cards`（標的與三人看法）、`quotes`（指數報價備援）。外部更新只要改這個檔，頁面即同步。
- `scripts/update_prices.py` — 從公開市場資料抓收盤價，只更新價格欄位（`cards[].close/changePct/closeDate`、`quotes`、`meta.priceDate/pricesUpdatedAt`），不動判讀內容；抓不到的標的保留舊值。
- `.github/workflows/update-prices.yml` — GitHub Actions 定時更新價格並 commit：
  - 平日 14:10（Asia/Taipei，台股盤後）
  - 平日 05:10（Asia/Taipei，美股盤後）
  - 也可手動觸發（Actions → Update prices → Run workflow）

- `.github/workflows/validate.yml` — Pull Request 與 `main` 更新時執行前端與價格更新檢查。

## 本機驗證

```bash
python scripts/validate_app.py
python -m unittest discover -s tests -v
```

GitHub Actions 也會在 pull request 與 `main` 更新時執行相同檢查。

## App 與 Telegram 使用

- 手機可安裝 PWA，支援離線開啟最近一次成功載入的資料。
- Telegram Mini App 內的自選清單使用 Telegram CloudStorage 同步，其他瀏覽器使用本機儲存。
- 品牌識別採用 PRStK、D.inv 原始 Logo 與專為 Consensus Radar 設計的 CR 雷達字標。

## 即時更新方式

1. **報價列**：頁面開啟時前端即時抓公開報價（加權、S&P 500、Nasdaq、費半、道瓊），每 60 秒刷新；抓不到時顯示 `data.json` 的備援報價，再不行顯示「—」。
2. **標的價格**：GitHub Actions 盤後自動更新 `data.json` 並 commit，Pages 隨即同步，不依賴任何外部服務。
3. **逐字稿判讀**（新集數、看法、共識分數）：由維護者更新 `data.json` 的 `episodes` / `cards` / `overview` 後 push，頁面自動反映。價格排程只更新報價欄位，並保留最近一次成功的報價快照。

## 資料來源與聲明

- 看法整理自公開逐字稿與摘要：股癌（Gooaye Notes）、游庭皓逐字稿站、財女珍妮（TinBoker 摘要），摘要皆經改寫，來源連結見頁面節目摘要區。
- 股價為公開市場資料，可能延遲。
- 本專案為公開資訊整理，**非投資建議**。
