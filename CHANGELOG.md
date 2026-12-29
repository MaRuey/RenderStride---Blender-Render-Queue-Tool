# Historical updates / 歷史更新紀錄

最新版本更新請見 [README](README.md)。舊版紀錄依版本由新到舊排列。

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

