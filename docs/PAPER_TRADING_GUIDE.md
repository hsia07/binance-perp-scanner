# 自動交易重建：可執行的 paper 核心 v0.1

本版本是獨立模擬交易程式，不能操作真實或 testnet 帳號。原研究 scanner、排程、安全鎖及歷史資料均未改動。合成範例不是獲利證据。

另有獨立的 [testnet 委託實驗層](TESTNET_EXECUTION_GUIDE.md)，不由 `trading_core` 或 scanner 匯入、不共用帳本；其新增能力與限制請以該文件為準。以下內容只描述 paper 核心。

## 快速開始（Python 3.10+，新增核心只用標準函式庫）

在 repo 根目錄執行，無須 API key。指定全新、專用的 SQLite 檔案；程式拒絕沿用不同設定或程式版本的帳本。

```bash
python -m unittest discover -s qa_trading -v
python -m trading_core --db ./paper-state/demo.db demo
python -m trading_core --db ./paper-state/demo.db status
python -m trading_core --db ./paper-state/demo.db audit
```

demo 必須使用不存在的帳本，不覆蓋舊結果。它實際走策略→掛單→模擬成交→模擬出場。SQLite 包含現金、持倉、掛單、setup 狀態、完整行情輸入、每一步理由及成本。不要將 `paper-state/` 放到原 VM 的 `persistent-artifacts/`。

## 真實公開行情 + 模擬成交

```bash
python -m trading_core --db ./paper-state/forward.db watch --symbols BTCUSDT ETHUSDT --poll-seconds 15
```

先在可以合法正常連線 Binance 公開 API 的環境驗證。此建置環境的線上 smoke test 被網路核准流程中止，未取得真實回應驗證，不能稱為已上線。這條命令只有公開 GET 請求，無帳戶讀取、簽名、下單或提領能力。

目前最多5個手動指定的活躍 USDT 永續；非全市場排程。使用1H K線、價格/數量精度、minNotional、標記價、買賣報價與頂層數量。每輪更新交易規則。缺必要欄位失敗即暫停新倉；429/其他HTTP錯誤不快速重試。標記價與報價的較早時間必須在10秒內。

輪詢不能看到兩次觀測間曾經發生的止損穿越，也沒有撮合佇列／全深度模擬，結果不能直接推論成實盤績效。若持倉或掛單期間同symbol報價缺口超過120秒，永久標記風控停止，記錄SIMULATION_GAP；仍可在後續新鮮報價處理既有出場，但該實驗不可作連續行情證據。

watch 從公開 funding history 對帳實際公布的結算事件，以該結算時刻的模擬持倉數量及該筆markPrice計算，不用當前持倉補扣舊倉資費。若資料未公布或缺失，不能把它當零成本。1000筆截斷、時間衝突或必要欄位缺失會停止新增部位，待查明。

## 操作

可在另一個終端開啟相同帳本。交易步驟由SQLite寫入交易序列化，重複報價不會再成交。

```bash
python -m trading_core --db ./paper-state/forward.db status
python -m trading_core --db ./paper-state/forward.db pause
python -m trading_core --db ./paper-state/forward.db resume
python -m trading_core --db ./paper-state/forward.db flatten
```

- pause：取消未完成入場，繼續管理模擬持倉。
- resume：只解除人工／連線失敗pause；不解除虧損或資料缺口halt。
- flatten：取消未完成入場，將現有部位設為待平倉，等watch收到新的有效報價與可用模擬深度後執行。不是即時保證平倉。
- Ctrl+C：結束觀測程序；離線時沒有任何止損執行。重啟保留倉位，資料缺口仍會被記錄。這不是無人值守實盤服務。
- 異常halt後保留舊DB，完成原因檢查再建立新實驗；不要手改DB解除限制。

## 策略精確定義

單一研究假設 `breakout-retest-research-v1`，不宣稱「完整所長模式」。使用至少22根已收線1H資料，要求連續時間與合理OHLC。

1. 壓力／支撐是突破K線之前20根的最高／最低；ATR是突破K線之前14個true range的平均。
2. 收盤超過壓力0.1 ATR，或低於支撐0.1 ATR，建立方向明確的WAIT_RETEST，不下單。
3. 最多等待4根1H；跨多根沒觀測仍按實際經過時間到期。LONG回踩低點進入level+0.25 ATR以內、收盤仍在level上且收紅；SHORT對稱。
4. LONG收盤低於level-1 ATR（SHORT高於level+1 ATR）使setup失效。
5. 觸發後限價取確認K線收盤；LONG止損取min(回踩低點,level)-0.5 ATR，SHORT對稱；TP固定事前價格風險2倍。這是研究起點，尚未實作前方多週期阻力檢查。
6. 委託有效15分鐘。不得用產生訊號的同一報價成交。重複setup ID不得再送。

尚未加入BTC環境分類、多週期趨勢、日/週W底、所長逐字稿規則庫或AI判定。這些須另做來源核對與樣本外比較；現有V2分數不直接授權交易。

## 風控與成交假設

- 初始模擬資金120，單筆預算0.5%，總止損預算2%，最多2個symbol，全部當成同一風險組。這是保守總額上限，非已實作相關性估計。
- 只允許1倍名目曝險設定；沒有交易所清算模型，故拒絕其他槓桿。預留保證金最多淨值40%。
- 倉位按止損距離＋雙邊費用＋停損滑價反推，按stepSize向下取整；不為達最小單量而加風險。
- 每邊費用0.05%、滑價5bps為明確假設。檢查spread<=10bps，以及扣成本的reward/risk>1；這不是保證收益。
- 最多用新報價頂層數量的10%模擬成交；允許部分成交，假設的成交價格不可劣於限價。此模型不代表真實排隊成交。
- 止損以mark觸發，以當次bid/ask加不利滑價模擬出場；不假設能在stop原價成交。深度不足留待後續報價。一旦觸發STOP，即使價格反彈仍保持退出狀態。
- 入場後最多持有24小時；固定TP或硬STOP，不加碼攤平、不移遠止損。
- UTC每日基準為進入新日的第一個事件前已知淨值，包含上一個已知mark，並非精確午夜估值。日損3%或峰值回撤10%永久停止新倉；既有STOP仍可處理。
- 所有狀態變更與稽核紀錄在同一SQLite transaction提交。寫入失敗全部回滾；不是對交易所與本地DB的跨系統原子性承諾。

## 歷史重播

```bash
python -m trading_core --db ./paper-state/replay.db replay observations.jsonl
```

每行為 `{"type":"market","data":{...Market欄位...}}`，或 `{"type":"funding","data":{"symbol":"BTCUSDT","timestamp_ms":...,"rate":...,"mark":...}}`。事件必須按時間排序。Market完整欄位見 `trading_core/models.py`。funding須放在正確結算時序，不能拿今天的倉位回算昨天的資費。

這是可重播的行情／委託模擬器，不附帶完整歷史order book資料集或walk-forward優勢報告。只有OHLC不能證明限價成交或同根先TP/SL，因此此版本不提供會假裝知道路徑的OHLC撮合器。

## 舊績效口徑

`research_metrics.py` 提供 `linear-fixed-quantity-v2`：線性合約多空損益均以固定數量計算，R分母使用事前止損價格風險；實際費用與已結算funding須由呼叫者傳入。舊 `outcome_engine.py` 與歷史結果未覆寫，新舊口徑不得混用。

## 備份與恢復

執行中不要只複製 `.db` 丟掉WAL。停止watch後可使用SQLite backup API建立一致快照；不要透過手改state JSON修持倉。啟動時驗證事件雜湊链，但這只偵測意外損壞，沒有外部簽章或可信錨，不能證明惡意篡改從未發生。

程式與config雜湊隨帳本保存；版本不同時拒絕重開，避免無聲混合策略結果。升級需建立新帳本或另行審查遷移，不會自動沿用舊部位。

## 本版本的交付邊界

已實作：純標準庫CLI、策略狀態機、paper帳本、現金／名目預算、模擬委託與部分成交、STOP/TP/到期、控制命令、完整決策事件、公開行情讀取、funding對帳、事件重播與故障測試。

未完成／不能宣稱：真實行情端到端線上驗證、獲利優勢驗證、testnet／實盤下單、帳號與手動倉位接管、WebSocket成交回報、交易所止損確認、多程序交易所寫入租約、清算/ADL、可視化操作台、production部署及所長模式的增量效果。

因此本版本可用於離線驗證與可連線環境的受監督paper研究，不能接管真實帳號。後續必須先完成市場資料驗證、execution接口與故障整合驗證、樣本外研究及小額實盤授權；不能靠本版本測試通過跳過。
