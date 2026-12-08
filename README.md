# NekoDeals

完全在本機執行的 Steam / Epic 特價與限時免費監控程式（Windows 10/11）。

- **特價**：限時免費（含 Epic 下週預告）和 Steam 特價，可搜尋、篩選、排序，點開看詳細資料和價格變化
- **提醒規則**：用「折扣 至少 70 %」這種條件組合，編輯時直接看到目前有幾款符合；進階選項有優先順序、排序、數量上限、自訂運算式
- **資料來源**：Epic 免費遊戲、任意 Steam 商店搜尋、Steam 願望清單、指定遊戲；同一種可以加很多個
- **通知方式**：Windows 通知、Discord、Webhook、寫入檔案、執行自己的程式；每條規則可以用不同的通知方式和格式
- **其他**：勿擾時段、不再顯示的遊戲、關閉後留在系統匣、開機自動執行、淺色／深色主題（預設跟隨 Windows 的主題和主色）
- **外掛**：在 `plugins/` 放 `.py`，用 `nekodeals.registry` 的 `@source`、`@notifier`、`@function` 註冊新的來源、通知或運算式函式

- **Steam 自動領取**：在「設定」登入 Steam（手機 Steam App 掃 QR Code，或帳號密碼＋驗證碼），開啟後每次檢查都會把限時免費遊戲加入收藏庫；也會標出你已經擁有的遊戲。特價詳細頁也有「領取到 Steam 收藏庫」按鈕
- **Epic**：領取時會要求人機驗證，無法自動完成；有新的免費遊戲時會通知你，按「去 Epic 領取」打開頁面

不會購買任何付費遊戲。只會領取價格為 0 的 Steam 遊戲。

Steam 登入只保存登入權杖（不存密碼），並用 Windows DPAPI 加密，只有這台電腦的這個 Windows 帳號能解開。

## 使用

**打包版**：執行 `dist\NekoDeals\NekoDeals.exe`。設定與資料放在 `%APPDATA%\NekoDeals`。

**原始碼**：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install pywebview pystray pillow
.\.venv\Scripts\pythonw NekoDeals.pyw        # 桌面程式
python -m nekodeals scan --dry-run           # 命令列（核心只用標準函式庫）
python -m nekodeals fields                   # 規則可用的欄位、運算子、類型
```

**打包**：`powershell -ExecutionPolicy Bypass -File build.ps1`（會先跑測試），輸出 `dist\NekoDeals\` 與 zip。

**測試**：`python -m unittest discover -s tests`

## 資料來源

| 來源 | 端點 |
|---|---|
| Epic | `store-site-backend-static.ak.epicgames.com/freeGamesPromotions`（`discountPercentage` 是「要付的比例」，0＝免費） |
| Steam 搜尋 | `store.steampowered.com/search/results/?json=1&infinite=1` 取 AppID |
| Steam 詳細 | `api.steampowered.com/IStoreBrowseService/GetItems/v1`（價格、折扣截止、評價、標籤、packageid） |
| Steam 登入 | `api.steampowered.com/IAuthenticationService/*`（和 Steam 網站相同的登入流程） |
| Steam 收藏庫／領取 | `store.steampowered.com/dynamicstore/userdata/`、`/freelicense/addfreelicense/<packageid>` |
| Steam 願望清單 | `api.steampowered.com/IWishlistService/GetWishlist/v1`（個人檔案需公開） |

Epic 的全商店搜尋（GraphQL）被 Cloudflare 擋，所以 Epic 只抓免費遊戲頁的資料。
