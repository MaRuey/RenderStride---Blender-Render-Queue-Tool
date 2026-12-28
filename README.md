# RenderStride

**A Blender render queue for Windows with experimental LAN rendering.**

**Drag & Drop** a `.blend` file onto **Waiting**, click **Save task**, then **Start queue**. Drop a folder to queue several projects at once.

**拖曳就能排程。** 把 `.blend` 拖到「等待中」，按「儲存任務」再按「開始佇列」。一次拖入整個資料夾也可以。

![RenderStride overview with queued, skipped, rendering and completed jobs](image/overview.png)

*Demo queue with sample data · 示範畫面使用模擬排程。*

> **Experimental network features · 網路協作為實驗性功能**
> Use trusted projects on a private LAN. Test a few frames first. 請在可信任的區網內先用少量影格測試。

[**Quick guide · English**](WIFI.en.md) · [**操作教學 · 繁體中文**](WIFI.zh-TW.md)

**1.3.0-alpha.4** · Windows x64 · English / 繁體中文 · [繁體中文快速入門](#繁體中文快速入門)

## Download / 下載

**[Download ZIP · 下載完整專案（main）](https://github.com/MaRuey/RenderStride---Blender-Render-Queue-Tool/archive/refs/heads/main.zip)**

| Step | English | 繁體中文 |
| --- | --- | --- |
| 1 | Click the link above or choose **Code → Download ZIP** on GitHub. | 點上方連結，或在 GitHub 點綠色 **Code → Download ZIP**。 |
| 2 | Right-click the ZIP → **Extract All**. Open the folder containing `RenderStride.exe`. | 在 ZIP 上按右鍵 → **解壓縮全部**，進入有 `RenderStride.exe` 的資料夾。 |
| 3 | Follow [Quick start](#quick-start) to install Python and dependencies, then double-click `RenderStride.exe`. | 先依下方 [Quick start](#quick-start) 安裝 Python 和依賴套件，再雙擊 `RenderStride.exe`。 |

Keep `launch.pyw`, `src/` and `image/` beside the EXE. The ZIP follows the main branch and may change.

請保留與 EXE 同層的 `launch.pyw`、`src/` 和 `image/`。單獨下載 EXE 無法啟動。此連結會下載 main 分支當前版本。

## What you can do

- **Organize a queue.** Drop in `.blend` files, set frame ranges and output folders, reorder jobs, or schedule a start time.
- **Monitor renders.** Switch between board and list views, inspect logs, preview image sequences, and resume from confirmed frames.
- **Send a project.** Choose a paired computer and transfer a project folder, or use a shared project path.
- **Split an animation.** Divide a frame range evenly across the local computer and paired receivers. Each computer renders complete frames.

For example, splitting frames 1–100 across three computers gives the following assignments.

| Computer | Frames | Count |
| --- | ---: | ---: |
| Local computer | 1–34 | 34 |
| Receiver B | 35–67 | 33 |
| Receiver C | 68–100 | 33 |

## Quick start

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

## Security and alpha limitations

- Use trusted private networks and trusted projects only. Keep the ports off the public internet. Blender runs with your account permissions. Remote rendering disables script auto-execution, but Blender is not sandboxed.
- Local CMD runs immediately when you press Enter or Run. The remote interface exposes only approved application operations. Remote logs are read-only.
- Frame allocation is static. Automatic load balancing, reassignment after disconnects, output merging, and built-in internet relaying are unavailable.
- The three-node workflow was tested on one computer using loopback. Physical multi-PC and Octane workflows still need validation.

## 繁體中文快速入門

RenderStride 是 Windows 版 Blender 渲染排程工具。可以在本機排多個專案，也可以把不同專案指派給區網內的電腦，或讓多台電腦分段渲染同一部動畫。

1. 安裝 Blender 和含 Tcl/Tk 的 Python 3.10 以上版本。完整解壓專案，依照上方 Quick start 的 PowerShell 指令安裝依賴套件。
2. 雙擊 `RenderStride.exe` 或執行 `py -3 render_queue.py`。首次啟動預設英文，可從 Language 切換繁體中文。
3. 確認 Blender 路徑，加入專案，選擇新的輸出資料夾，先試算 1–3 幀。
4. 多機操作請看[區域網路設定與分幀指南](WIFI.zh-TW.md)。目前採平均分幀，各台需分別啟動佇列，輸出也需自行整合。


## Alpha 4 updates / 更新

- **Receiver / Controller** sections now use a single pairing code. No Wi-Fi discovery is required.
- Renaming a job preserves its progress. Hover over a truncated card title to read the full name.
- 連線設定已區分接收方和主控方。直接貼上配對資訊即可連線，已移除 Wi-Fi 搜尋。
- 只改名稱會保留完成狀態及進度。任務卡長名稱以 `...` 省略，滑鼠移到名稱上可看全文。

## Windows portable build

[Build a Windows ZIP or create a draft release](scripts/RELEASE.md) with GitHub Actions.

## Development

From the repository root in PowerShell, run `$env:PYTHONPATH = "$PWD\src"` followed by `py -3 -X utf8 -m unittest discover -s tests`. GUI tests need a graphical desktop. Some integration tests require Blender on PATH or a specific operating system.

The desktop entry point is [render_queue.py](render_queue.py). [blender_worker.py](src/blender_worker.py) runs inside Blender. [network_ui.py](src/network_ui.py) manages pairing and dispatch, and [peer.py](src/peer.py) handles transfers. Windows launcher sources are in [launcher/](launcher/).

## License and credits

Developed by [MaRuey](https://github.com/MaRuey) with AI assistance.

The desktop and network code use the [MIT License](LICENSE). The Blender worker uses [GPL-3.0-or-later](licenses/GPL-3.0.txt). See [NOTICE.md](NOTICE.md) for branding restrictions, third-party software, and warranty terms.
