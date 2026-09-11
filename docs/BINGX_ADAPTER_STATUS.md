# BingX 執行層 — 現況與證據分級 v0.4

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

## 第二輪獨立審查(離線故障情境追加測試)與本輪回應

在 7 項 blocker 修完、142 項測試全過之後,獨立審查者對 commit `034e04c` 追加了離線故障情境測試,重現以下 6 類問題。全數已修正,方法論比照上一輪:**每項先確認在 `034e04c` 會失敗(還原程式碼實測驗證,不是憑空宣稱),修正後再確認通過**。

| # | 問題 | 修正 |
|---|---|---|
| 1 | 進場部分成交後 controller 仍停在 `ENTERING`,沒有止損單,要等到 `expires_ms` 到期才會保護;且完全沒有處理「保護單建立後進場繼續追加成交」與「為了調整保護單數量而撤單時,舊保護單剛好也成交」這兩種競態 | `controller.py::_tick_entering` 只要觀察到**任何**成交(哪怕是部分)就立刻轉進 `PROTECTING`,不等待完全成交或到期;`_tick_protecting`/`_poll_entry_while_protecting` 在進場尚未終結時持續輪詢,發現累計成交量增加就用新的世代編號(`stop_generation`/`target_generation`)撤舊單、建新單重新下正確數量的保護單;撤單若回報有成交量(`filled_qty>0`)一律記錄進 `*_race_filled_qty`,絕不靜默丟棄;撤單回應是 `UNKNOWN` 就整個阻擋,絕不盲目重下 |
| 2 | `DONE` 只要 `open_orders()` 查到空清單就會判定完成,從未真的檢查帳戶的實際持倉;若保護單部分成交後取消,帳上仍有剩餘曝險也可能被判定 `DONE` | 新增 `_finish_if_flat()` 作為**唯一**通往 `DONE` 的路徑:一定重新呼叫 `account_snapshot()` 檢查該 symbol 是否還有持倉列;持倉數量無法解析(缺欄位、格式錯誤)一律視為「未確認歸零」,不當作零,直接不進 `DONE`、留在原 phase 重試;連帶修正了一個真實遺漏——原本進場單若還沒到期/未終結就直接觸發出場,進場單本身從未被取消,導致 `open_orders()` 永遠非空、`DONE` 永遠到不了,現在 `_tick_exiting` 一開始就會先確認並取消尚未終結的進場單 |
| 3 | `HALTED` 正確阻擋新開倉,但完全沒有設計「既有曝險怎麼辦」——唯一看起來能做的事只有丟掉重來,不算真正的人工介入流程 | 新增 `Controller.resume_from_halt()`:重用**同一個** ledger/journal 檔案(絕不開新的);若該 symbol 還有未解決的意圖(`ledger.unresolved()` 非空)一律拒絕,要求先透過 `Coordinator.confirm_ownership()`/`confirm_no_order_was_created()` 或直接、有證據的 `ledger.mark_reconciled()` 解決;确認可恢復後,重新查詢進場單的實際成交量、依此決定該回到 `ENTERING` 還是 `PROTECTING`(不是盲目相信 halt 當下記的快照) |
| 4 | 止損送單逾時進 `UNKNOWN`、symbol 被鎖住,但同一個 tick 內止盈仍被嘗試送出,導致 journal 寫入了 `target_local_id`,ledger 卻沒有對應那筆意圖的紀錄;止損對帳完成後下一個 tick 因為讀不到止盈紀錄而崩潰進 `HALTED` | `_tick_protecting` 現在**依序**處理:止損必須完全解決(成功、或明確被 blocked)才會嘗試止盈,同一個 tick 內絕不會兩者都送;`_ensure_leg_sized()` 只有在 `ledger.get(new_local_id)` **確認該筆意圖真的存在**之後,才會把 local_id 寫進 journal——journal 因此再也不可能記著一個 ledger 沒有對應紀錄的 local_id |
| 5 | 匹配 `UNKNOWN` 意圖的外部委託時只比對 side/positionSide/quantity,一張價格完全不同的 LIMIT 單可能被誤認成 STOP_MARKET 單;即使唯一相符也會被 `reconcile_unknown()` 自動認領 | `coordinator.py` 拆成 `find_reconciliation_candidates()`(唯讀,額外排除 order type 與價格/觸發價不符的候選)與 `confirm_ownership()`/`confirm_no_order_was_created()`(**唯一**能把 `UNKNOWN` 轉成 `RECONCILED` 的方法,一定要呼叫端明確提供 `evidence`)——即使只剩一個候選,也不會自動認領,因為 BingX 沒有呼叫端可控的委託 ID(見 `client.py`),「唯一相符」永遠只是「沒被排除」,不是「證實是同一張」 |
| 6 | `unresolved()` 檢查與 `record_intent()` 是兩個分開的 SQL 陳述,不是原子操作;兩個行程可能都通過檢查、都送出真實委託,只鎖住一個 symbol 卻建立兩筆意圖 | 新增 `bingx_execution/lock.py::ExecutionLock`——用專屬資料表 + `BEGIN IMMEDIATE` 交易,靠 SQLite 自己的單一寫入者保證讓「檢查是否鎖住、然後佔用」變成跨連線/跨行程的單一原子操作;`Coordinator.submit()` 整個「查鎖→記錄意圖→送單→回填結果」流程都包在這把鎖裡;新增 `recover_stale_sent()` 處理「行程在 `mark_sent()` 之後、結果落盤之前崩潰」(包含「交易所其實已經成功建立委託,只是還沒來得及記下來」這種情況)——只有在鎖已釋放或逾時(`stale_after_ms`)才允許恢復,絕不搶一個還活著的行程 |

另外新增 `bingx_execution/preflight.py::validate_plan_before_submission()`,作為**真正送單入口**(`Controller.start()` 內部呼叫,不是只給呼叫端參考的輔助函式)強制驗證:方向與 SL/TP 幾何關係(重現過的錯誤案例——LONG 配上方止損/下方止盈,竟然還是產生了 BUY 單)、訊號是否已過期、依 `symbol_rules()` 做 tick/step/最小量/最小名目價值量化並**量化後重新驗證**方向與風險報酬比、帳戶權限與持倉模式(`can_trade`/`hedge_mode` 只要不是明確 `True` 一律拒絕,未驗證的能力不能當作允許交易)、帳戶快照本身的新鮮度。`bingx_execution/feed.py::fetch_execution_snapshot()` 也修正了一個真實的時間錯誤:舊版在送出三個網路請求**之前**就先讀了 `now_ms`,任何網路延遲都會讓「回應時間戳」比這個提前讀到的「現在」還晚,导致每次呼叫都會誤報 `QUOTE_FROM_THE_FUTURE`——現在改成注入 `clock` callable,在三個請求都收到回應之後才讀一次。

## 第三輪獨立審查(行為層級故障情境測試)與本輪回應

基準 commit `e01ef71`(206/206 測試全過)。獨立審查追加離線故障情境,重現以下 6 類問題,方法論不變:**每項先確認在 `e01ef71` 會失敗,修正後再確認通過**(`test_lock.py` 因為引用了新增的 `LockLost`,整個模組在還原後連 import 都失敗——這是比單一斷言失敗更強的失敗證據)。

| # | 問題 | 修正 |
|---|---|---|
| 1 | 換單補單數量只用進場累計成交量,沒扣掉撤舊單期間的成交量;重現案例:進場 0.02→保護;累計到 0.05→觸發換單;撤銷舊止損時成交 0.005;剩餘曝險應為 0.045,但新單仍送 0.05 | `controller.py::_remaining_exposure()` 從累計成交量扣掉**所有世代、兩條腿**已記錄的 `*_race_filled_qty`;`_ensure_leg_sized()` 在**同一次**撤單發現新的競態成交時,立刻用扣除後的數量送出補單(不是等下一個 tick 才反映);`_tick_protecting` 在處理完止損腿後**重新計算**剩餘曝險才處理止盈腿,避免止盈補單仍沿用止損處理前的舊數字;新增 `*_protection_gap_since_ms` 欄位,撤單到補單成功之間的空窗期可從 journal 直接觀察,不是假設瞬間完成 |
| 2 | `EXITING` 可能永久卡住:止盈部分成交 0.02 後交易所直接把剩餘部分設為 `CANCELED`(不是繼續嘗試成交),兩條腿都變終結狀態且掛單為零,但帳上還有 0.03 真實曝險,原本的邏輯只會不斷發現「還沒歸零」卻永遠不採取行動 | `_tick_exiting` 現在在確認掛單清空後,若帳戶快照仍有確認的剩餘曝險,會主動送出一張 `MARKET` 清倉單(數量取自帳戶快照本身,不是自己的成交簿記),直到那張單成交才進 `DONE`;剩餘量低於 `min_qty` 時無法建構合法平倉單,視為需要人工介入而直接 `HALTED`;新增 `Controller.halted_diagnostics()`——唯讀、隨時可呼叫(含 `HALTED` 期間),回報未解決意圖、確認中的剩餘曝險、掛單數、各腿的 ledger 狀態,不需要先 `resume_from_halt()` 才能觀察 |
| 3 | (延續上一輪)`resume_from_halt()` 維持不變,但現在有 `halted_diagnostics()` 補足「持續監控」這一塊 | 見上 |
| 4 | 送單鎖只包住 `Coordinator.submit()`,沒包住 `Controller.start()`/`tick()`/`resume_from_halt()` 的完整流程;重現案例:兩個 controller 開兩個 ledger 連線,第一個通過 `EMPTY`/既有掛單檢查後,在 preflight 查帳戶期間讓第二個插入完成,結果兩張進場單都 `ACKED`,journal(單列)卻只留得住其中一個 | `Controller` 現在共用其 `Coordinator` 的**同一個** `ExecutionLock` 實例(`Coordinator.lock` 屬性);`start()`/`tick()`/`resume_from_halt()` 各自把整個方法包在 `with self._lock.held():` 裡,並在**取得鎖之後**才重新讀 journal 狀態;鎖改為可重入(reentrant,見下),讓 `Controller` 持鎖期間內部呼叫 `Coordinator.submit()` 不會死鎖 |
| 5 | 鎖逾時可能被「還活著只是慢」的持有者之外的人接管,但原本的持有者不會發現自己已經失去所有權;重現案例:連線 A 在 clock=1000 取得鎖不釋放;連線 B 在 clock=32000 取得(逾時接手);A 的 `held_by_this_instance` 竟然還是 `True` | `ExecutionLock` 改為可重入(用深度計數器,只有最外層的 `release()` 才真的刪除列);`held_by_this_instance` 改成每次都直接查資料庫目前的持有者,不再只看記憶體裡的旗標;重入 `acquire()` 與 `heartbeat()` 都會重新核對資料庫目前的持有者是不是自己,不是就丟出新例外 `LockLost` 並清空本地狀態——這是 fencing token 模式的簡化版:逾時接管本身沒有問題,問題是原持有者要能夠發現接管已經發生 |
| 6 | `_position_amount()` 用裸 try/except 解析持倉量,但 Python 的 `float("nan")` 不會拋例外,导致字面上的 `"NaN"` 被「成功解析」;而後續 `abs(amount) > 容差` 的比較對 NaN 一律回傳 `False`,所以 NaN 被靜默當成「沒有曝險」;另外容差原本是寫死的 `1e-9`,與合約實際精度無關 | `_position_amount()` 明確呼叫 `math.isfinite()`,非有限值一律回傳 `None`(視為「無法確認歸零」);歸零容差改用 `start()` 時存進 journal 的 `step_size`(來自 `symbol_rules()`)算出,不再是寫死常數;持倉列比對加入 `position_side` 過濾(hedge mode 下 LONG/SHORT 是獨立記錄,不相關的一側不該擋住或混淆這個計畫的曝險判斷);`adapter.py::account_snapshot()` 也對持倉列的 `symbol` 欄位做格式驗證(重用 `client.valid_symbol()`),不只檢查欄位存在 |

另外新增送單前的資金/風險上限強制檢查(`preflight.py`):重現案例是 `equity=1`、`available=1`,一個方向完全合法的計畫配上 `quantity=1000`、`entry=100`(名目價值 $100,000)先前完全沒被擋下。現在重用 `risk.py` 既有的 `MAX_NOTIONAL_FRACTION_OF_EQUITY`(20%)、`MAX_NOTIONAL_FRACTION_OF_AVAILABLE`(80%)、`MAX_ESTIMATED_STOP_COST_FRACTION`(0.5%)三個上限,在量化後的數量/價格上重新驗證,任一超過就拒絕;也新增檢查 `capabilities.isolated_margin` 必須是 `True` 才放行——目前沒有任何已驗證欄位能檢查個別 symbol 的槓桿設定,`isolated_margin` 是唯一有證據的保證金模式旗標,不成立就直接拒絕而不是預設 1x/isolated 語意成立。

**明確保留的限制**:真實 adapter(`BingXVstAdapter`)目前 `can_trade`/`hedge_mode` 仍回傳 `None`(從未在真實回應中驗證過這兩個欄位),`preflight` 因此會拒絕任何送單——這是刻意保留的行為,不是待修的 bug。新增測試 `TestRealAdapterUnverifiedCapabilitiesStillBlockPreflight` 直接跑過真實 `BingXVstAdapter`(僅假離線 client,零網路)證明這個拒絕來自正式程式碼路徑,不是只有測試替身才會擋。

新增測試涵蓋:真正的 OS 子行程互斥/搶鎖/逾時接管(`test_lock.py::TestRealMultiProcess`,用 `subprocess.run` 開真正獨立的 Python 行程,不只是同行程多連線)、真正的執行緒級 `Controller` 競爭(`test_controller.py::TestControllerLockCoversFullSequence`,用背景執行緒真的讓兩個 `start()` 呼叫交錯)、資料庫真正關閉重開的崩潰恢復、`Coordinator.submit()` 兩個持久化邊界(送出網路請求前、交易所已回應但結果還沒落盤)的真子行程崩潰注入(`os._exit()`,略過所有 Python 層清理,模擬真正的行程被殺)、LONG/SHORT 分開追蹤的模擬交易所(拒絕模擬未驗證的超額平倉行為,而不是假裝某一種行為是正確的)。

## 已實作(本分支,非只有設計)

- `exchange_core/`:交易所中立介面(`ExchangeAdapter` ABC、`Capabilities`、`OrderRequest`/`OrderResult`/`AccountSnapshot`/`SymbolRules`、`exchange_core.errors` 中立錯誤分類)。
- `bingx_execution/client.py`:BingX VST 低階簽名 REST client——VST 網域拒絕、端點白名單、時鐘同步、字母序簽名、無 recvWindow。
- `bingx_execution/adapter.py`:把 client 橋接到中立介面,能力宣告(`BINGX_VST_CAPABILITIES`)嚴格對齊上表證據,未驗證能力一律 `False` 並在呼叫時明確拒絕(`NeutralOrdersLocked`/`ValueError`),不猜測回應欄位形狀(找不到預期欄位就回 `UNKNOWN` 或直接 raise,不編造)。
- `bingx_execution/state.py`:SQLite 意圖帳本——意圖先落盤才能發送、逾時進 `UNKNOWN` 並鎖住該 symbol 直到人工核對、code_fingerprint/account_fingerprint/environment 三者任一不符都拒絕沿用舊帳本、生命週期轉換限制在一個固定的狀態機內(`InvalidTransition`)、`mark_reconciled` 強制要求證據字串。
- `bingx_execution/coordinator.py`:真正接線的送單協調器——`submit()` 整個「查鎖(`ExecutionLock`)→查 `unresolved(symbol)`→記錄意圖→送單→回填結果」流程是單一原子序列,鎖住時零副作用拒絕;`find_reconciliation_candidates()`(排除 side/positionSide/order type/quantity/price 不符的候選,唯讀)與 `confirm_ownership()`/`confirm_no_order_was_created()`(唯一能把 `UNKNOWN` 轉成 `RECONCILED` 的方法,一定要 `evidence`,即使只剩一個候選也不自動認領)取代了舊版會自動認領唯一相符委託的 `reconcile_unknown()`;`recover_stale_sent()` 處理行程崩潰在 `SENT` 狀態的復原;`lock` 屬性把內部的 `ExecutionLock` 實例暴露給 `Controller` 共用,讓兩層的鎖可以重入組合;建構時驗證 adapter 與 ledger 的 account/environment 綁定一致。
- `bingx_execution/lock.py`:跨行程送單互斥鎖——專屬資料表 + `BEGIN IMMEDIATE` 交易,靠 SQLite 單一寫入者保證讓鎖的取得本身跨連線原子化;**可重入**(深度計數器,只有最外層 `release()` 才真的刪除列),讓 `Controller` 持鎖期間內部呼叫 `Coordinator.submit()` 不會死鎖;逾時(`stale_after_ms`)未更新心跳視為鎖已放棄可被接手,但原持有者的 `held_by_this_instance`/重入 `acquire()`/`heartbeat()` 都會即時核對資料庫目前的持有者,一旦被接管就丟出 `LockLost` 並清空本地狀態(fencing token 模式的簡化版),絕不讓一個已被接管的持有者誤以為自己還握有鎖。
- `bingx_execution/preflight.py`:**真正送單入口**的強制驗證閘門(`Controller.start()` 內部呼叫,不只是給呼叫端參考)——方向與 SL/TP 幾何關係、訊號有效期限、依 `symbol_rules()` 量化並在量化後重新驗證方向與風險報酬比、帳戶權限/持倉模式/資金/資料新鮮度(未驗證能力一律視為不允許交易)、名目曝險/可用保證金/預估止損成本三個上限(重用 `risk.py` 既有常數)、`capabilities.isolated_margin` 必須確認為 `True`。
- `bingx_execution/risk.py`:下單前風控——止損距離反推倉位(向下取整,不為湊最小量加風險)、單筆止損成本上限 0.5%、名目上限 equity 20%/available 80%、價差/報價新鮮度檢查、非有限值(NaN/inf)一律拒絕、reward/risk 檢查方向感知(target 必須在止損的反方向)。數字沿用 Binance 草稿文件已寫定的保守值,邏輯依 BingX 自己的 `symbol_rules()` 重算,不是照抄 Binance 的計算路徑。
- `bingx_execution/symbol_map.py`:Binance(`BTCUSDT`)↔BingX(`BTC-USDT`)symbol 對應——只信任有證據的 quote asset(目前僅 `USDT`),對應不清楚一律拒絕,不猜測切分點。
- `bingx_execution/feed.py`:送單前重新查驗——每次都重新抓 BingX 自己的 `best_bid_ask`/`mark_price`/`symbol_rules`(帶時間戳),檢查報價新鮮度、價差、可交易狀態;`check_cross_exchange_deviation` 檢查 BingX 現價與 Binance 訊號原始價格的偏離是否過大。**不重建 K 線/ATR**——訊號產生仍完全留在 Binance 掃描器那側(BingX client.py 本來就沒有 klines 端點的證據),這裡只做「執行前用執行交易所自己的即時資料重新驗證」。
- `bingx_execution/strategy_bridge.py`:把 `trading_core.strategy.evaluate()` 產出的 Binance 訊號(entry/stop/target/side/setup_id)轉成 BingX 下單計畫——symbol mapping 失敗、偏離過大、reward:risk 不足都直接拒絕;entry/stop/target 依 BingX 現價按比例重新定位(保留原本的風險報酬幾何,不照搬 Binance 絕對價位);部位大小用呼叫端提供的**新鮮** BingX 帳戶快照與 BingX 自己的 `symbol_rules()` 重算,不用 Binance 端餘額。
- `bingx_execution/controller.py`(單一計畫、單一 symbol 的狀態機,規模刻意小於 `execution_lab/controller.py`):`EMPTY→ENTERING→PROTECTING→EXITING→DONE`,任何未預期例外進 `HALTED`。`start()`/`tick()`/`resume_from_halt()` 各自持有與 `Coordinator` 共用的同一把 `ExecutionLock`(可重入)貫穿整個方法,取得鎖後才重新讀 journal 狀態。若該 symbol 已有掛單或無法確認歸零的倉位一律拒絕接管,並在建構 `OrderRequest` 前一定先過 `preflight.validate_plan_before_submission()`。進場用 LIMIT 單,**只要觀察到任何成交(含部分)就立刻建立保護**,不等完全成交或到期;進場尚未終結期間持續輪詢,成交量增加就用新世代編號撤舊單重下正確數量的保護單(數量扣除已追蹤的競態成交,同一 tick 內即時反映),撤單結果 `UNKNOWN` 一律阻擋、絕不盲目重送,撤單到補單之間的空窗期記在 `*_protection_gap_since_ms` 供觀察。任一保護腿觸發就轉入 `EXITING`:若進場單尚未終結先取消它,再取消另一條保護腿;掛單清空後若帳戶快照仍有確認的剩餘曝險,主動送出一張依帳戶實際數量計算的 `MARKET` 清倉單(低於 `min_qty` 就 `HALTED` 交人工處理),絕不只是被動等待歸零。`HALTED` 不代表放棄既有曝險——`halted_diagnostics()` 隨時可唯讀觀察現況,`resume_from_halt()` 可在確認無未解決意圖後重用同一個 ledger/journal 檔案繼續管理。**刻意縮小的範圍**(誠實列出):沒有 Binance controller 那種逐筆(而非累計)的部分成交紀錄,沒有自動排程迴圈。
- 235 項離線測試(`qa_bingx/`,純標準庫 `unittest`,零網路呼叫,Windows 可跑,CI 見 `.github/workflows/qa_bingx.yml`),含三輪獨立審查各自的「修正前對應 commit 實測會失敗、修正後通過」回歸測試(見本節與上兩節,commit SHA 見本文件版本履歷);controller 完整生命週期(含 LONG/SHORT 兩種方向)、部分成交立即保護與追加成交重新調整大小(含同一 tick 內的競態成交扣除)、撤單/重下競態與保護空窗觀察、EXITING 主動平倉殘留曝險、DONE 前的持倉歸零與委託終結雙重確認(含 NaN/容差依合約精度)、HALTED 後的持續診斷與 `resume_from_halt` 恢復、UNKNOWN 委託的候選排除與明確認領、跨連線執行鎖互斥與逾時接管後的 fencing 偵測、崩潰後的 `SENT` 復原(含資料庫真正關閉重開的重啟測試、真實 OS 子行程互斥與崩潰注入、背景執行緒級的 `Controller` 完整流程競爭)、送單入口的方向/幾何/到期/量化/帳戶權限/資金風險上限強制驗證、時鐘注入避免誤報報價過期。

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
- `execution_lab/controller.py` 等級的逐筆成交紀錄(`fill_observations` 風格)——本版本用整體 `cumulative_filled_qty` 累計追蹤,足以支撐保護單正確調整大小與最終的帳戶端歸零確認,但不是逐筆審計軌跡。
- `ExecutionLock` 提供「同一時間只有一個持有者」的互斥、逾時接手,以及接手後原持有者的 fencing 偵測(`LockLost`),但沒有排隊/等待機制(搶不到鎖就直接 `LockHeld`,由呼叫端決定要不要重試),也沒有跨機器的時鐘同步保證(`stale_after_ms` 假設持有者與新的取得者的時鐘大致一致);`LockLost` 的偵測只在持有者自己呼叫 `acquire()`/`heartbeat()` 時才會觸發,不是主動推播——一個逾時後完全停止呼叫任何方法的持有者不會被動收到通知。
- 對應 `TESTNET_EXECUTION_GUIDE.md` 等級的完整操作文件(本檔案是現況/證據記錄,不是操作手冊)。
- 任何真實或模擬的線上連線驗證——明確排除在本次授權之外。
