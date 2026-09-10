# Testnet 委託實驗層（尚未線上驗證）

`execution_lab` 是獨立、需人員監督的單計畫實驗程式，不是已完成的自動交易服務。只支援固定 Binance Demo REST 網址，沒有正式交易網址選項；預設禁止交易所寫入。已接上與 paper 共用的突破回踩策略純函式；未接舊 V1/V2 scanner 或 AI，也沒有改動正式排程與 shadow 安全鎖。

目前只完成離線故障注入測試。沒有在此工作環境讀取 API key、簽名連線、發送 testnet 訂單、部署 VM 或啟用實盤。不能把測試通過說成帳號已可交給它無人值守。

## 已實作的流程

1. 開始前讀取 demo 帳戶、模式、掛單、條件單、行情及交易規則。要求帳戶空白、單向持倉、單資產模式；拒絕接管手動倉位。
2. 一個 SQLite 帳本終身只接受一個交易計畫。限價進場有效期最多15分鐘；首次觀察到部分成交，先送交易所端 `STOP_MARKET`、`closePosition=true`、`MARK_PRICE`，查單核對保護條件，再取消未成交入場量。
3. 每個新增委託的穩定 client ID 與完整參數先提交 SQLite，才發送 POST。逾時、崩潰或暫時查不到，一律保留不確定狀態，之後查原 ID，不自動重新 POST。同一 ID 不能當成交易所永久去重保證。
4. 止損拒絕或無法確認時，嘗試先確認入場已終止、重新核對持倉，再用 `reduceOnly` 市價退出已核對的數量。這是嘗試退出，不保證網路失效或交易所拒單時能平倉。
5. 止損確認及入場剩餘量取消後，再掛 `TAKE_PROFIT_MARKET`、`closePosition=true` 的交易所端 TP。兩筆條件單是獨立委託，不是交易所原子 OCO；平倉後確認並清除剩餘保護單。前景輪詢保留 reduce-only 市價退出備援；TP 無法確認也進入退出流程。帳戶仍有掛單或部位，不標示 DONE。
6. 啟動沿用帳本先對帳；若程式版本或 API key 指紋不同，拒絕自動沿用。HALTED 不會恢復新增入場，只能繼續核對／退出／清理。
7. 普通進出場委託的 REST 累積成交量會轉為持久化增量觀測；重複回應不重複記錄，數量倒退則停止核對。這不是逐筆 trade ID 帳務資料，也不含條件單子委託的完整成交明細或費用。
8. HALTED 在同一 SQLite transaction 中寫入本地 CRITICAL 警報，按計畫與原因去重。另有需明確啟用的獨立 HTTPS webhook 發送程序；本次未啟用外部訊息發送。

## 策略自動接線

`strategy-watch` 從固定 demo 端點讀行情，使用已收線1H突破回踩策略；不把 Binance 正式行情默默拿去 demo 下單。完整 market 輸入、策略設定、狀態與原始訊號均保存。此接線是研究假設，不是已證明有優勢的所長模式。

- 一個實驗只看一個 symbol、只接收一個交易計畫；已開始或完成都不再新增下一單。
- 要求報價／觀測距本機時間不超過10秒、價差不超過10bps。歷史重播資料不可直接驅動 demo 下單。
- 訊號 ID 由 setup ID、確認收線與策略版本產生。有效期是確認收線後15分鐘，晚讀到資料不延長；現價距預定入場超過1 ATR也拒絕。
- 以最新 demo 淨值／可用餘額定量，採0.49%預估止損預算、19.9%淨值名目及79%可用餘額作向下取整前上限，保留小量精度餘裕。委託層再用原0.5%／20%／80%硬上限檢查。
- 價格按tick調整；進場不向更積極方向取整、止損向外、目標向內。數量使用 LIMIT與MARKET數量步進的共同倍數向下取整；最低金額未達即拒絕，不加大倉位。取整後扣假設成本的reward/risk需大於1。
- 訊號及定量結果先保留，再進行委託層的新一輪空帳戶、預算及期限檢查。已保留但尚未送出的訊號若遇崩潰，重新啟動不自動重送，保留供查明。
- 進入委託管理後，每輪先做帳戶對帳，不再依賴策略行情擷取才能處理既有倉位。程式與共用策略／行情檔案皆纳入帳本版本指紋。

## 固定測試限制

- 單筆預估止損成本為數量 ×（入場與止損距離 + 入場價的0.2%）；不得超過當時淨值0.5%。這是測試預算，跳空可能超出。
- 名目金額不得超過淨值20%及可用餘額80%中的較低值。價格／數量須精確符合交易所步進與上下限，最低名目未達直接拒絕；不自動加大單量。
- 不調整槓桿或保證金模式，尚無清算、ADL或逐倉補保證金模型。名目上限不等於已驗證清算安全。
- 需專用 demo 帳戶、同一 API key、同一主機。檔案鎖按 API key 指紋隔離，不能防止其他主機、不同 key 或人工同時操作。REST 讀取不是原子快照，無法證明觀測間沒有人工交易。
- 不明持倉、數量不符、保護單欄位不符、部分止損成交導致庫存不同步，會 HALTED 並要求查明；不猜測倉位歸屬、不強行平掉不明部位。
- 取消結果不明不會無限重送。HALTED 可能仍有未完成委託和未受保護部位，需要人員立即檢查。本地警報不能替代手機推播或外部服務監控。
- 已加入可選 user WebSocket 接收與 HTTPS 警報介面，但尚未連線驗證。仍無持續服務監控、跨主機租約、歷史成交／手續費／funding帳務對帳、每日跨計畫虧損限制、長期持倉逾時退出或實盤能力。

## 離線驗證（Linux／macOS，Python 3.10+）

```bash
python -m unittest discover -s qa_trading -v
python -m execution_lab --help
```

核心及測試只使用標準函式庫；主機鎖依賴 POSIX `fcntl`，不支援原生 Windows。測試中的行情、帳戶及成交均為合成資料，不能當績效證明。

可選的真實 WebSocket 連線另外需要 `execution_lab/requirements-stream.txt` 中固定版本 `websockets==16.0`；未使用串流時不匯入該套件。離線故障測試注入假連線，不需要這個依賴。

新增整合測試實際跑 `strategy-watch` CLI（替換網路及時鐘），從突破、重啟、回踩訊號、下單、成交、SL/TP到平倉清理；另覆蓋TP逾時不重送、離線TP成交後重啟清理SL、歷史訊號拒絕、共同步進、累積成交倒退及警報去重。

## 受監督 testnet 操作介面

以下命令是供後續明確啟用 testnet 實驗使用的操作說明，本次未執行。只接受環境變數 `BINANCE_DEMO_API_KEY` 與 `BINANCE_DEMO_API_SECRET`，不讀取正式 key 名稱。不要把任何 key 放入對話、JSON 計畫或 repo。

只讀檢查（需 demo key；不建立帳本、不發送交易）：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db preflight
```

`preflight` 只呈現觀測資料，成功不代表交易 readiness 檢查全數通過。以下 `run` 才執行計畫風險、交易規則、空帳戶等檢查。

自動等待 demo 策略訊號並管理一筆實驗（明確允許 demo 訂單；本次未線上執行）：

```bash
python -m execution_lab --db ./paper-state/strategy-demo.db --enable-testnet-orders strategy-watch --symbol BTCUSDT
```

可用相同命令重開未完成實驗。若訊號僅保留而未提交，程序會停止要求查明，不自動重送。這不是全市場、連續多單的無人值守服務。

計畫 JSON 欄位：`symbol`、`side`（BUY/SELL）、`quantity`、`entry`、`stop`、`target`（四個數值使用字串）、`expires_ms`（UTC 毫秒整數）。價格、數量及有效期必須依實際 demo 行情建立；不提供可能被誤執行的固定價格計畫。

```bash
python -m execution_lab --db ./paper-state/demo-execution.db --enable-testnet-orders run --plan demo-plan.json
```

這條命令會發送 demo 委託。執行者必須同時監看 demo 帳戶；初次進場成交到止損確認有 REST 延遲窗口，不保證立即保護。Ctrl+C 只停止輪詢，不會自動取消或平倉；已確認的交易所端SL/TP可繼續存在，但備援退出與剩餘條件單清理停止。

重新開啟同一實驗，不重新傳入計畫：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db --enable-testnet-orders run
```

本地狀態（不需要 key、無網路）：

```bash
python -m execution_lab --db ./paper-state/demo-execution.db status
python -m execution_lab --db ./paper-state/demo-execution.db alerts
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
- [User Data Streams](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/user-data-streams) 與 [listenKey端點](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/user-data-streams)：連線、續期及事件種類。

文件核對與 mock 測試不能取代真實 demo API 的端到端驗證。下一個上線門檻是受監督整合測試及未完成故障恢復能力，並非把網址換成正式環境。

## 可選成交串流（新增，尚未線上驗證）

```bash
python -m pip install -r execution_lab/requirements-stream.txt
python -m execution_lab --db ./paper-state/strategy-stream.db --enable-testnet-orders strategy-watch --symbol BTCUSDT --user-stream
```

以上命令會建立 demo listenKey 並可能發送 demo 委託，僅供受監督實測使用，本次未執行。也可在 `run` 後加 `--user-stream` 管理手動指定的單計畫。

- 固定 `wss://demo-fstream.binance.com/private/ws/<listenKey>`。demo host 來自官方 testnet 說明；`/private/ws/` 路徑由官方 user-stream 連線規則套用。這個組合仍須真實 demo 握手驗證，不能以文件推導代替實測。
- API key 只用於 demo REST listenKey申請／續期；不放入WebSocket headers。listenKey不保存DB、不輸出例外或除錯紀錄。每30分鐘續期，23小時後主動停止要求重新連線核對；不盲目無限重連。
- 開始／重新連線先標記未同步、確認心跳、接收已排隊事件，再REST對帳。已啟用串流的帳本不能透過不加旗標、或過期心跳繞過新增入場檢查。關閉時標記未同步。
- 收到事件先落盤；同事件雜湊去重，普通成交以symbol/orderId/tradeId再去重。相同trade ID但成交價格／數量不一致會HALTED。WebSocket證據不直接更動REST累積成交數量、現金或持倉，因此不能把兩者相加當成總成交。
- 事件觸發對帳，並以最多5秒輪詢間隔補查；不是已完成的低延遲事件驅動撮合架構。REST呼叫或網路延遲仍會延後保護。
- 不明client ID、保證金警告、設定變動或條件單觸發拒絕會HALTED。條件單子委託client ID尚未完整映射，可能需要人員核對，不會自動認領不明倉位。
- 心跳失敗、到期、訊息格式錯誤或積壓過多會停止新增曝險並留下警報；不假設交易所已平倉。重新執行需重新連線及REST核對，既有HALTED不會恢復開倉。
- 每個單計畫最多保存10000個串流事件，達上限停止；尚無長期事件歸檔服務。只保留核對需要的事件欄位，不宣稱完整交易所財務帳務。

## 外部警報發送介面（預設鎖定）

把你指定的 HTTPS 接收網址設定為執行環境的 `DEMO_ALERT_WEBHOOK`，不要貼在對話或提交到repo。以下命令是獨立程序，只嘗試發送一筆到期警報，不讀交易所key、不發送交易：

```bash
python -m execution_lab --db ./paper-state/strategy-stream.db notify --enable-alert-delivery
```

本次未執行此命令，也沒有替你指定收件人或接收服務。未提供旗標，甚至不建立發送器。這是通用webhook介面，不是已接通LINE／Telegram或已部署的推播服務。

- payload只有穩定警報ID、严重程度、原因代碼、demo標記及需要人員檢查的旗標，不發送餘額、部位或API key。
- HTTPS、5秒逾時、禁止重新導向；DB只記目的地雜湊，不保存原始webhook網址。
- SQLite先領取工作、提交後才HTTP發送，期間不持有交易程序鎖或DB transaction。失敗最少60秒後可重試，指數延長、最多5次；沒有緊密重試迴圈。
- HTTP逾時可能代表對方已收到；採至少一次投遞語意，接收端必須依payload `id`／`Idempotency-Key`去重。不保證恰好一次、不保證必達。發送程序崩潰的IN_FLIGHT紀錄等租約到期後才可再次領取。
- 傳送回覆2xx記為DELIVERED，只證明HTTP接收成功，不代表手機已顯示。沒有自動排程啟動這個程序，未有人員監控的本地警報仍可能無人處理。
