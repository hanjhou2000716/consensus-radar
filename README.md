# Consensus Radar

股癌 × 游庭皓 × 財女珍妮・創作者共識追蹤。GitHub Pages 完整 app，可獨立運作、即時同步。

## 架構

- `index.html` — 單檔前端（無印深色圖示排版）：方向量表、重點目標、圖示磚、族群趨勢、標的清單（搜尋／篩選／排序）、點標的詳細抽屜、節目摘要手風琴。繁體中文。
- `data.json` — 全部內容資料：`meta`、`overview`（方向指數與重點目標）、`creators`、`sectors`、`episodes`（節目摘要）、`cards`（標的與三人看法）、`quotes`（指數報價備援）。外部更新只要改這個檔，頁面即同步。
- `scripts/update_prices.py` — 從公開市場資料抓收盤價，只更新價格欄位（`cards[].close/changePct/closeDate`、`quotes`、`meta.priceDate/updatedAt`），不動判讀內容；抓不到的標的保留舊值。
- `.github/workflows/update-prices.yml` — GitHub Actions 定時更新價格並 commit：
  - 平日 14:10（Asia/Taipei，台股盤後）
  - 平日 05:10（Asia/Taipei，美股盤後）
  - 也可手動觸發（Actions → Update prices → Run workflow）

## 即時更新方式

1. **報價列**：頁面開啟時前端即時抓公開報價（加權、S&P 500、Nasdaq、費半、道瓊），每 60 秒刷新；抓不到時顯示 `data.json` 的備援報價，再不行顯示「—」。
2. **標的價格**：GitHub Actions 盤後自動更新 `data.json` 並 commit，Pages 隨即同步，不依賴任何外部服務。
3. **逐字稿判讀**（新集數、看法、共識分數）：由維護者更新 `data.json` 的 `episodes` / `cards` / `overview` 後 push，頁面自動反映。

## 資料來源與聲明

- 看法整理自公開逐字稿與摘要：股癌（Gooaye Notes）、游庭皓逐字稿站、財女珍妮（TinBoker 摘要），摘要皆經改寫，來源連結見頁面節目摘要區。
- 股價為公開市場資料，可能延遲。
- 本專案為公開資訊整理，**非投資建議**。
