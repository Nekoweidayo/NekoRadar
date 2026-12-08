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

## 價格歷史

遊戲詳細資料裡的價格波形圖，會合併三種來源：

1. **這台電腦的紀錄**：每次檢查時記下的價格。
2. **NekoDeals 共享紀錄**（預設開啟）：本專案用 GitHub Actions 每天兩次記錄 Steam 臺灣區所有特價（`tools/price_collector.py`，存在 `price-data` 分支）。程式只會下載，不會上傳任何東西；可以在「設定 → 進階設定」關閉。
3. **IsThereAnyDeal**（選填）：在「進階設定」貼上自己的 IsThereAnyDeal API 金鑰，就能看到以前好幾年的價格。金鑰只加密存在你的電腦，資料也只在你的電腦上顯示。

## 下載與安裝

1. 到本專案的 **Releases** 頁面下載 `NekoDeals-版本-win64.zip`
2. 解壓縮到任何資料夾（例如 `D:\Programs\NekoDeals`），執行裡面的 `NekoDeals.exe`
3. 設定與資料會放在 `%APPDATA%\NekoDeals`；要移除時，刪掉程式資料夾和這個資料夾即可

需要 Windows 10/11 和 Microsoft Edge WebView2 Runtime（Windows 11 和大多數 Windows 10 已內建）。

**Windows 顯示「Windows 已保護您的電腦」**：因為這個程式沒有付費的程式碼簽章憑證，第一次執行時 SmartScreen 會跳出警告。按「其他資訊」→「仍要執行」即可。不放心的話，可以照下面的步驟自己從原始碼建置。

## 從原始碼執行或建置

需要 [Python 3.13](https://www.python.org/downloads/)。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\pythonw NekoDeals.pyw        # 桌面程式
python -m nekodeals scan --dry-run           # 命令列（核心只用標準函式庫）
python -m nekodeals fields                   # 規則可用的欄位、運算子、類型
```

**打包**：`powershell -ExecutionPolicy Bypass -File build.ps1`。會先跑測試，再輸出 `dist\NekoDeals\` 和 zip；套件版本固定在 `requirements-build.txt`，第三方授權會自動放進 `licenses\`。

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

## 授權

NekoDeals 是自由軟體，以 [GNU General Public License v3.0](LICENSE) 授權：你可以自由使用、研究、修改和再散布；再散布（包含修改後的版本）時，必須同樣以 GPL-3.0 提供原始碼。

打包版內含的第三方軟體（Python、pywebview、pystray、Pillow 等）各有自己的授權，清單和全文在程式資料夾的 `licenses\` 裡。

## 免責聲明

- NekoDeals 是個人開發的非官方工具，與 Valve（Steam）、Epic Games 和 IsThereAnyDeal 沒有任何關係，也沒有獲得它們的認可。Steam 和 Epic Games 是各自公司的商標。
- 選填的價格歷史功能使用 [IsThereAnyDeal API](https://isthereanydeal.com/)，需自備金鑰並遵守其[使用條款](https://github.com/IsThereAnyDeal/API/blob/master/TERMS_OF_SERVICE.md)。
- 程式使用的是商店網站本身所用的公開端點，這些端點可能隨時變更或失效。自動領取等功能請自行評估是否符合商店的使用條款。
- 本軟體依 GPL-3.0 以「現狀」提供，不附任何保證。
