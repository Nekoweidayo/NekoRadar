# NekoRadar

完全在本機執行的 Steam / Epic 特價與限時免費監控程式（Windows 10/11）。

- **特價**：限時免費（含 Epic 下週預告）和 Steam 特價，可搜尋、篩選、排序，點開看詳細資料和價格變化
- **提醒規則**：用「折扣 至少 70 %」這種條件組合，編輯時直接看到目前有幾款符合；進階選項有優先順序、排序、數量上限、自訂運算式
- **資料來源**：Epic 免費遊戲、任意 Steam 商店搜尋、Steam 願望清單、指定遊戲；同一種可以加很多個
- **通知方式**：Windows 通知、Discord、Webhook、寫入檔案、執行自己的程式；每條規則可以用不同的通知方式和格式
- **其他**：勿擾時段、不再顯示的遊戲、關閉後留在系統匣、開機自動執行、淺色／深色主題（預設跟隨 Windows 的主題和主色）
- **外掛**：在 `plugins/` 放 `.py`，用 `nekoradar.registry` 的 `@source`、`@notifier`、`@function` 註冊新的來源、通知或運算式函式

- **Steam 自動領取**：在「設定」登入 Steam（手機 Steam App 掃 QR Code，或帳號密碼＋驗證碼），開啟後每次檢查都會把限時免費遊戲加入收藏庫；也會標出你已經擁有的遊戲。特價詳細頁也有「領取到 Steam 收藏庫」按鈕
- **Epic**：領取時會要求人機驗證，無法自動完成；有新的免費遊戲時會通知你，按「去 Epic 領取」打開頁面

不會購買任何付費遊戲。只會領取價格為 0 的 Steam 遊戲。

Steam 登入只保存登入權杖（不存密碼），並用 Windows DPAPI 加密，只有這台電腦的這個 Windows 帳號能解開。

## 下載與安裝

1. 到本專案的 **Releases** 頁面下載 `NekoRadar-版本-win64.zip`
2. 解壓縮到任何資料夾（例如 `D:\Programs\NekoRadar`），執行裡面的 `NekoRadar.exe`
3. 設定與資料會放在 `%APPDATA%\NekoRadar`；要移除時，刪掉程式資料夾和這個資料夾即可

需要 Windows 10/11 和 Microsoft Edge WebView2 Runtime（Windows 11 和大多數 Windows 10 已內建）。

**Windows 顯示「Windows 已保護您的電腦」**：因為這個程式沒有付費的程式碼簽章憑證，第一次執行時 SmartScreen 會跳出警告。按「其他資訊」→「仍要執行」即可。不放心的話，可以照下面的步驟自己從原始碼建置。

## 使用教學

程式裡也有：「設定 → 其他 → 使用教學」。

### 1. 第一次打開
- 「特價」頁會列出目前的限時免費和 Steam 特價。點任何一款可以看詳細資料、價格波形圖和過去的特價紀錄。
- 上方可以搜尋、篩選商店、折扣和排序。不想再看到的遊戲，在詳細資料按「不再顯示這款」。

### 2. 收到通知
- 到「通知方式」，確認「Windows 通知」是開著的，按「傳送測試」看看右下角有沒有跳出通知。
- **Discord**：按「新增通知方式」→ 類型選「Discord」，貼上 Webhook 網址，按「傳送測試」。Webhook 網址的取得方式：
  1. 在 Discord 打開要收通知的伺服器（需要「管理 Webhook」權限，自己的伺服器就有）
  2. 伺服器名稱 →「伺服器設定」→「整合」→「Webhook」→「新 Webhook」，選擇頻道
  3. 按「複製 Webhook 網址」。這個網址等於發文的鑰匙，不要分享給別人
- 晚上不想被打擾：「設定 → 勿擾時段」，這段時間的通知會等結束後一起送出。

### 3. 決定哪些特價要通知你
- 到「提醒規則」按「新增規則」，先選一個範本：限時免費、好評遊戲大折扣、我喜歡的類型、便宜好遊戲、史低提醒、指定遊戲。
- 接著用打勾的方式調整條件，例如「折扣至少 80%」。「我喜歡的類型」可以直接點選標籤，也可以排除不想要的標籤。
- 編輯時下方會即時顯示目前有幾款符合，數量太多就把條件調嚴一點。
- 每頁右上角的「?」有說明。

### 資料來源
內建 Epic 免費遊戲、Steam 限時免費、Steam 特價、Steam 願望清單（登入 Steam 後自動使用），查詢方式都已經設定好，在「資料來源」頁面開關即可，也可以選擇商店地區和檢查頻率。

- **Steam 特價**：評價最高的特價遊戲，預設 1,000 款（可選 200～2,000）。Steam 上的特價遊戲有一萬多款，全部抓太慢，所以只看評價高的。
- **Steam 指定遊戲**：提醒規則裡用「名稱包含」指定的遊戲，會直接到 Steam 搜尋，不受上面的數量限制。想等某款冷門遊戲打折，用這個。

### 4. 自動領取 Steam 免費遊戲
1. 「設定 → Steam 帳號與自動領取」→「登入 Steam」
2. 用手機 Steam App 掃 QR Code（推薦），或輸入帳號密碼和 Steam Guard 驗證碼
3. 登入後打開「自動領取 Steam 限時免費遊戲」

只會領價格為 0 的遊戲，不會購買任何東西。密碼不會被保存。Epic 的免費遊戲因為有人機驗證，需要你自己按「去 Epic 領取」。

### 5. 看更早以前的價格（選填）
1. 到 [IsThereAnyDeal](https://isthereanydeal.com/) 註冊並登入（免費），建議驗證 email
2. 打開 [My Apps](https://isthereanydeal.com/apps/my/)，註冊一個應用程式（名稱可以填 NekoRadar），複製頁面上的 API Key
3. NekoRadar「設定 → 進階設定 → IsThereAnyDeal 金鑰」貼上並儲存

### 常見問題
- **關掉視窗程式就結束了嗎？** 不會，它會留在右下角系統匣繼續檢查。要完全結束，在系統匣的貓咪圖示按右鍵 →「結束」。
- **開機自動執行？** 「設定 → 背景執行 → 開機時自動執行」。
- **沒有跳出 Windows 通知？** 檢查 Windows「設定 → 系統 → 通知」裡 NekoRadar 有沒有被關掉，以及是否開著「專注／勿擾」模式。
- **設定和資料在哪？** `%APPDATA%\NekoRadar`，也可以從「設定 → 資料夾 → 打開」進去。

## 價格歷史

遊戲詳細資料裡的價格波形圖，會合併三種來源：

1. **這台電腦的紀錄**：每次檢查時記下的價格。
2. **NekoRadar 共享紀錄**（預設開啟）：本專案用 GitHub Actions 每天兩次記錄 Steam 臺灣區所有特價（`tools/price_collector.py`，存在 `price-data` 分支）。程式只會下載，不會上傳任何東西；可以在「設定 → 進階設定」關閉。
3. **IsThereAnyDeal**（選填）：在「進階設定」貼上自己的 IsThereAnyDeal API 金鑰，就能看到以前好幾年的價格。金鑰只加密存在你的電腦，資料也只在你的電腦上顯示。

## 從原始碼執行或建置

需要 [Python 3.13](https://www.python.org/downloads/)。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\pythonw NekoRadar.pyw        # 桌面程式
python -m nekoradar scan --dry-run           # 命令列（核心只用標準函式庫）
python -m nekoradar fields                   # 規則可用的欄位、運算子、類型
```

**打包**：`powershell -ExecutionPolicy Bypass -File build.ps1`。會先跑測試，再輸出 `dist\NekoRadar\` 和 zip；套件版本固定在 `requirements-build.txt`，第三方授權會自動放進 `licenses\`。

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

NekoRadar 是自由軟體，以 [GNU General Public License v3.0](LICENSE) 授權：你可以自由使用、研究、修改和再散布；再散布（包含修改後的版本）時，必須同樣以 GPL-3.0 提供原始碼。

打包版內含的第三方軟體（Python、pywebview、pystray、Pillow 等）各有自己的授權，清單和全文在程式資料夾的 `licenses\` 裡。

## 免責聲明

- NekoRadar 是個人開發的非官方工具，與 Valve（Steam）、Epic Games 和 IsThereAnyDeal 沒有任何關係，也沒有獲得它們的認可。Steam 和 Epic Games 是各自公司的商標。
- 選填的價格歷史功能使用 [IsThereAnyDeal API](https://isthereanydeal.com/)，需自備金鑰並遵守其[使用條款](https://github.com/IsThereAnyDeal/API/blob/master/TERMS_OF_SERVICE.md)。
- 程式使用的是商店網站本身所用的公開端點，這些端點可能隨時變更或失效。自動領取等功能請自行評估是否符合商店的使用條款。
- 本軟體依 GPL-3.0 以「現狀」提供，不附任何保證。
