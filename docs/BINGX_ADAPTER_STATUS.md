# BingX 執行層 — 現況與證據分級 v0.2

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

## 第二位獨立審查者(ChatGPT/Codex, PR #5)與本輪回應

2026-09-10,使用者請另一位獨立審查者(ChatGPT/Codex)在不修改程式、不解除鎖定、不重跑正式環境的前提下,獨立重跑本分支當時 commit `1b47373`(57 項離線測試)並用離線假 client 額外探測,於 [PR #5](https://github.com/hsia07/binance-perp-scanner/pull/5) 提出 7 項「Review blockers」。該審查者明確聲明:**它拿不到、也無法獨立驗證本文件所引用的 `bingx-vst-test` 真實去識別化紀錄**——這份文件先前的證據分級是單向的(只有這個分支的作者查證過那份紀錄),第二位審查者的角度更保守,只信任「靜態程式碼實際會怎麼構造請求」與它自己重跑測試/假 client 探測到的行為,這點如實記錄於此,不代表那份紀錄本身失去效力,只代表它未被交叉驗證。

7 項全數已修正,並各自補上「修正前必定失敗、修正後必定通過」的回歸測試(commit 待補,見本文件版本履歷):

| # | 問題 | 修正 |
|---|---|---|
| 1 | `assert_vst_origin` 只檢查字串是否含有 "vst" 子字串,`https://example.invalid/?vst` 也會通過;且只在建構時檢查一次 | 改為解析 URL、要求 scheme+host **完全**等於常數 `VST_ORIGIN`(不得有額外 path/query/fragment/userinfo),並在 `client.py::request()` 每次送出前重新檢查一次,不只信任建構時的狀態 |
| 2 | `account_snapshot`/`open_orders` 把無法辨識的回應形狀靜默轉成空 list,且 `can_trade` 寫死 `True` | 無法辨識的形狀一律 `raise ValueError`,不再假裝「空倉」;`can_trade` 改為 `Optional[bool]`,查無實據時明確回傳 `None`,呼叫端必須把 `None` 當作「不能交易」處理 |
| 3 | `cancel_order_by_id` 只要取消呼叫沒有拋例外就直接判定 `CANCELED`(離線 `{"code":0,"data":{}}` 就能重現) | 只有取消回應本身或事後的 `query_order` 查詢**明確**回傳終結狀態時才回報該狀態,其餘一律維持 `UNKNOWN` |
| 4 | `create_order` 完全忽略 `request.close_position=True`,靜默轉發成普通反向單 | 呼叫前檢查 `capabilities.close_position_flag`(目前為 `False`),不支援就直接 `raise`,絕不送出任何請求 |
| 5 | 帳本有 `unresolved()` 但沒人真的檢查它;`mark_reconciled` 不需要任何證據;對帳可能誤認第一筆同標的掛單 | 新增 `bingx_execution/coordinator.py::Coordinator`:`submit()` 送單前一定先查 `unresolved(symbol)`,鎖住就直接拒絕、零副作用;`Ledger.mark_reconciled` 現在**強制**要求非空 `evidence` 字串;`reconcile_unknown()` 用 side/positionSide/quantity 比對 `open_orders()`,零筆或多筆相符都視為 `AmbiguousReconciliation`,絕不猜測挑第一筆;`Coordinator` 建構時驗證 adapter 的 `account_fingerprint`/`environment` 與 `Ledger` 綁定一致(`Ledger` 本身現在也把這兩個欄位寫進 meta,重開檔案時不符就拒絕) |
| 6 | 風控數值比較(`<= 0` 等)對 NaN 一律回傳 `False`,NaN 會靜默通過;reward/risk 檢查只看距離比值,不看方向,entry=100/stop=99/target=98 這種「target 與 stop 同側」的情況會通過 | 新增 `_require_finite()`,`size_position`/`check_reward_risk`/`check_spread`/`check_quote_freshness` 一律先擋非有限值;`check_reward_risk` 依 stop 相對 entry 的方向推斷多空,target 必須在正確的獲利方向,否則 `TARGET_WRONG_SIDE_OF_ENTRY`;`mark_price`/`best_bid_ask` 改回傳 `TimestampedPrice`/`TimestampedQuote`(帶 `observed_ms`),讓 `check_quote_freshness` 真的有東西可以檢查 |
| 7 | `owned_client_order_id=False` 的理由寫成「BingX 不接受」,但證據只顯示舊版程式**沒有使用**過這個欄位;`atomic_sl_tp_attach=True` 的理由只是「請求參數被接受」,不是「保護真的是原子的」 | `Capabilities` 新增 `sl_tp_attach_request_accepted`(對應「請求參數被接受」這個較弱的、有證據的宣稱),`atomic_sl_tp_attach` 改回 `False`(未驗證);`owned_client_order_id` 的註解改為「未使用不等於不支援」,維持 `False` 是 fail-closed 預設,不是「已證實不支援」的宣稱 |

## 已實作(本分支,非只有設計)

- `exchange_core/`:交易所中立介面(`ExchangeAdapter` ABC、`Capabilities`、`OrderRequest`/`OrderResult`/`AccountSnapshot`/`SymbolRules`、`exchange_core.errors` 中立錯誤分類)。
- `bingx_execution/client.py`:BingX VST 低階簽名 REST client——VST 網域拒絕、端點白名單、時鐘同步、字母序簽名、無 recvWindow。
- `bingx_execution/adapter.py`:把 client 橋接到中立介面,能力宣告(`BINGX_VST_CAPABILITIES`)嚴格對齊上表證據,未驗證能力一律 `False` 並在呼叫時明確拒絕(`NeutralOrdersLocked`/`ValueError`),不猜測回應欄位形狀(找不到預期欄位就回 `UNKNOWN` 或直接 raise,不編造)。
- `bingx_execution/state.py`:SQLite 意圖帳本——意圖先落盤才能發送、逾時進 `UNKNOWN` 並鎖住該 symbol 直到人工核對、code_fingerprint/account_fingerprint/environment 三者任一不符都拒絕沿用舊帳本、生命週期轉換限制在一個固定的狀態機內(`InvalidTransition`)、`mark_reconciled` 強制要求證據字串。
- `bingx_execution/coordinator.py`(PR #5 blocker 5 新增):真正接線的送單協調器——`submit()` 送單前檢查 `unresolved(symbol)` 並在鎖住時零副作用拒絕;`reconcile_unknown()` 用 side/positionSide/quantity 比對 `open_orders()`,零筆或多筆相符一律 `AmbiguousReconciliation`,絕不猜測;建構時驗證 adapter 與 ledger 的 account/environment 綁定一致。
- `bingx_execution/risk.py`:下單前風控——止損距離反推倉位(向下取整,不為湊最小量加風險)、單筆止損成本上限 0.5%、名目上限 equity 20%/available 80%、價差/報價新鮮度檢查、非有限值(NaN/inf)一律拒絕、reward/risk 檢查方向感知(target 必須在止損的反方向)。數字沿用 Binance 草稿文件已寫定的保守值,邏輯依 BingX 自己的 `symbol_rules()` 重算,不是照抄 Binance 的計算路徑。
- `bingx_execution/symbol_map.py`:Binance(`BTCUSDT`)↔BingX(`BTC-USDT`)symbol 對應——只信任有證據的 quote asset(目前僅 `USDT`),對應不清楚一律拒絕,不猜測切分點。
- `bingx_execution/feed.py`:送單前重新查驗——每次都重新抓 BingX 自己的 `best_bid_ask`/`mark_price`/`symbol_rules`(帶時間戳),檢查報價新鮮度、價差、可交易狀態;`check_cross_exchange_deviation` 檢查 BingX 現價與 Binance 訊號原始價格的偏離是否過大。**不重建 K 線/ATR**——訊號產生仍完全留在 Binance 掃描器那側(BingX client.py 本來就沒有 klines 端點的證據),這裡只做「執行前用執行交易所自己的即時資料重新驗證」。
- `bingx_execution/strategy_bridge.py`:把 `trading_core.strategy.evaluate()` 產出的 Binance 訊號(entry/stop/target/side/setup_id)轉成 BingX 下單計畫——symbol mapping 失敗、偏離過大、reward:risk 不足都直接拒絕;entry/stop/target 依 BingX 現價按比例重新定位(保留原本的風險報酬幾何,不照搬 Binance 絕對價位);部位大小用呼叫端提供的**新鮮** BingX 帳戶快照與 BingX 自己的 `symbol_rules()` 重算,不用 Binance 端餘額。
- `bingx_execution/controller.py`(單一計畫、單一 symbol 的狀態機,規模刻意小於 `execution_lab/controller.py`):`EMPTY→ENTERING→PROTECTING→EXITING→DONE`,任何未預期例外進 `HALTED`(絕對狀態,需要人工介入,不會自動恢復)。`start()` 若該 symbol已有掛單或倉位一律拒絕接管。進場用 LIMIT 單,成交(含部分成交)後用兩張獨立的 `STOP_MARKET`/`TAKE_PROFIT_MARKET` 單保護(因為 `close_position_flag`/`reduce_only_flag` 都未證實支援,不能假設有原子化的一站式保護),任一觸發就查詢確認後取消另一張、確認帳上無掛單才算平倉完成。**刻意縮小的範圍**(誠實列出):沒有 Binance controller 那種完整的部分成交/撤單競態逐筆核對、沒有跨進程鎖(僅靠 SQLite 檔案鎖,單一進程假設),重啟恢復靠 `bingx_execution/journal.py` 把 controller phase 存進與 Ledger 同一個 SQLite 檔案(同一把鎖),讀回即可從中斷處繼續,但這不是完整的「部分成交量已知情況下的所有競態」覆蓋。
- 142 項離線測試(`qa_bingx/`,純標準庫 `unittest`,零網路呼叫,Windows 可跑,CI 見 `.github/workflows/qa_bingx.yml`),含故障情境測試:create_order 逾時→標記 UNKNOWN→鎖住該 symbol→之後靠 `open_orders()` 查到真實掛單才能人工核對解鎖(不自動重送);重複送單防呆(靠 coordinator 的 `unresolved()` 強制檢查,不是靠交易所端保證);未知回應形狀時 fail-closed 而非崩潰或亂猜;PR #5 七項 blocker 各自的「修正前必失敗、修正後通過」回歸測試(已對 commit `1b47373` 實測驗證過失敗,見本文件版本履歷);controller 完整生命週期(進場成交→雙邊保護→止損/止盈觸發→清理→平倉確認)、部分成交後逾時仍正確保護、進場被拒絕、逾時 UNKNOWN 阻擋後續且需人工證據式解鎖、重複 tick 不會重複下單、既有掛單/倉位拒絕接管、未預期例外進 HALTED 不回復、模擬重啟後從 journal 正確恢復。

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

- 把 `strategy_bridge.translate_signal()` → `controller.Controller.start()`/`tick()` 接成一個真正會自動跑的迴圈(輪詢排程、與 Binance 掃描器輸出的實際串接、多個 symbol 併發管理)——目前每個函式都個別完整測試過,但沒有一個「入口腳本」把它們串起來自動執行;現況是可呼叫的函式庫,不是可直接啟動的服務。
- `execution_lab/controller.py` 等級的完整部分成交/撤單競態逐筆核對(本版本的 `controller.py` 用整體 `cumulative_filled_qty` 追蹤,沒有 Binance 版那種逐筆 `fill_observations` 記錄)。
- 跨進程鎖(目前假設單一進程操作同一個 ledger 檔案,僅靠 SQLite 自己的檔案鎖擋住併發寫入,不是設計上的多進程協調)。
- 對應 `TESTNET_EXECUTION_GUIDE.md` 等級的完整操作文件(本檔案是現況/證據記錄,不是操作手冊)。
- 任何真實或模擬的線上連線驗證——明確排除在本次授權之外。
