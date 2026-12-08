# NekoRadar

在 Windows 上幫你盯 Steam 和 Epic 的特價，有限時免費或符合條件的折扣就通知你。

- 列出現在的限時免費和 Steam 特價，可以搜尋、篩選，看價格變化
- 自己訂提醒條件，例如「折扣 80% 以上、好評 90% 以上」
- 用 Windows 通知或 Discord 通知你
- 登入 Steam 後可以自動領取限時免費遊戲
- 關掉視窗後留在右下角，在背景檢查

它不會購買任何東西，只會領取免費的遊戲。Epic 領取時要做人機驗證，所以 Epic 只會通知，需要你自己去領。

## 下載

1. 到 [Releases](https://github.com/Nekoweidayo/NekoRadar/releases) 下載 `NekoRadar-版本-setup.exe`
2. 執行它，選擇安裝位置，按下一步就好。不需要系統管理員權限。

需要 Windows 10 或 11。

執行安裝檔時，Windows 可能會跳出「Windows 已保護您的電腦」，因為這個程式沒有付費的數位簽章。按「其他資訊」→「仍要執行」就可以了。

不想安裝的話，也可以下載 `NekoRadar-版本-win64.zip`，解壓縮後直接執行 `NekoRadar.exe`。

更新：程式會在有新版本時提醒你（可以在設定裡關掉）。下載新的安裝檔執行一次即可，設定和資料都會保留。

## 怎麼用

打開後先看「特價」頁，點任何一款可以看詳細資料。程式第一次打開時有簡單的教學，每頁右上角的「?」也有說明。

- **收通知**：「通知方式」頁按「傳送測試」，確認右下角有跳出通知。要用 Discord，就新增一個 Discord 通知，貼上頻道的 Webhook 網址。
- **設定條件**：「提醒規則」頁按「新增規則」，從範本開始改。編輯時會直接顯示現在有幾款符合。
- **等某款遊戲打折**：新增規則時選「指定遊戲」，填遊戲名稱。
- **自動領 Steam 免費遊戲**：「設定」→「登入 Steam」，用手機 Steam App 掃 QR Code，再打開自動領取。

Steam 登入不會存你的密碼，只會存登入憑證，而且用 Windows 加密，只有這台電腦的這個帳號能讀。

## 常見問題

**關掉視窗程式就結束了嗎？**
沒有，它會留在右下角系統匣。要完全結束，在貓咪圖示上按右鍵 →「結束」。

**沒有跳出通知？**
看看 Windows「設定 → 系統 → 通知」裡 NekoRadar 有沒有被關掉，或是不是開著勿擾模式。

**設定和資料存在哪？**
`%APPDATA%\NekoRadar`。

**怎麼移除？**
到 Windows「設定 → 應用程式 → 已安裝的應用程式」找到 NekoRadar 解除安裝。它會關閉程式、取消開機自動執行，並問你要不要一起刪除設定和資料。用 zip 版的話，結束程式後刪掉資料夾即可。

**價格歷史從哪來？**
程式每次檢查都會記下價格。另外會下載本專案每天整理的 Steam 台灣區特價紀錄（只下載，不會上傳任何東西）。想看更久以前的價格，可以在進階設定填自己的 [IsThereAnyDeal](https://isthereanydeal.com/) API 金鑰。

**會連到哪些地方？**
只有 Steam、Epic 的商店、GitHub（價格紀錄和檢查新版本），以及你自己設定的通知（例如 Discord）。

## 自己從原始碼執行

需要 Python 3.13。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\pythonw NekoRadar.pyw
```

打包成 exe：`powershell -ExecutionPolicy Bypass -File build.ps1`
跑測試：`python -m unittest discover -s tests`

## 授權

Copyright © 2026 Nekoweidayo

[GPL-3.0](LICENSE)。可以自由使用、修改和分享；分享修改過的版本時，也要用 GPL-3.0 公開原始碼。

這是個人做的非官方工具，和 Valve（Steam）、Epic Games、IsThereAnyDeal 沒有關係。程式用的是商店網站本身的公開介面，商店改版時可能會暫時不能用。自動領取請自行判斷是否符合商店的使用條款。
