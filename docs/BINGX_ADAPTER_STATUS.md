# BingX 執行層 — 現況與證據分級 v0.1

本文件描述 `exchange_core/` + `bingx_execution/` 這組新程式碼,是 [PR #4](https://github.com/hsia07/binance-perp-scanner/pull/4)(`codex/paper-trading-core`,Binance Demo 專用)之後,針對「實際交易所改為 BingX」這個更正而新開的分支 `codex/bingx-adapter-core`。**`codex/paper-trading-core` 本身完全未修改**,`trading_core/`(純模擬引擎,不接觸任何交易所)在本分支原樣保留、可直接重用。

## 與 PR #4 的關係

- `trading_core/` 不變,BingX 版之後若要接「行情+模擬撮合」可以直接重用,只需要一個 BingX 版的 `feed.py` 把 BingX 報價轉成 `trading_core.models.Market`。
- `execution_lab/`(Binance Demo 專用執行層)保留不動,作為對照與未來可能的雙交易所支援參考,**不從這裡衍生 BingX 版本**——本分支的 `bingx_execution/` 是依 BingX 實際規格獨立重寫的,不是改網址/改名字。

## 證據分級方法論(本文件與程式碼註解全程套用)

- **已驗證(官方文件)**:直接引用官方文件段落。
- **已驗證(真實程式碼+真實紀錄交叉核對)**:`bingx-vst-test/bingx-vst-client.js`(唯讀查證,已徵得授權)的簽名/端點邏輯,與同專案 `trade-log.jsonl` 裡真實、去識別化的請求結果交叉比對。這一層**不是官方文件**,但比純粹的第三方原始碼推測更強,因為有真實成交紀錄佐證。
- **交叉參考(第三方,僅供線索)**:ccxt 等社群維護程式碼,只在沒有更強證據時當作起點,且從未作為唯一依據寫死行為。
- **未驗證**:明確列出,對應能力預設關閉(`Capabilities` 全部欄位預設 `False`)。

## bingx-vst-client.js 查證結果(本輪新增,依使用者要求的證據分級)

| 檔案 | 實際路徑 | 大小 | 最後修改時間 | 版本控管 |
|---|---|---|---|---|
| `bingx-vst-client.js` | `bingx-vst-test/bingx-vst-client.js`(使用者本機,獨立專案) | 9295 bytes | 2026-07-04 11:01:50 +0800 | **無 git 版控**(該目錄未初始化 commit),僅有檔案系統時間戳可查 |

**靜態程式碼能證明的**(僅「如何構造請求」,不是「已成功下單」):VST 網域寫死拒絕(`assertVstBase`)、HMAC-SHA256、查詢字串依 key 字母序排序(程式碼註解明確說明這是「經驗證的必要條件」)、header 用 `X-BX-APIKEY`、不送 `recvWindow`(程式碼註解說官方簽名範例本身沒有這個欄位)、下單/查單/取消/持倉/保證金調整的端點路徑與參數形狀。

**真實去識別化紀錄能額外證明的**(`bingx-vst-test/trade-log.jsonl`,唯讀查證,涵蓋 2026-06-20T21:47 至 2026-06-23T15:11,772 行,不含任何 key/secret/簽名):

| 證據層級 | 發現 |
|---|---|
| 業務回應成功 | `order_result_code: 0` 出現 20 次 |
| 取得委託ID | `stop_order_id`/`tp_order_id` 欄位出現真實、格式一致的雪花式數字 ID(例:`2068753430981730304`) |
| 查到委託 | **本次查證的這份 log 沒有直接證據**——log 只記錄結果快照,沒有單獨的「查詢請求/回應」紀錄列 |
| 實際成交 | `order_status: "FILLED"` 19 次,附 `fill_avg_price`/`fill_qty`,且與 `requested_qty` 的精度差異(例:2644.104 → 2644.1)、以及一組進出場配對的 `realized_profit` 數字與價格價差反算完全吻合(0.8196 ≈ (0.01948-0.01917)×2644.1)——這種跨欄位數字一致性難以憑空捏造 |
| HTTP 成功 | **這份 log 沒有分開記錄原始 HTTP 狀態碼**,只有業務層代碼,無法獨立佐證這一層 |
| base URL 設定來源 | 追蹤到 `tg-tracker/copy-trader.js:147-149`——建構 `BingxVstClient` 時**完全沒有傳入 `baseUrl` 覆寫**,因此使用類別自己的預設值(即寫死的 VST 網域),且該類別本身還有 `assertVstBase()` 二次防呆。這是從程式碼推斷配置來源,**不是觀察到的真實執行環境**,如實保留為此推斷層級,不宣稱「已確認實際連線環境」。 |

**重要澄清**:這份 log 的時間範圍(2026-06-20~23)早於 `bingx-vst-client.js` 檔案本身最後修改時間(2026-07-04)——代表這份證據對應的是**當時較早版本**的程式行為,雖然簽名/端點核心邏輯與現在讀到的檔案一致(檔案內部註解顯示同一套端點從 2026-06-21 持續驗證到 2026-07-04),但不是「現在這個確切檔案版本」的直接執行證據。

## 已實作(本分支,非只有設計)

- `exchange_core/`:交易所中立介面(`ExchangeAdapter` ABC、`Capabilities`、`OrderRequest`/`OrderResult`/`AccountSnapshot`/`SymbolRules`、`exchange_core.errors` 中立錯誤分類)。
- `bingx_execution/client.py`:BingX VST 低階簽名 REST client——VST 網域拒絕、端點白名單、時鐘同步、字母序簽名、無 recvWindow。
- `bingx_execution/adapter.py`:把 client 橋接到中立介面,能力宣告(`BINGX_VST_CAPABILITIES`)嚴格對齊上表證據,未驗證能力一律 `False` 並在呼叫時明確拒絕(`NeutralOrdersLocked`/`ValueError`),不猜測回應欄位形狀(找不到預期欄位就回 `UNKNOWN` 或直接 raise,不編造)。
- `bingx_execution/state.py`:SQLite 意圖帳本——意圖先落盤才能發送、逾時進 `UNKNOWN` 並鎖住該 symbol 直到人工核對、code_fingerprint 不符拒絕沿用舊帳本。
- `bingx_execution/risk.py`:下單前風控——止損距離反推倉位(向下取整,不為湊最小量加風險)、單筆止損成本上限 0.5%、名目上限 equity 20%/available 80%、價差/報價新鮮度檢查。數字沿用 Binance 草稿文件已寫定的保守值,邏輯依 BingX 自己的 `symbol_rules()` 重算,不是照抄 Binance 的計算路徑。
- 57 項離線測試(`qa_bingx/`,純標準庫 `unittest`,零網路呼叫,Windows 可跑),含 3 個真正的故障情境測試:create_order 逾時→標記 UNKNOWN→鎖住該 symbol→之後靠 `open_orders()` 查到真實掛單才能人工核對解鎖(不自動重送);重複送單防呆(靠 ledger 的 `unresolved()` 檢查,不是靠交易所端保證);未知回應形狀時 fail-closed 而非崩潰或亂猜。

## 本輪修正的一個真實錯誤(過程揭露,不是事後包裝)

第一版 `client.py` 把 Binance 的 `newClientOrderId`/`origClientOrderId`(呼叫端自訂委託 ID)模式直接套用到 BingX 查單/取消/下單邏輯上——這正是使用者事先警告「不能照搬 Binance 語意」的那種錯誤。重新核對 `bingx-vst-client.js` 原始碼後發現:**真實程式碼查單/取消用的是交易所自己配發的數字 `orderId`,`placeOrder()` 從未設定任何呼叫端自訂 ID 欄位**。已修正 `client.py`/`adapter.py`,並補上明確標示「已修正」的回歸測試(`test_query_uses_orderid_not_client_id_field` 等)防止再犯。連帶架構影響:BingX 的「逾時無法憑自訂 ID 追蹤」比 Binance 草稿更嚴格,已反映在 `state.py` 的 `UNKNOWN` 鎖定設計裡。

## 未驗證 / 阻塞項目(明確列出,不含糊)

| 項目 | 狀態 |
|---|---|
| VST 是否真的可以 API 下單(不只是網頁) | **仍未達「官方文件確認」等級**——BingX 官方 API doc repo 上一則直接問這個問題的 issue 從未被官方回覆。但本輪的 `trade-log.jsonl` 交叉核對(業務成功碼+委託ID+成交價量+內部數字一致性)是獨立於官方文件的**強力間接證據**,足以支撐繼續離線工程,但還不到「已確認可安全連線驗證」的程度——這也是為什麼本輪完全沒有嘗試任何真實連線。 |
| 建立委託回應的精確 JSON 欄位形狀(`orderId` 在 `data.order.orderId` 還是 `data.orderId` 還是別處) | 未驗證,`adapter.py::_extract_order_id` 用防呆探測、找不到就回 `UNKNOWN`,不硬編一種形狀當作唯一正確答案 |
| 精確限流數字、`minQty`/`stepSize` 規則發現端點的精確回應格式 | 未驗證 |
| WebSocket / user data stream 機制 | 完全未嘗試 |
| `reduce_only`/`close_position` 在單向持倉模式下的行為 | 未驗證(現有證據只有 hedge mode) |
| 官方文件站(`bingx-api.github.io/docs`)直接讀取 | 受阻——該站是前端動態渲染,本工具鏈的網頁擷取工具讀不到實際內容;GitHub 上對應的官方 doc repo 已被清空僅留重導向 |

## 尚未開始(誠實列出,不是忘記)

- `execution_lab/controller.py` 等級的完整狀態機(reconciliation gate、SL/TP 掛單後的確認流程、部分成交/撤單競態的完整處理)——本輪只做到 `state.py` 的意圖帳本 + risk 檢查這一層,**尚未串成完整的下單→保護→平倉→清理流程**。
- BingX 版的 `feed.py`(串接 `trading_core.models.Market`)。
- 對應 `TESTNET_EXECUTION_GUIDE.md` 等級的完整操作文件(本檔案是現況/證據記錄,不是操作手冊)。
- 任何真實或模擬的線上連線驗證——明確排除在本次授權之外。
