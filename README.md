# RenderStride

**A Blender render queue for Windows with experimental LAN rendering.**

**Drag & Drop** a `.blend` file onto **Waiting**, click **Save task**, then **Start queue**. Drop a folder to queue several projects at once.

**拖曳就能排程。** 把 `.blend` 拖到「等待中」，按「儲存任務」再按「開始佇列」。一次拖入整個資料夾也可以。

> **Experimental network features · 網路協作為實驗性功能**
> Use trusted projects on a private LAN. Test a few frames first. 請在可信任的區網內先用少量影格測試。

[**Quick guide · English**](WIFI.en.md) · [**操作教學 · 繁體中文**](WIFI.zh-TW.md)

**1.8.0** · Windows x64 · English / 繁體中文 · [繁體中文快速入門](#繁體中文快速入門)

## Download / 下載

[**Download RenderStride for Windows x64 · 下載 Windows 免安裝版**](https://github.com/MaRuey/RenderStride---Blender-Render-Queue-Tool/releases)

1. Under **Assets**, download `RenderStride-1.8.0-Windows-x64.zip`. 從 **Assets** 下載上述 Windows x64 免安裝版。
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

Send selected .blend files to a paired computer, use a shared project path, or divide an animation’s frame range across the local computer and paired receivers. Each computer renders complete frames.

將選取的 .blend 傳給已配對電腦、使用共用專案路徑，或把動畫幀範圍分配給本機與多台接收端；每台電腦各自渲染完整影格。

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

On B, choose **Receiver → Start worker → Copy pairing info**. Paste it on A under **Controller**, click **Connect**, then approve on B. Follow the [English quick guide](WIFI.en.md) or [繁體中文操作教學](WIFI.zh-TW.md) for the exact fields, a three-computer example and troubleshooting.

Each receiver accepts one controller at a time. A session allows up to 20 GiB of incoming data including cached files and project copies. Each output download is limited to 20 GiB and requires remote control permission. By default the local cache and activity log are under `%LOCALAPPDATA%\BlenderRenderQueuePersonal\network`.

## Security and limitations

- Use trusted private networks and trusted projects only. Keep the ports off the public internet. Blender runs with your account permissions. Remote rendering disables script auto-execution, but Blender is not sandboxed.
- Local CMD runs immediately when you press Enter or Run. The remote interface exposes only approved application operations. Remote logs are read-only.
- Remote overview statistics are snapshots of active tasks; the top summary remains local. Frame allocation is static. Automatic load balancing, reassignment after disconnects, output merging, and built-in internet relaying are unavailable.
- The three-node workflow was tested on one computer using loopback. Physical multi-PC and Octane workflows still need validation.

## 繁體中文快速入門

RenderStride 是 Windows 版 Blender 渲染排程工具。可以在本機排多個專案，也可以把不同專案指派給區網內的電腦，或讓多台電腦分段渲染同一部動畫。

1. 安裝 Blender，從 Releases 下載 Windows x64 免安裝版並完整解壓。
2. 雙擊 `RenderStride.exe`。首次啟動預設英文，可從 Language 切換繁體中文。
3. 確認 Blender 路徑，加入專案，選擇新的輸出資料夾，先試算 1–3 幀。
4. 多機操作請看[區域網路設定與分幀指南](WIFI.zh-TW.md)。目前採平均分幀，各台需分別啟動佇列，輸出也需自行整合。


## 1.8.0 updates / 更新

Right-click local jobs on the board or list to pick a paired receiver. **Send project** also accepts a single .blend or a folder with file selection. Only .blend files are uploaded. Set **Receive folder** on the worker. **Connect** detects reverse pairing automatically.

總覽和詳細清單可右鍵派發所選任務。傳送專案可選單檔或資料夾，僅傳選取的 .blend。接收端可設定儲存位置，主控端按「連線」會自動辨識回連配對資訊。

## 1.7.0 updates / 更新

Workers can connect back to the controller across routed private networks. See [reverse pairing](WIFI.en.md).

接收端可以主動連回主控端，支援單向可達的私人網段。請見[回連教學](WIFI.zh-TW.md)。

## 1.6.0 updates / 更新

- Context menus follow the clicked monitor, including negative desktop coordinates; long menus scroll inside the work area.
- Double-click a completed task to open its output folder. Other editable tasks open settings; thumbnails open sequence preview. Both views show bilingual interaction hints.
- Rendering cards and task lists show **Avg. s/frame** and **ETA**. Measurements use completed frames from the current attempt; ETA excludes first-frame warm-up, uses a bounded recent window with outlier trimming and smoothing, and waits for three post-warm-up samples. It stops when progress is uncertain; it is still an estimate for changing scene complexity.
- First written PNG/JPEG/WebP frames can supply thumbnails while rendering. Open sequence previews grow as more completed frames arrive. Other image formats depend on decoder support; Blender-based thumbnail conversion waits until idle.
- Network tasks now have a board using the overview’s renderer and a matching detailed list. All connected receivers are monitored independently, including while the network window is hidden; overview cards and list rows identify the computer and stale/disconnected data. Overview summary statistics remain local to avoid mixing local queue totals with changing remote snapshots.
- Remote sequence preview requires control permission and a task assigned to this session. It transfers bounded proxies, not original outputs: up to 640 px, the first 4,096 completed frames, a 64 MiB / 512-file disk cache, and a bounded viewer memory cache. Unrelated current tasks are status-only when control is permitted. Older peers can still report status; new preview/metrics features require 1.6.0 on the receiver.
- Before network dispatch, a bilingual confirmation reminds you to use Blender **File → External Data → Pack Resources**, save the `.blend`, and collect external caches/videos in the project folder. RenderStride does not pack resources automatically.
- Windows portable builds now carry **RenderStride** executable description, product name and version metadata for Task Manager. Source launches still run as Python; Blender render processes remain `blender.exe`.
- Automatic `.rs-backup-*` creation is removed. Existing outputs require **Overwrite**, **New folder**, or **Cancel**. Resume keeps readable frames and only replaces damaged frames after consent. New folder renders the full selected range without changing old images. Overwriting is permanent and outside Undo; old backup folders are left untouched.

- 多螢幕右鍵選單依點擊所在螢幕定位，支援負座標；超長選單可捲動。
- 雙擊完成任務開啟輸出資料夾，其他可編輯任務開啟設定；點縮圖開啟序列預覽，看板與清單均有中英文提示。
- 渲染卡片與詳細清單加入**平均秒／幀與 ETA**，使用本次嘗試的完成影格量測；ETA 排除首幀暖機，依近期有界樣本、異常值修剪及平滑估算；暖機後至少三筆有效樣本才顯示，不確定時停止倒數。場景複雜度變化仍會影響準確度。
- 首張 PNG／JPEG／WebP 完整寫入後可顯示縮圖，序列預覽會隨已完成影格增加；其他格式依解碼支援，需 Blender 轉換的縮圖仍等候閒置時處理。
- 網路頁加入共用總覽樣式的看板與詳細清單；各已連線接收端獨立監看，關閉網路視窗仍可在總覽查看當前任務，並標示來源電腦、過期與斷線。總覽上方統計仍限本機任務。
- 遠端序列預覽須有控制權，且限本次連線指派的任務；傳送最長邊 640px 的代理圖、最多前 4,096 個完成影格，本機代理磁碟快取上限 64 MiB／512 檔，播放器記憶體亦有上限，不下載原始影格。其他本機任務僅在允許控制時提供唯讀狀態；舊版可回報狀態，新預覽及耗時資訊需接收端升級至 1.6.0。
- 網路派發前增加中英文確認：請先在 Blender 執行 **File → External Data → Pack Resources** 並儲存 `.blend`；無法內嵌的快取、影片等請整理到專案資料夾。程式不會自動打包資源。
- Windows 免安裝版加入 **RenderStride** 程序描述、產品名稱與版本資訊，便於在工作管理員辨識；原始碼啟動仍是 Python，渲染子程序仍是 `blender.exe`。
- 取消自動建立 `.rs-backup-*`。同名輸出改選**覆蓋／另建資料夾／取消**；續算保留正常影格，確認後才替換損壞影格。另建資料夾會重算完整選定範圍。覆蓋無法復原，既有備份不自動刪除。

[Previous updates / 歷史更新紀錄](CHANGELOG.md)

## Pause and resume / 暫停與續算

**Pause current** stops the background Blender process owned by this task and keeps completed frames. Resume starts a new Blender process and reloads the project; it does not keep the scene in memory. **Pause after** finishes the current whole task before pausing the queue. Blender windows you opened yourself are unaffected.

**暫停目前**會終止該任務的背景 Blender 程序並保留完成影格；續算會啟動新程序、重新載入專案，不是把場景留在記憶體中暫停。**完成後暫停**會先完成目前整個任務，再暫停佇列。你自行開啟的 Blender 視窗不受影響。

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
