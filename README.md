# UL Script

在 Windows 上自動執行《UNLIGHT: Revive》的開房、投降與補體力流程。

## 執行方式

1. 在專案資料夾開啟 PowerShell，並安裝 Python 套件。

   ```powershell
   python -m pip install pyautogui mss numpy pillow pywin32
   ```

2. 開啟遊戲並進入對戰大廳。**952 × 849** 和 **952 × 848** 共用同一套點擊座標和取色區塊。其他尺寸以 **952 × 849** 為基準等比例換算。

3. 執行投降流程。

   ```powershell
   python main.py surrender
   ```

   也可以直接執行 `python main.py`。

預設持續執行，按 **F8** 停止。只想跑一輪時，執行 `python main.py surrender --rounds 1`。

用 `python main.py --info` 查看目前可視區與座標倍率。預設允許長寬比與校準基準相差最多 1%，執行期間請維持視窗位置與大小。將 `scale_to_window` 設為 `false` 可要求可視區尺寸與 `expect_size` 完全一致。

## 勝利方

從對戰大廳執行一輪。腳本會等待第一個房間和右側「進入」按鈕出現。進房後會等「對手投降」，依序按下對話框中央的 `OK`、`WIN` 結算畫面的 `OK`、「得到卡片」及領卡畫面右下角的 `OK`。各畫面條件最多等待 60 秒。領卡前會等按鈕區域穩定 2.5 秒，點擊後會等畫面切換，最多點四次。

```powershell
python main.py winner --rounds 1
```

`config.json` 的 `winner.steps` 定義勝利方的進房與結算步驟。`--steps` 可改用自訂步驟檔，覆蓋整輪流程。

勝利方按「進入」後會比對 AP 提示框的三個取色區，以及大廳「創建對戰室」按鈕上的愛心。偵測到 AP 不足時會共用投降方的補 AP 流程。腳本會在 ITEM 畫面按位置選取最上方的體力罐，使用後再從選房重試一次。
