# RenderStride

**A Blender render queue for Windows with experimental LAN rendering.**

**Drag & Drop** a `.blend` file onto **Waiting**, click **Save task**, then **Start queue**. Drop a folder to queue several projects at once.

**拖曳就能排程。** 把 `.blend` 拖到「等待中」，按「儲存任務」再按「開始佇列」。一次拖入整個資料夾也可以。

> **Experimental network features · 網路協作為實驗性功能**
> Use trusted projects on a private LAN. Test a few frames first. 請在可信任的區網內先用少量影格測試。

[**Quick guide · English**](WIFI.en.md) · [**操作教學 · 繁體中文**](WIFI.zh-TW.md)

**1.5.0** · Windows x64 · English / 繁體中文 · [繁體中文快速入門](#繁體中文快速入門)

## Download / 下載

[**Download RenderStride for Windows x64 · 下載 Windows 免安裝版**](https://github.com/MaRuey/RenderStride---Blender-Render-Queue-Tool/releases)

1. Under **Assets**, download `RenderStride-1.5.0-Windows-x64.zip`. 從 **Assets** 下載上述 Windows x64 免安裝版。
2. Extract the entire ZIP and open `RenderStride.exe`. 完整解壓，保留 `runtime/` 和 `image/`，雙擊 `RenderStride.exe`。
3. Select `blender.exe` in Settings. Python is included. 請另行安裝 Blender，並在設定中選擇 `blender.exe`，免安裝版已內建 Python。

**Source code** ZIPs require a separate Python installation. GitHub 自動產生的原始碼 ZIP 需要另裝 Python。

## Features / 功能特色

### Drag, drop, queue / 拖曳就能建立任務

Drop a `.blend` file onto **Waiting**, review its frame range and output folder, then click **Save task**. Drop an entire folder to add several projects, and press **Start queue** when you are ready.

把 `.blend` 檔案拖到「等待中」，確認幀範圍與輸出資料夾後按「儲存任務」。也能拖入整個資料夾，一次加入多個專案；準備好後按「開始佇列」。

![Drag a Blender project into RenderStride and save it as a queued task / 拖曳 Blender 專案並儲存為排程任務](image/features/drag-and-drop.gif)

### Preview the sequence / 直接播放渲染序列

Click a task’s thumbnail to open its image sequence. Play or pause, scrub through frames, adjust playback FPS, and zoom in to inspect the result without opening another application.

點選任務縮圖即可開啟圖片序列預覽。直接播放、暫停、拖曳時間軸，調整播放 FPS，或放大檢查畫面，不必切換到其他軟體。

![Open a rendered image sequence and play it in the built-in preview / 使用內建預覽播放渲染完成的圖片序列](image/features/sequence-preview.gif)

### Keep every task in view / 任務進度一目了然

Switch between **Board** and **Task list** to see status, frame ranges, completed frames and output paths. Use task folders, search and filters to organize projects; multi-select tasks to batch edit or reorder them, with Undo / Redo for queue edits.

切換「任務看板」與「詳細清單」，查看狀態、幀範圍、完成幀數及輸出位置。透過任務資料夾、搜尋與篩選整理專案；多選後可批次編輯或調整順序，佇列編輯也支援復原／重做。

![RenderStride task list showing completed jobs, frame counts and output paths / 清楚呈現任務狀態、完成幀數與輸出位置的詳細清單](image/features/task-layout.png)

### Render across your LAN (Experimental) / 區網多機渲染（實驗性）

Send a project folder to a paired computer, use a shared project path, or divide an animation’s frame range across the local computer and paired receivers. Each computer renders complete frames.

將專案資料夾傳給已配對電腦、使用共用專案路徑，或把動畫幀範圍分配給本機與多台接收端；每台電腦各自渲染完整影格。

For example, splitting frames 1–100 across three computers gives the following assignments.

| Computer | Frames | Count |
| --- | ---: | ---: |
| Local computer | 1–34 | 34 |
| Receiver B | 35–67 | 33 |
| Receiver C | 68–100 | 33 |

## Quick start

For the portable build, follow [Download](#download--下載) above. The steps below are for running from source.

1. Install Blender and Python 3.10 or newer with Tcl/Tk and the Windows Python launcher. For Octane projects, configure and license the renderer on each participating computer.
2. Download and extract the entire repository, or clone it. Keep the files together. Open PowerShell in the project root.
3. Install the preview and network dependencies and launch the app.

```powershell
py -3 -m pip install Pillow cryptography
py -3 render_queue.py
```

Pillow supports previews. The receiver needs cryptography. You can also double-click `RenderStride.exe`, an unsigned launcher that uses your installed Python. It requires the adjacent scripts and assets.

4. Check the Blender executable in Settings. Add a trusted project, choose a new output folder, and render frames 1–3. Verify the images before queuing a longer run.

English is the default on first launch. Existing language preferences are preserved. Before upgrading, close the previous version and back up your projects, outputs, and `%LOCALAPPDATA%\BlenderRenderQueuePersonal`.

## Render over a private LAN (Experimental)

On B, choose **Receiver → Start worker → Copy pairing info**. Paste it on A under **Controller**, click **Connect to receiver**, then approve on B. Follow the [English quick guide](WIFI.en.md) or [繁體中文操作教學](WIFI.zh-TW.md) for the exact fields, a three-computer example and troubleshooting.

Each receiver accepts one controller at a time. A session allows up to 20 GiB of incoming data including cached files and project copies. Each output download is limited to 20 GiB and requires remote control permission. The local cache and activity log are under `%LOCALAPPDATA%\BlenderRenderQueuePersonal\network`.

## Security and limitations

- Use trusted private networks and trusted projects only. Keep the ports off the public internet. Blender runs with your account permissions. Remote rendering disables script auto-execution, but Blender is not sandboxed.
- Local CMD runs immediately when you press Enter or Run. The remote interface exposes only approved application operations. Remote logs are read-only.
- Frame allocation is static. Automatic load balancing, reassignment after disconnects, output merging, and built-in internet relaying are unavailable.
- The three-node workflow was tested on one computer using loopback. Physical multi-PC and Octane workflows still need validation.

## 繁體中文快速入門

RenderStride 是 Windows 版 Blender 渲染排程工具。可以在本機排多個專案，也可以把不同專案指派給區網內的電腦，或讓多台電腦分段渲染同一部動畫。

1. 安裝 Blender，從 Releases 下載 Windows x64 免安裝版並完整解壓。
2. 雙擊 `RenderStride.exe`。首次啟動預設英文，可從 Language 切換繁體中文。
3. 確認 Blender 路徑，加入專案，選擇新的輸出資料夾，先試算 1–3 幀。
4. 多機操作請看[區域網路設定與分幀指南](WIFI.zh-TW.md)。目前採平均分幀，各台需分別啟動佇列，輸出也需自行整合。


## 1.5.0 updates / 更新

- Ctrl-click to select several tasks; Shift-click selects a range in both board and list views. Ctrl+A selects the current view’s filtered tasks.
- **Batch edit** applies only checked fields: frame range, output folder, Octane and task folder. Changing render settings requeues the task and protects existing outputs. Run preflight before starting, especially when sharing output folders.
- Edit, duplicate, remove, skip/restore, export, move and drag selected tasks together. Drag onto a folder heading to assign the selection. Other task detail/render actions use the first selected task.
- **Undo / Redo** (Ctrl+Z / Ctrl+Y or Ctrl+Shift+Z) stores up to 100 queue edits during this session, including add/import and folder colors. Text fields retain their native shortcuts. History resets when the app closes.
- Folder management starts with the current selection and supports rename/merge and dissolve. These operations organize the queue without moving files.
- Batch changes validate the whole selection and roll back if saving fails. Running/edited tasks are protected. Undo refuses conflicting changes and never rewinds render progress. Render controls, remote operations and output files are outside local undo history. Networking remains experimental; the protocol and task-file format are unchanged.

- 看板與清單均支援 Ctrl 點選多選、Shift 範圍選取；Ctrl+A 選取目前檢視的篩選結果。
- **批次編輯**只套用勾選欄位：幀範圍、輸出資料夾、Octane、任務資料夾。變更渲染設定後重新排入並保護既有輸出；共用輸出位置時請先執行渲染前檢查。
- 選取多項後可批次編輯、複製、移除、略過／恢復、匯出、排序與拖曳；拖到資料夾標題可批次歸類。其他任務詳情與渲染操作使用第一個選取項目。
- **復原／重做**支援 Ctrl+Z、Ctrl+Y 或 Ctrl+Shift+Z，保留本次工作階段最近 100 筆編輯，包含新增、匯入與資料夾配色。文字欄位保留原生快捷鍵；關閉程式後清除歷史。
- 資料夾管理預先勾選目前選取任務，可重新命名、合併及解散，不會移動實際檔案。
- 整批先驗證，存檔失敗則回復；保護執行中／編輯中任務，復原遇到資料衝突會拒絕，不回捲渲染進度。渲染啟停、遠端操作與輸出檔不屬於本機復原範圍。網路功能維持實驗性，沿用既有通訊協定與任務檔格式。

[Previous updates / 歷史更新紀錄](CHANGELOG.md)

## Windows portable build

[Build a Windows ZIP or create a draft release](scripts/RELEASE.md) with GitHub Actions.

## Development

From the repository root in PowerShell, run `$env:PYTHONPATH = "$PWD\src"` followed by `py -3 -X utf8 -m unittest discover -s tests`. GUI tests need a graphical desktop. Some integration tests require Blender on PATH or a specific operating system.

The desktop entry point is [render_queue.py](render_queue.py). [blender_worker.py](src/blender_worker.py) runs inside Blender. [network_ui.py](src/network_ui.py) manages pairing and dispatch, and [peer.py](src/peer.py) handles transfers. Windows launcher sources are in [launcher/](launcher/).

## License and credits

Developed by [MaRuey](https://github.com/MaRuey) with AI assistance.

The desktop app, launcher, networking code and accompanying documentation are source-available under the [RenderStride Community License 1.0](LICENSE).

- **Commercial use** is allowed. You can run an internal render farm, charge for rendering services and sell rendered output.
- **Free redistribution** requires the full license and applicable notices. For modified distributions, identify the build as unofficial, describe your changes and follow the branding rules in section 5.
- **Paid distribution or paid access** to the queue itself requires separate written permission. This includes bundling the software with a paid product.

The [Blender worker](src/blender_worker.py) is separately licensed under [GPL-3.0-or-later](licenses/GPL-3.0.txt). See [NOTICE.md](NOTICE.md) for branding, prior licenses, third-party software and warranty terms.
