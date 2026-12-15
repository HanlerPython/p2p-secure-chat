# core 模組：GUI 橋接層介面說明

`core/` 是 PySide6 GUI 與既有網路引擎 `main.P2PChatNode` 之間的橋接層。
設計上**不動 `main.py`**：`P2PChatNode` 仍留在 `main.py`，`ChatWorker` 在背景執行緒中呼叫它的 `run()`，
並把事件轉成 Qt Signal。

> 相依套件：`PySide6-Essentials`（`pip install PySide6-Essentials`）。

## 檔案

| 檔案 | 作用 |
|---|---|
| `models.py` | 跨執行緒傳遞的資料結構：`SessionConfig`、`ChatItem` |
| `chat_worker.py` | `ChatWorker(QThread)`：包裝 `P2PChatNode`，提供五個 Signal／五個方法 |

## 公開 API 範圍

`core` 對外承諾的公開名稱只有三個：

| 名稱 | 說明 |
|---|---|
| `core.models.SessionConfig` | 啟動設定資料 |
| `core.models.ChatItem` | 單一聊天項目 |
| `core.chat_worker.ChatWorker` | 背景引擎橋接執行緒 |

`chat_worker.py` 內以 `_` 開頭的 `_WorkerUI`、`_wire_node`、`_load_p2p_node_class`、`_now_hhmm`
都是私有實作細節，B／C 不應直接呼叫或依賴，日後可自由重構。
`ChatWorker` 繼承自 `QThread`，`isRunning()`、`wait()` 可用於生命週期管理；
`start()` 請透過 `start_session()` 間接呼叫。

## 資料結構（`core.models`）

### `SessionConfig`

| 欄位 | 型別 | 預設 | 說明 |
|---|---|---|---|
| `mode` | `str` | `"lan"` | `"lan"`：同區網廣播探索；`"ipv6"`：直連模式 |
| `room_id` | `str` | `"nuk-cs-room"` | 房間識別碼 |
| `port` | `int` | `50000` | 本地 UDP 埠；worker 會轉成 `int` 並檢查 1–65535 |
| `nickname` | `str` | `""` | 留空時自動使用 `socket.gethostname()` |
| `initial_target_ip` | `str` | `""` | 僅 `"ipv6"` 模式使用；格式 `[IPv6]:Port` 或 `IPv4:Port` |

> 位址格式預檢可沿用既有的 `network.dual_socket.parse_endpoint()`（不合法時拋 `ValueError`），
> 與 `connect_peer()`、`initial_target_ip` 的判定一致。

### `ChatItem`

欄位：`msg_type`（`"text"` / `"system"`）、`sender_id`、`sender_name`、`text`、
`timestamp`（預設 `HH:MM`）、`is_self`。

`ChatWorker` 目前只會產生 `msg_type="text"`；`"system"` 型別由 UI 自行建立（通知走 `system_notice`）。

## `ChatWorker`

```python
from core.chat_worker import ChatWorker
from core.models import SessionConfig
```

### GUI 呼叫的方法（都只排入佇列，不會阻塞 GUI）

| 方法 | 行為 |
|---|---|
| `start_session(config)` | 啟動背景執行緒並綁定 UDP 埠；成功發 `session_started`，失敗發 `error_occurred`。既有工作階段仍在執行時會發 `error_occurred` 並拒絕。 |
| `send_text_message(text)` | 忽略空白字串；廣播文字訊息。超過 4000 字元或 12000 Bytes 會發 `error_occurred` 且不送出。 |
| `connect_peer(endpoint_str)` | 驗證 `[IPv6]:Port` 或 `IPv4:Port` 後單播 DISCOVER（一次性，不重試）。格式錯誤立即發 `error_occurred`。 |
| `update_nickname(new_name)` | 更新本機名稱；之後的探索封包會帶新名字。 |
| `leave_room()` | 送出 LEAVE、等待 0.15 秒、關閉 socket 後結束執行緒；完成後發 `room_left`。 |

### 訊號

| 訊號 | 參數 | 時機 |
|---|---|---|
| `session_started` | `(node_id_hex: str, room_id: str, port: int)` | 埠綁定成功、進入聊天頁前。`node_id_hex` 為完整 32 位 hex，顯示請取 `[:8]`。 |
| `message_received` | `ChatItem` | 收到完整聊天訊息，或本機成功送出訊息（`is_self=True`）。 |
| `system_notice` | `str` | 僅成員完成握手加入（`"X 加入了聊天室"`）或已認證成員離開（`"X 離開了聊天室"`）。 |
| `error_occurred` | `str` | 埠被佔用、位址格式錯誤、訊息超長、尚無已認證節點、參數錯誤、引擎異常等。 |
| `room_left` | 無 | socket 已關閉後；主動離開或引擎異常終止都會發。UI 應切回啟動設定頁。 |

**不會轉成 Signal 的訊息**：握手細節、金鑰輪換、心跳／傳輸逾時、封包異常警告等，仍由 `P2PChatNode`
直接 `print()` 到終端機（依分工約定）。

## 執行緒模型

- `ChatWorker` 是 `QThread`；它的 `run()` 建立 `P2PChatNode` 後呼叫 `node.run()`，
  原本的 while 輪詢（0.05 秒）、心跳與重傳因此在背景執行緒中執行。
- GUI 只能呼叫上面五個方法；它們把指令放進 `queue.Queue`，由 `node.run()` 內的
  `ui.poll_commands()` 取出（透過替換 `node.ui`），所以不用修改 `main.py`，也不需要額外鎖。
- 請在 GUI 執行緒建立 `ChatWorker` 並連接 Signal；跨執行緒的 Signal 會由 Qt 自動排隊。
- `P2PChatNode` 以延遲匯入取得（優先使用 `__main__.P2PChatNode`，否則 `from main import P2PChatNode`），
  日後 `main.py` 匯入 `core.chat_worker` 時不會循環匯入。

## 接線範例

```python
app = QApplication(sys.argv)
worker = ChatWorker()
window = MainWindow(worker)     # 約定：main.py 建立 worker 後傳入
window.show()

def _shutdown():
    worker.leave_room()
    worker.wait(2000)

app.aboutToQuit.connect(_shutdown)
sys.exit(app.exec())
```

`MainWindow` 需自行連接 `session_started` / `room_left` 切換頁面，並將
`message_received` / `system_notice` / `error_occurred` 顯示到 UI。

## 目前已知限制

- **自動重試**只針對 `mode == "ipv6"` 時填寫的 `initial_target_ip`：每 3 秒單播一次 DISCOVER，
  直到該目標完成握手或離開房間。沒有取消介面，其他手動 `connect_peer` 連線是一次性嘗試。
- 目標完成握手後若失聯並被超時移除，自動重試會重新開始。
- 沒有主動重連／連線狀態的 Signal；`update_nickname` 只影響之後的探索封包，
  已連線的遠端要等收到新的 DISCOVER 才會更新顯示名稱。
