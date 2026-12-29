# Windows 免安裝版與 GitHub Release

## 版本規則

正式版採用主版號、次版號、修訂號。每次發行前以 `src/queue_utils.py` 的 `APP_VERSION` 為準，同步更新說明、範例 Tag 和校驗清單。修正問題遞增修訂號，新增相容功能遞增次版號，不相容變更遞增主版號。網路功能維持實驗性標示。

## 第一次試跑

1. 把本次變更連同 `.github/workflows/release.yml`、`scripts/` 一起提交並推送到 main。
2. 到 GitHub → Actions → **Windows portable release** → **Run workflow**，選 main。
3. 成功後，在該次執行頁面的 Artifacts 下載 **Windows-portable**。解壓外層後會看到免安裝 ZIP 和 SHA-256 校驗檔。手動執行不會建立 Release。
4. 解壓內層 ZIP，在沒有安裝 Python 的 Windows x64 電腦試開 RenderStride.exe。選用 Blender 安裝目錄的 blender.exe，試算 1–3 幀並檢查預覽。請保留 runtime 和 image 資料夾。

## 建立草稿

確認測試通過，且 main 已推送。從專案根目錄使用 PowerShell 執行下列指令。若版本已改，請同步替換 Tag。不要重複使用已發行的 Tag。

```powershell
git tag v1.5.0
git push origin v1.5.0
```

推送 v 開頭的 Tag 會檢查它是否等於 `v` 加上 `src/queue_utils.py` 的 APP_VERSION。只接受三段數字的正式版號。測試、打包、解壓啟動與校驗通過後，才會建立附有 ZIP 和校驗檔的草稿。確認 This is a pre-release 未勾選。前往 Releases 檢查說明及附件，確認後自行按 Publish release。請勿先手動建立同名 Release。

工作流程使用 GitHub 內建的 GITHUB_TOKEN。只有建立草稿的工作要求 contents: write，不需要另存個人 Token。若失敗，先在 Actions 檢查失敗步驟。若同名 Release 已存在，請先核對原有草稿和附件，流程不會覆寫。

## 本機打包（選用）

使用 Windows x64、Python 3.13（含 Tcl/Tk），在專案根目錄執行。首次安裝依賴需要連線至 PyPI。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r scripts/requirements-build.txt
.\.venv\Scripts\python.exe scripts/build_release.py
```

成功後的 ZIP 和 SHA-256 檔位於 dist。此命令不會上傳或發布。打包版包含 Python、Pillow、cryptography 及 Blender Worker，需另裝 Blender。根目錄原有的 EXE 仍是依賴本機 Python 的啟動器。

## 1.5.0 僅打包、不建立 Release

本機提交後推送 main，使用 GitHub CLI 手動啟動工作流程：

```powershell
git push origin main
gh workflow run release.yml --ref main
gh run list --workflow release.yml --branch main --event workflow_dispatch --limit 3
```

從清單複製本次 run ID，再執行 `gh run watch RUN_ID --exit-status` 與 `gh run download RUN_ID -n Windows-portable -D dist/actions-1.5.0`（將 RUN_ID 換成實際數字）。Artifacts 內含 ZIP 及 SHA-256 校驗檔。手動執行只產生 Artifacts，不會建立 Tag 或 Release；也可以直接從 GitHub Actions 網頁選 Run workflow。
