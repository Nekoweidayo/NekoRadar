# NekoDeals

完全在本機執行的 Steam / Epic 特價與限時免費監控程式（Windows 10/11）。

- **特價總覽**：限時免費（含 Epic 下週預告）、Steam 特價卡片，可搜尋、篩選、排序，點開看詳情與本機價格紀錄
- **規則**：條件清單＋進階運算式，有優先度、獨佔、重複通知策略、排序、數量上限，編輯時即時預覽符合數量
- **來源**：Epic 免費／促銷、任意 Steam 商店搜尋（參數全開放）、Steam 願望清單、指定 AppID；同類型可設定多個
- **通知**：Windows 通知、Discord Webhook、通用 Webhook、寫檔、執行自己的程式；每條規則可指定不同管道和模板
- **其他**：勿擾時段、忽略清單／標題正規式、系統匣常駐、開機自動啟動、深色／淺色主題與強調色
- **外掛**：在 `plugins/` 放 `.py`，用 `nekodeals.registry` 的 `@source`、`@notifier`、`@function` 註冊新的來源、通知或運算式函式

不會自動購買任何付費遊戲。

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
| Steam 願望清單 | `api.steampowered.com/IWishlistService/GetWishlist/v1`（個人檔案需公開） |

Epic 的全商店搜尋（GraphQL）被 Cloudflare 擋，所以 Epic 只抓免費遊戲頁的資料。
