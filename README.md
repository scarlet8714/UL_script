# UL Script

在 Windows 上自動執行《UNLIGHT: Revive》的開房、投降與補體力流程。

## 執行方式

1. 在專案資料夾開啟 PowerShell，並安裝 Python 套件。

   ```powershell
   python -m pip install pyautogui mss numpy pillow pywin32
   ```

2. 開啟遊戲並進入對戰大廳。預設設定使用 **952 × 849** 的遊戲可視區。

3. 執行投降流程。

   ```powershell
   python main.py surrender
   ```

   也可以直接執行 `python main.py`。

預設持續執行，按 **F8** 停止。只想跑一輪時，執行 `python main.py surrender --rounds 1`。
