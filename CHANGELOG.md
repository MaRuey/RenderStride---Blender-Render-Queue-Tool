# Changelog / 更新紀錄

## 1.9.0

RenderStride now lets multiple receivers join one controller using the same IP and port. This also works across private subnets when receivers can reach the controller, even if the controller cannot connect directly to them.

**Upgrade all computers to 1.9.0 before pairing.** This release removes direct connections from the controller, manual receiver addresses and legacy pairing keys. Network rendering remains experimental.

### Pairing and permissions

1. On the **Controller** tab, click **Start controller** and share the displayed IP.
2. On each **Receiver** tab, enter that IP, click **Request to join** and share the eight-digit code privately.
3. On the controller, select the request, enter the code and click **Pair**.
4. On the receiver, compare both codes. Click **Allow connection** only if they match.

Codes expire after 10 minutes or three incorrect attempts. Each receiver can disconnect independently. Rejoining requires a new code and approval.

Receivers default to receive-only mode. Incoming jobs are skipped until you enable them locally. To let the controller manage jobs, preview frames and download results, enable remote management before joining.

### Dispatch and storage changes since 1.6.0

- Right-click one or more local jobs in **Board** or **Task list** and choose **Dispatch to computer…** to select a receiver. The original jobs stay in the local queue.
- **Send project** accepts a single file or a folder. Each selected `.blend` becomes a separate job. Rendered frames, backups and external assets are excluded. Use Blender’s **Pack Resources** and save before sending. Supply unpacked assets separately.
- Set **Receive folder** before joining to choose where projects and results are stored. Changing it leaves existing files in place. Shared-path dispatch is now under **Advanced**.

See the [network quick guide](WIFI.en.md) for frame splitting, output locations and troubleshooting.

## 1.8.0 updates / 更新

Right-click local jobs on the board or list to pick a paired receiver. **Send project** also accepts a single .blend or a folder with file selection. Only .blend files are uploaded. Set **Receive folder** on the worker. **Connect** detects reverse pairing automatically.

總覽和詳細清單可右鍵派發所選任務。傳送專案可選單檔或資料夾，僅傳選取的 .blend。接收端可設定儲存位置，主控端按「連線」會自動辨識回連配對資訊。

## 1.7.0 updates / 更新

Workers can connect back to the controller across routed private networks.

接收端可以主動連回主控端，支援單向可達的私人網段。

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

## 1.4.1 updates / 更新

The desktop app now ships under the [RenderStride Community License 1.0](LICENSE). The About dialog and notices reflect the change. Earlier MIT grants and the Blender worker’s GPL license remain in effect.

主程式改採 RenderStride Community License 1.0，同步更新「關於」及授權說明。既有 MIT 授權與 Blender Worker 的 GPL 授權維持有效。

## 1.4.0 updates / 更新

- **Preflight** checks project paths, output permissions, free space and overlapping ranges. Normal renders stop at existing outputs.
- **Resume / repair** keeps readable frames and fills gaps. Empty files and detected PNG/JPEG damage are backed up in `.rs-backup-*` before rendering. **Restart** backs up all matching files. Use single-view image sequences and a separate folder per scene. Existing images cannot prove which scene or settings produced them.
- Right-click a folder heading to choose its color in both views.
- **渲染前檢查**會檢查專案路徑、輸出權限、剩餘空間與幀範圍衝突。一般渲染遇到同名輸出會停止。
- **續算／補幀**保留可讀影格，補算缺幀。空檔及偵測到損壞的 PNG／JPEG 會先移到 `.rs-backup-*`。**從頭重排**會備份所有同名輸出。限單視角圖片序列，請為各場景分開資料夾，避免沿用其他場景或舊設定的圖片。
- 右鍵點資料夾標題可選擇底色，看板與清單同步顯示。

