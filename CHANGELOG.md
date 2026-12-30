# Historical updates / 歷史更新紀錄

最新版本更新請見 [README](README.md)。舊版紀錄依版本由新到舊排列。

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

