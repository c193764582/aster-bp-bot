# ETH-BP 合約對沖交易機器人 1.0 版
首先感謝Dazmon老師分享開源腳本,這是我加入一些想法優化的
Dazmon老師倉庫 https://github.com/Dazmon00

這是一個自動化的合約對沖交易機器人，在 **Backpack 交易所** 和 **Aster 交易所** 之間執行 ETH 永續合約的對沖策略，並自動管理資金費率時間。

**注意**：這是 1.0 版，專注於基礎對沖邏輯。

## 📋 功能概述

- **合約對沖**：Backpack 永續合約 vs Aster 永續合約
- **智能訂單監控**：持續檢查訂單狀態，自動重新掛單未成交訂單
- **資金費率管理**：自動檢測資金費率結算時間，避免結算前後交易
- **錯誤處理**：完善的錯誤處理與重試機制
- **隨機化參數**：支援交易數量、持倉時間、開倉頻率隨機化，模擬真人行為以防女巫攻擊

## 🚀 快速入門

### 第一步：環境準備
```bash
# 1. 克隆項目
git clone <repository-url>
cd eth-bp-bot

# 2. 創建虛擬環境
python -m venv .venv

# 3. 啟動虛擬環境
# Windows:
.venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate

# 4. 安裝依賴
pip install -r requirements.txt
```

### 第二步：獲取 API 密鑰

#### Backpack 交易所 API
1. 訪問 [Backpack Exchange](https://backpack.exchange)
2. 註冊/登錄帳戶
3. 進入 **Settings** → **API Keys**
4. 點擊 **Create New Key**
5. 設置權限：**Trading**（必須）
6. 複製 **Public Key** 和 **Secret Key**（base64 格式）

#### Aster 交易所 API
1. 訪問 [Aster Exchange](https://asterdex.com)
2. 註冊/登錄帳戶
3. 進入 **API Management**
4. 點擊 **Create API Key**
5. 設置權限：**Futures Trading**（合約交易，必須）
6. 複製 **API Key** 和 **Secret Key**

### 第三步：配置機器人

#### 合約對沖配置
```bash
# 複製配置文件
cp config/hedge_futures_eth.example.yaml config/hedge_futures_eth.yaml

# 編輯配置文件
notepad config/hedge_futures_eth.yaml  # Windows
nano config/hedge_futures_eth.yaml     # Mac/Linux
```

**合約對沖配置文件範例：**
```yaml
bp:
  api_public_key_b64: ""   # Backpack 公鑰（base64 編碼）
  api_secret_key_b64: ""   # Backpack 私鑰（base64 編碼）
  base_url: "https://api.backpack.exchange"   # Backpack API 網址
  symbol: "ETH_USDC_PERP"                     # ETH 永續合約交易對
  window: 5000                                # API 時間窗（毫秒）
  debug: false                                # 是否開啟 debug 模式

aster:
  api_key: ""   # Aster 公鑰
  api_secret: "" # Aster 私鑰
  base_url: "https://fapi.asterdex.com"       # Aster 合約 API 網址
  symbol: "ETHUSDT"                           # ETH 永續合約交易對
  recv_window: 5000                           # API 時間窗（毫秒）
  debug: false                                # 是否開啟 debug 模式

trade:
  # 交易數量（支援隨機化，ETH 精度 2 位）
  quantity: "0.31"                          # 預設數量（約 $1200 @ $4000）
  quantity_min: "0.25"                      # 最小數量（約 $1000）
  quantity_max: "0.37"                      # 最大數量（約 $1500）
  quantity_increment: "0.01"                # 數量步進（向下取整到 0.01）

  # 持倉時間（兩腿間隔，模擬真人隨機性）
  between_legs_sleep: 120                   # 預設持倉時間（秒）
  hold_time_min: 120                        # 最小持倉時間（秒）
  hold_time_max: 240                        # 最大持倉時間（秒）
  jitter_seconds: 30                        # 隨機抖動（秒）

  # 開倉頻率（每輪循環間隔）
  cycle_sleep: 190                          # 預設循環間隔（秒）
  cycle_sleep_min: 100                      # 最小循環間隔（秒）
  cycle_sleep_max: 240                      # 最大循環間隔（秒）

  # 交易與風控參數
  offset_percent: 0.012                     # 掛單價格偏移（0.012%）
  first_wait_seconds: 5                     # 每輪循環初始等待（秒）
  stop_before_funding_minutes: 5            # 資金費率結算前停止（分鐘）
  max_slippage_percent: 0.5                 # 最大滑點百分比（0.5%）
  leverage_recommended: 3                   # 建議 Backpack 槓桿（逐倉模式，手動設置）
```

### 第四步：運行機器人

#### 合約對沖
```bash
# 運行合約對沖策略
python scripts/hedge_bp_futures_loop.py config/hedge_futures_eth.yaml
```

#### 為什麼選擇合約對沖？
- **資金費率收益**：每 8 小時結算一次，額外收益來源
- **高流動性**：合約市場流動性高，滑點低
- **精確對沖**：合約可精確控制倉位
- **低交易成本**：合約交易手續費通常低於現貨
- **槓桿支持**：可使用槓桿放大收益（需謹慎）

## 📊 策略說明

### 合約對沖策略工作原理
1. **第一腿**：Backpack 隨機選擇做空/做多 ETH（+/-0.012%） → Aster 合約做相反方向對沖
2. **等待**：持倉 120~240 秒（可配置）
3. **第二腿**：Backpack 做相反方向（做多/做空 ETH） → Aster 合約對沖
4. **循環**：等待 100~240 秒後重複

- **隨機方向**：每輪隨機選擇做空/做多（`leg1_is_short = random.choice([True, False])`），模擬真人行為。
- **隨機化參數**：數量（0.25~0.37 ETH）、持倉時間（120~240 秒）、循環間隔（100~240 秒）隨機化，防女巫攻擊。

### 資金費率管理
- **結算時間**：每 8 小時一次（UTC 00:00、08:00、16:00）
- **自動停止**：資金費率結算前 5 分鐘停止交易
- **收益計算**：資金費率為正時，多方支付空方；為負時，空方支付多方

### 運行範例
```bash
python scripts/hedge_bp_futures_loop.py config/hedge_futures_eth.yaml
```

### 日誌範例
```
[Cycle 1] 開始新一輪對沖策略
[Cycle 1] 距離資金費率時間 16:00 UTC 還有 120 分鐘

[Leg1] BP 限價做空價: 4018.5 (基於最新價 4017.72)，symbol=ETH_USDC_PERP
[Leg1] BP 做空下單回執: [{'orderId': '10721727283', 'status': 'New', ...}]
[Leg1] 開始監控 BP 做空訂單 10721727283，將持續監控直到成交...
[Leg1] BP 做空訂單 10721727283 已成交！總耗時 3 秒，狀態: FILLED
[Leg1] BP 做空已成交，Aster 合約市價買入對沖...
[Leg1] Aster 合約市價買入回執: {'orderId': 12345, 'status': 'FILLED', ...}

休眠 120 秒...

[Leg2] BP 限價做多價: 4016.6 (基於最新價 4017.42)，symbol=ETH_USDC_PERP
[Leg2] BP 做多下單回執: [{'orderId': '10721263661', 'status': 'New', ...}]
[Leg2] 開始監控 BP 做多訂單 10721263661，將持續監控直到成交...
[Leg2] BP 做多訂單 10721263661 已成交！總耗時 2 秒，狀態: FILLED
[Leg2] BP 做多已成交，Aster 合約市價賣出對沖...
[Leg2] Aster 合約市價賣出回執: {'orderId': 12346, 'status': 'FILLED', ...}

[Cycle 1] 完成，等待 190 秒後開始下一輪...
```

## 📈 配置參數說明

| 參數                        | 描述                      | 預設值                | 說明                              |
|-----------------------------|---------------------------|-----------------------|-----------------------------------|
| `api_public_key_b64`        | Backpack 公鑰 (base64)    | ""                    | API 認證                         |
| `api_secret_key_b64`        | Backpack 私鑰 (base64)    | ""                    | API 認證                         |
| `api_key`                   | Aster 公鑰                | ""                    | API 認證                         |
| `api_secret`                | Aster 私鑰                | ""                    | API 認證                         |
| `symbol`                    | 交易對                    | "ETH_USDC_PERP" / "ETHUSDT" | ETH 永續合約            |
| `quantity`                  | 預設交易數量              | "0.31"                | 後備值，約 $1200                |
| `quantity_min`              | 最小交易數量              | "0.25"                | 隨機下限，約 $1000              |
| `quantity_max`              | 最大交易數量              | "0.37"                | 隨機上限，約 $1500              |
| `quantity_increment`        | 數量步進                  | "0.01"                | 向下取整到 0.01                 |
| `hold_time_min`             | 最小持倉時間              | 120 秒                | 隨機下限                        |
| `hold_time_max`             | 最大持倉時間              | 240 秒                | 隨機上限                        |
| `cycle_sleep_min`           | 最小循環間隔              | 100 秒                | 隨機下限                        |
| `cycle_sleep_max`           | 最大循環間隔              | 240 秒                | 隨機上限                        |
| `offset_percent`            | 價格偏移百分比            | 0.012                 | 掛單偏移 0.012%                 |
| `first_wait_seconds`        | 初始等待時間              | 5 秒                  | 每輪循環開始等待                |
| `stop_before_funding_minutes` | 資金費率前停止時間       | 5 分鐘                | 避免結算風險                    |
| `max_slippage_percent`      | 最大滑點百分比            | 0.5                   | 風險控制                        |
| `leverage_recommended`      | 建議槓桿倍數             | 3                     | 逐倉模式，手動設置              |

## 🔧 常見問題排除

### 問題 1：API 密鑰錯誤
```
HTTP 401: Unauthorized
```
**解決方案**：
1. 檢查 API 密鑰是否正確複製
2. 確認 API 權限包含「Futures Trading」
3. 檢查 API 密鑰是否過期

### 問題 2：訂單查詢 404 錯誤
```
HTTP 404: RESOURCE_NOT_FOUND
```
**說明**：這是正常現象，訂單可能已成交，機器人會自動處理。

### 問題 3：網絡連接問題
```
requests.exceptions.ConnectionError
```
**解決方案**：
1. 檢查網絡連接
2. 確認防火牆設置
3. 嘗試使用 VPN

### 問題 4：交易對不存在
```
無法獲取最新價格
```
**解決方案**：
1. 檢查交易對符號（`ETH_USDC_PERP` / `ETHUSDT`）是否正確
2. 確認交易對在交易所存在
3. 檢查 API 權限

## 📈 最佳實踐

### 1. 資金管理
- 建議使用總資金的 10~20% 進行對沖
- 確保兩個交易所帳戶有足夠餘額
- 定期檢查帳戶餘額

### 2. 風險控制
- 從小額（例如 0.1 ETH）開始測試
- 設置合理的價格偏移（`offset_percent`）
- 持續監控日誌與運行狀態

### 3. 參數調優
- 根據市場波動調整 `offset_percent`（例如高波動時降低到 0.01%）
- 根據流動性調整 `quantity_min/max`（例如低流動性時減少數量）
- 根據網絡狀況調整 `first_wait_seconds` 和 `cycle_sleep_min/max`

## 🛑 停止機器人

按 `Ctrl+C` 停止機器人運行。

## 🚀 合約對沖詳解

### 為什麼選擇合約對沖？
- **資金費率收益**：每 8 小時結算一次，額外收益來源
- **高流動性**：合約市場滑點低，成交快
- **精確控制**：可精確設置倉位大小
- **低成本**：合約交易手續費通常低於現貨
- **槓桿選擇**：支持槓桿放大收益（需謹慎）

### 合約對沖策略詳解

#### 第一腿：Backpack 做空/做多 + Aster 合約對沖
```
1. 獲取 Backpack 最新價格
2. 計算做空/做多價格（最新價 +/- 0.012%）
3. 在 Backpack 下限價單（做空/做多）
4. 監控訂單，10 秒未成交則重新掛單
5. 訂單成交後，立即在 Aster 合約下市價單（做多/做空）對沖
6. 檢查 Aster 訂單狀態，確保對沖成功
```

#### 第二腿：Backpack 相反方向 + Aster 合約對沖
```
1. 等待 120~240 秒（可配置）
2. 獲取 Backpack 最新價格
3. 計算做多/做空價格（最新價 +/- 0.012%）
4. 在 Backpack 下限價單（做多/做空）
5. 監控訂單，10 秒未成交則重新掛單
6. 訂單成交後，立即在 Aster 合約下市價單（做空/做多）對沖
7. 檢查 Aster 訂單狀態，確保對沖成功
```

### 資金費率管理
- **結算時間**：每 8 小時（UTC 00:00、08:00、16:00）
- **自動暫停**：結算前 5 分鐘停止交易，降低風險
- **收益計算**：正資金費率時，多方支付空方；負資金費率時，空方支付多方

## 📞 獲取幫助

如遇到問題：
1. 檢查日誌輸出（位於終端或日誌文件）
2. 啟用 `debug: true` 查看詳細日誌
3. 提交 GitHub Issue 或聯繫開發者

---

**⚠️ 風險提示**：加密貨幣交易存在風險，請謹慎操作，建議先以小額測試。合約交易風險較高，請確保充分了解合約交易機制。