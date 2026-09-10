# Testnet 委託實驗層（尚未線上驗證）

`execution_lab` 是獨立、需人員監督的單計畫實驗程式，不是已完成的自動交易服務。只支援固定 Binance Demo REST 網址，沒有正式交易網址選項；預設禁止交易所寫入。它沒有接上 scanner、paper 策略或 AI，也沒有改動正式排程與 shadow 安全鎖。

目前只完成離線故障注入測試。沒有在此工作環境讀取 API key、簽名連線、發送 testnet 訂單、部署 VM 或啟用實盤。不能把測試通過說成帳號已可交給它無人值守。

## 已實作的流程

1. 開始前讀取 demo 帳戶、模式、掛單、條件單、行情及交易規則。要求帳戶空白、單向持倉、單資產模式；拒絕接管手動倉位。
2. 一個 SQLite 帳本終身只接受一個交易計畫。限價進場有效期最多15分鐘；首次觀察到部分成交，先送交易所端 `STOP_MARKET`、`closePosition=true`、`MARK_PRICE`，查單核對保護條件，再取消未成交入場量。
3. 每個新增委託的穩定 client ID 與完整參數先提交 SQLite，才發送 POST。逾時、崩潰或暫時查不到，一律保留不確定狀態，之後查原 ID，不自動重新 POST。同一 ID 不能當成交易所永久去重保證。
4. 止損拒絕或無法確認時，嘗試先確認入場已終止、重新核對持倉，再用 `reduceOnly` 市價退出已核對的數量。這是嘗試退出，不保證網路失效或交易所拒單時能平倉。
5. 目標價由前景輪詢判斷，觸發 reduce-only 市價出場。這版沒有交易所端 TP 條件單。平倉後確認並清除本計畫的止損單；帳戶仍有掛單或部位，不標示 DONE。
6. 啟動沿用帳本先對帳；若程式版本或 API key 指紋不同，拒絕自動沿用。HALTED 不會恢復新增入場，只能繼續核對／退出／清理。

## 固定測試限制

- 單筆預估止損成本為數量 ×（入場與止損距離 + 入場價的0.2%）；不得超過當時淨值0.5%。這是測試預算，跳空可能超出。
- 名目金額不得超過淨值20%及可用餘額80%中的較低值。價格／數量須精確符合交易所步進與上下限，最低名目未達直接拒絕；不自動加大單量。
- 不調整槓桿或保證金模式，尚無清算、ADL或逐倉補保證金模型。名目上限不等於已驗證清算安全。
- 需專用 demo 帳戶、同一 API key、同一主機。檔案鎖按 API key 指紋隔離，不能防止其他主機、不同 key 或人工同時操作。REST 讀取不是原子快照，無法證明觀測間沒有人工交易。
- 不明持倉、數量不符、保護單欄位不符、部分止損成交導致庫存不同步，會 HALTED 並要求查明；不猜測倉位歸屬、不強行平掉不明部位。
- 取消結果不明不會無限重送。HALTED 可能仍有未完成委託和未受保護部位，需要人員立即檢查。程式尚未實作通知服務。
- 尚無成交 WebSocket、持續服務監控、跨主機租約、歷史成交／手續費／funding帳務對帳、每日跨計畫虧損限制、長期持倉逾時退出、策略自动接線或實盤能力。

## 離線驗證（Linux／macOS，Python 3.10+）

```bash
python -m unittest discover -s qa_trading -v
python -m execution_lab --help
```

核心及測試只使用標準函式庫；主機鎖依賴 POSIX `fcntl`，不支援原生 Windows。測試中的行情、帳戶及成交均為合成資料，不能當績效證明。

## 受監督 testnet 操作介面

以下命令是供後續明確啟用 testnet 實驗使用的操作說明，本次未執行。只接受環境變數 `BINANCE_DEMO_API_KEY` 與 `BINANCE_DEMO_API_SECRET`，不讀取正式 key 名稱。不要把任何 key 放入對話、JSON 計畫或 repo。

只讀檢查（需 demo key；不建立帳本、不發送交易）：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db preflight
```

`preflight` 只呈現觀測資料，成功不代表交易 readiness 檢查全數通過。以下 `run` 才執行計畫風險、交易規則、空帳戶等檢查。

計畫 JSON 欄位：`symbol`、`side`（BUY/SELL）、`quantity`、`entry`、`stop`、`target`（四個數值使用字串）、`expires_ms`（UTC 毫秒整數）。價格、數量及有效期必須依實際 demo 行情建立；不提供可能被誤執行的固定價格計畫。

```bash
python -m execution_lab --db ./paper-state/demo-execution.db --enable-testnet-orders run --plan demo-plan.json
```

這條命令會發送 demo 委託。執行者必須同時監看 demo 帳戶；初次進場成交到止損确认有 REST 延遲窗口，不保證立即保護。Ctrl+C 只停止輪詢，不會自動取消或平倉；已確認的交易所端止損可繼續存在，但程式端 TP 停止判斷。

重新開啟同一實驗，不重新傳入計畫：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db --enable-testnet-orders run
```

本地狀態（不需要 key、無網路）：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db status
```

HALTED 時先檢查原因、交易所部位與委託；確認連線／限流等問題解除後，才明確執行一次核對。該命令可能取消、加止損或退出本計畫的 demo 委託：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db --enable-testnet-orders reconcile
```

未完成的實驗不可刪 DB、换 key 或新建帳本重來。保留 SQLite WAL；停止程序後用 SQLite backup API 備份。版本變更後必須先處理尚未結束的 demo 實驗，再升級，尚未提供狀態遷移工具。

## API 核對來源（2026-09-10）

- [Binance 一般 API 規則](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info)：demo 網址、簽名及執行結果不明的處理。
- [帳戶端點](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/account)：V3 帳戶金額／部位與 `accountConfig` 的交易權限／模式分開讀取。
- [委託端點](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/trade)：普通委託與 algo 條件單分開提交、查詢及取消。

文件核對與 mock 測試不能取代真實 demo API 的端到端驗證。下一個上線門檻是受監督整合測試及未完成故障恢復能力，並非把網址換成正式環境。
