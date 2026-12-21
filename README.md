# STR 騎士儀表 — 公開資料源與封閉測試指南

本倉庫提供 **STR 騎士儀表**（`tw.baoo.riderdash`，原 CXR Rider Hub）所需的公開資源：

- **台灣測速照相合併資料庫**：每週一 03:00（UTC+8）透過 GitHub Actions 自動更新。
- **封閉測試指南與隱私權政策**：發布於 [GitHub Pages](https://baoo1230.github.io/cxr-rider-hub-public/)。

## 資料檔案（`data/`）

App 透過 GitHub Raw 讀取下列 JSON 資料檔（路徑與更新排程維持固定）：

- `data/speedcam_tw.json` — 全台合併測速照相資料庫
- `data/speedcam_north.json` / `speedcam_central.json` / `speedcam_south.json` / `speedcam_east.json` / `speedcam_islands.json` — 分區資料庫

## 自動化建置

- 排程：`.github/workflows/update-speedcam-db.yml`（每週一 03:00 UTC+8，支援手動觸發）
- 腳本：`scripts/build_speedcam_db.py`

## 資料來源與授權標示

- **程式碼與建置腳本**：採用 [MIT License](LICENSE)。
- **內政部警政署「測速執法設置地點」（資料集編號 7320）**：依[政府資料開放授權條款－第 1 版](https://data.gov.tw/license)（Open Government Data License, version 1.0）提供。
- **OpenStreetMap（Geofabrik Taiwan PBF）**：© OpenStreetMap contributors，依 [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/) 授權使用。
