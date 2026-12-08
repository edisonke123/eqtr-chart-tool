# EQTR Chart Tool

EQTR 測試 log 解析與圖表產生工具：Log → CSV → HTML 一鍵完成。

- **主程式**: `eqtr_chart_tool.py`（雙擊 `EQTRChart.bat` 啟動 GUI）
- **驗證腳本**: `verify_eqtr_pipeline.py`（legacy 格式 Log→CSV→HTML 數據驗證）
- **使用方式**: 選 log 檔（可多選）→ 選輸出目錄 → 自動產生 `<PF代碼>_eqtr_result.csv` 與 `<PF代碼>_eqtr_result_chart.html`

## 已完成功能

### 1. 雙格式自動偵測
| 格式 | log 特徵 | 適用版本 |
|------|---------|---------|
| legacy | `u32RXlane0_FOM= 0x.., TxEQTRSetting= 0x.., dwFEC_ERROR=..` | PF015_2120~2122 |
| hstdev（新版） | `Hst - lane0_FOM=.., lane1_FOM=.., TxEQTRSetting=..` + `Dev - ...` 兩行一組 | SPEC_EQTR, PF015_2229+ |

- hstdev 錯誤數據從同 block 內擷取：`-Tester/-device 0x15C3 (FEC_ERROR)`、`0x15C4 (CRC_ERROR)`、`0x15C5 (FORMAT_ERROR)`、`0x15C6 (Recovery_ERROR)`、`recovery_error_count(low/high)`
- 支援 Hst/Dev 同行或分行兩種寫法
- 無匹配資料時優雅跳過（不 crash）

### 2. 檔案命名
輸出以 log 檔名中 PF 代碼命名，如 `PF015_2229_eqtr_result.csv`

### 3. CSV 格式
- **legacy**（每 lane 一列）：`Lane, u32RXlane0_FOM, u32RXlane1_FOM, TxEQTRSetting, dwFEC_ERROR, dwRecovery_ERROR_low, dwRecovery_ERROR_high`
- **hstdev**（每設定一列，9 欄）：`TxEQTRSetting, Hst_lane0_FOM, Hst_lane1_FOM, Dev_lane0_FOM, Dev_lane1_FOM, Dev_FEC_ERROR, Dev_CRC_ERROR, Dev_FORMAT_ERROR, Dev_Recovery_ERROR`
- FOM 為 10 進位；錯誤值為 `0x` hex；**CSV 保留原始值**（0xFFFFFFFF 不轉換）
- FEC/Recovery 僅 Dev 側欄位；log 中未量測的 cycle 存空值

### 4. HTML 圖表
- **legacy**：6 表 — Lane0/Lane1 FOM、FEC_ERROR、Recovery_ERROR、Lane0/Lane1 Win Count
- **hstdev**：10 表，雙欄直式排列（**最終版面**）：
  - 左欄：Hst Lane0 FOM → Hst Lane1 FOM → Hst Lane0/1 WIN COUNT → FEC_ERROR
  - 右欄：Dev Lane0 FOM → Dev Lane1 FOM → Dev Lane0/1 WIN COUNT → Recovery_ERROR
  - FEC_ERROR 與 Recovery_ERROR 位於兩欄尾端、同一列左右並排（FEC/Recovery 數據僅 Dev 側）
- 白底、FOM/FEC/Recovery 白→綠漸層、Win Count 白→藍漸層
- 表格固定寬度 420px 對齊（`table-layout: fixed`）
- 格式：FOM/FEC/Recovery 顯示 MIN/AVG/MAX

### 5. 數據邏輯
- **TxEQTRSetting 解碼**：bit0-3 = PRE（X軸）、bit16-19 = POST（Y軸）
- **Win Count**：FOM 序列每 num_keys 個（一輪 sweep）切一 cycle，每輪最大 FOM 的格 +1（平手取先出現者）；FOM=0xFFFFFFFF 視為 0 不會贏
- **FOM = 0xFFFFFFFF 視為 0**：僅圖表統計端（MIN/AVG/MAX、Win Count），CSV 保留原值
- **FEC / Recovery**：FEC 計數 0xFFFFFFFF；Recovery 累加非零值（legacy 取 low 欄、hstdev 取 Dev 側 0x15C6；log 未量測的 cycle 在圖表顯示空格）

### 6. 其他
- `EQTRChart.bat` 雙擊執行（指定 `D:\hermes-agent\venv` 的 python）
- 大 log 逐行掃描，不需整檔載入記憶體

## 未來功能（待辦）
- [ ] 支援舊 SDK 十進位格式 `RX lane0 FOM = 54`（PF015_2123/2124）
- [ ] 多輪 sweep 的 cycle 統計強化（跨檔合併、輪次標籤）
- [ ] 圖表匯出 PNG/Excel
- [ ] FEC 0xFFFFFFFF 出現次數獨立統計表
- [ ] GUI 預覽圖表（產出後自動開瀏覽器）
- [ ] hstdev 格式的獨立驗證腳本（verify_eqtr_pipeline.py 目前僅支援 legacy）

## 更新紀錄
- 2026-12-07: hstdev 格式支援、12 表圖表、FOM 無效值圖表端轉 0、圖表對齊
- 2026-11-17: 單檔合併（parse+chart）、PF 命名、數據驗證腳本
- 2026-11-16: 初版（雙檔：parse_eqtr_lane.py + eqtr_fom_chart.py）
