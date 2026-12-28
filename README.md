# RenderStride

**A Blender render queue for Windows with optional LAN rendering.**

Queue several Blender projects overnight, review finished frames, or share an animation across computers on your local network. RenderStride runs Blender in the background and keeps the queue available while it renders.

[**Quick guide · English**](WIFI.en.md) · [**操作教學 · 繁體中文**](WIFI.zh-TW.md)

**1.3.0-alpha.3** · Windows x64 · English / 繁體中文 · [繁體中文快速入門](#繁體中文快速入門)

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

## Render over a private LAN

Start the worker on the receiving computer, connect from the controller, then approve the request on the receiver. Follow the [English quick guide](WIFI.en.md) or [繁體中文操作教學](WIFI.zh-TW.md) for the exact fields, a three-computer example and troubleshooting.

Each receiver accepts one controller at a time. A session allows up to 20 GiB of incoming data including cached files and project copies. Each output download is limited to 20 GiB and requires remote control permission. The local cache and activity log are under `%LOCALAPPDATA%\BlenderRenderQueuePersonal\network`.

## Security and alpha limitations

- Use trusted private networks and trusted projects only. Keep the ports off the public internet. Blender runs with your account permissions. Remote rendering disables script auto-execution, but Blender is not sandboxed.
- Local CMD runs immediately when you press Enter or Run. The remote interface exposes only approved application operations. Remote logs are read-only.
- Frame allocation is static. Automatic load balancing, reassignment after disconnects, output merging, and built-in internet relaying are unavailable.
- The three-node workflow was tested on one computer using loopback. Physical multi-PC and Octane workflows still need validation.
- **Known issue:** Renaming a completed job can return it to the pending queue. Check its status before restarting the queue.
- **Known issue:** Long job names can be clipped on cards. Ellipsis and full-name hover text are pending.

## 繁體中文快速入門

RenderStride 是 Windows 版 Blender 渲染排程工具。可以在本機排多個專案，也可以把不同專案指派給區網內的電腦，或讓多台電腦分段渲染同一部動畫。

1. 安裝 Blender 和含 Tcl/Tk 的 Python 3.10 以上版本。完整解壓專案，依照上方 Quick start 的 PowerShell 指令安裝依賴套件。
2. 雙擊 `RenderStride.exe` 或執行 `py -3 render_queue.py`。首次啟動預設英文，可從 Language 切換繁體中文。
3. 確認 Blender 路徑，加入專案，選擇新的輸出資料夾，先試算 1–3 幀。
4. 多機操作請看[區域網路設定與分幀指南](WIFI.zh-TW.md)。目前採平均分幀，各台需分別啟動佇列，輸出也需自行整合。

**已知問題**　完成的任務重新命名後，可能回到等待狀態。再次啟動佇列前請先確認。過長的任務名稱目前可能被截斷，尚未支援省略號與滑鼠懸停顯示全名。

## Development

Run `py -3 -X utf8 -m unittest discover -s tests` from the repository root. GUI tests need a graphical desktop. Some integration tests require Blender on PATH or a specific operating system.

The desktop entry point is [render_queue.py](render_queue.py). [blender_worker.py](blender_worker.py) runs inside Blender. [network_ui.py](network_ui.py) manages pairing and dispatch, and [peer.py](peer.py) handles transfers. Windows launcher sources are in [launcher/](launcher/).

## License and credits

Developed by [MaRuey](https://github.com/MaRuey) with AI assistance.

The desktop and network code use the [MIT License](LICENSE). The Blender worker uses [GPL-3.0-or-later](licenses/GPL-3.0.txt). See [NOTICE.md](NOTICE.md) for branding restrictions, third-party software, and warranty terms.
