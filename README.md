# Consensus Radar

PRStK ｜ D.inv ｜ CR。Consensus Radar 是 GitHub Pages 上的創作者觀點追蹤 App，支援手機、桌面瀏覽器、PWA 與 Telegram Mini App。

## 架構

- `index.html` — App 主畫面與資料瀏覽：方向量表、共識重點、族群趨勢、標的搜尋／篩選／排序、標的詳情與節目摘要。支援窄螢幕與桌面版。
- `watchlist.js` — 自選標的管理。Telegram Mini App 內透過 Telegram CloudStorage 同步，其他瀏覽器儲存在本機。
- `scripts/validate_app.py`、`tests/test_update_prices.py`、`tests/test_ui_acceptance.py` — HTML、PWA 資源、資料、價格更新失敗情境及 Chromium 瀏覽器驗收。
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
python -m unittest discover -s tests -p "test_update_prices.py" -v
python -m pip install playwright==1.55.0
python -m playwright install chromium
python -m unittest discover -s tests -p "test_ui_acceptance.py" -v
```

瀏覽器驗收會啟動本機靜態伺服器，實際檢查手機到桌面寬度、搜尋／篩選／排序、詳細資料、自選、Telegram CloudStorage 成功與失敗情境及離線快取。測試輸出桌面與手機截圖到暫存目錄；GitHub Actions 會保存截圖 artifact。CloudStorage 模擬只驗證前端處理方式，不代表已通過真實 Telegram 帳號驗證。

## App 與 Telegram 使用

- 手機可安裝 PWA，支援離線開啟最近一次成功載入的資料。
- Telegram Mini App 內的自選清單使用 Telegram CloudStorage 同步，其他瀏覽器使用本機儲存。
- 品牌識別採用 PRStK、D.inv 原始 Logo 與專為 Consensus Radar 設計的 CR 雷達字標。

## 即時更新方式

1. **標的價格**：GitHub Actions 盤後自動更新 `data.json` 並 commit，Pages 隨即同步；抓取失敗時保留有效報價快照。
2. **共識內容**（新集數、看法、共識分數）：由維護者更新 `data.json` 的 `episodes` / `cards` / `overview` 後 push，頁面自動反映。排程只更新價格欄位，不更動創作者判讀。
3. **市場指數資料**：現有 `quotes` 欄位保留相容性，本版首頁不顯示市場指數區塊。

## 資料來源與聲明

- 看法整理自公開逐字稿與摘要：股癌（Gooaye Notes）、游庭皓逐字稿站、財女珍妮（TinBoker 摘要），摘要皆經改寫，來源連結見頁面節目摘要區。
- 股價為公開市場資料，可能延遲。
- 本專案為公開資訊整理，**非投資建議**。

## V2.3 內容與 Telegram 更新

- 首頁改為四個內容區塊：共識重點、族群動向、標的追蹤、節目追蹤；各區塊先以英文小標與中文大標分層，資訊卡摘要與右側展開箭頭保持一致。自選清單儲存鍵、價格欄位與既有共識計分邏輯維持相容。
- `data.json` 的創作者資料可提供 `telegramBrief`，用於 Telegram 一眼可讀的最新觀點。原始逐字稿摘要、節目與來源網址仍保留在網站。
- `scripts/consensus_notification.py` 是網站內容與 Telegram 共用的摘要格式：顯示當日方向、重點標的、三位創作者觀點、方向／觀點變化、分歧、族群與來源連結，並附「🎙️ Consensus Radar」網站按鈕。價格快照不會單獨觸發 Telegram 更新。
- `scripts/radar_subscribers.py` 保留現有 Webhook 與 Supabase 訂閱流程，以加密的訂閱狀態去重。V2.3 會將可識別的既有貼文就地編輯為新格式；新集數才另發日期化摘要。只有 Telegram API 回覆成功才更新已讀節目與訊息 ID；結果不明時停止自動重送，避免重複通知。缺少 Bot 憑證、有效收件名單或舊貼文 ID 時會停止該次寫入，並在 Actions 記錄列出缺少項目與可直接發布的草稿。
- `RENDERER_VERSION` 控制一次性舊貼文遷移；每位訂閱者的訊息 ID、已讀節目、摘要快照與版本都保存在既有加密交付紀錄。沒有可編輯貼文識別資料時不會偽造遷移成功。
- `.github/workflows/publish-consensus-telegram.yml` 仍只在 `Validate Consensus Radar` 的 main 更新成功且 Pages 內容相符後執行，使用既有 `TELEGRAM_BOT_TOKEN` Secret；不修改共用 Webhook、Supabase 訂閱資料結構或價格更新流程。
- 驗收涵蓋版面導覽、自選相容、價格欄位不觸發推播、Mini App 按鈕、來源連結、分歧與觀點變化、Telegram 編輯／新貼文去重，以及既有 PR CI。