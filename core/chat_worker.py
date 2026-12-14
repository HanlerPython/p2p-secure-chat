"""GUI 與既有網路引擎（main.P2PChatNode）之間的橋接層。
"""

import queue
import socket
import sys
import time
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from core.models import ChatItem, SessionConfig
from network.dual_socket import PeerEndpoint, parse_endpoint
from ui.cli import TerminalUI


def _now_hhmm() -> str:
    return datetime.now().strftime("%H:%M")


def _load_p2p_node_class():
    """延遲取得 P2PChatNode，避免日後 main.py 匯入 core.chat_worker 時循環匯入。"""
    import __main__

    node_cls = getattr(__main__, "P2PChatNode", None)
    if node_cls is not None:
        return node_cls
    from main import P2PChatNode

    return P2PChatNode


class _WorkerUI(TerminalUI):
    """GUI 模式的介面替身：不讀 stdin，指令來源改為佇列。"""

    def __init__(self, commands: "queue.Queue[tuple[str, object]]", node) -> None:
        super().__init__()
        self._commands = commands
        self._node = node

    def start(self) -> None:
        # GUI 模式不需要 TerminalUI 的 stdin 讀取執行緒
        return

    def poll_commands(self) -> list[str]:
        commands: list[str] = []
        while True:
            try:
                kind, payload = self._commands.get_nowait()
            except queue.Empty:
                break
            if kind == "send":
                commands.append(str(payload))
            elif kind == "connect":
                commands.append(f"/connect {payload}")
            elif kind == "nickname":
                name = str(payload).strip()
                if name:
                    self._node.name = name
            elif kind == "leave":
                commands.append("/quit")
        return commands


def _wire_node(
    node,
    *,
    on_chat: Callable[[ChatItem], None],
    on_notice: Callable[[str], None],
    on_error: Callable[[str], None],
    commands: "queue.Queue[tuple[str, object]]",
    initial_target: PeerEndpoint | None,
    max_message_chars: int,
    max_message_bytes: int,
) -> None:
    """不改動 P2PChatNode 原始碼，於執行期為此執行緒內的節點接上 GUI 介面。"""
    node.ui = _WorkerUI(commands, node)

    # 送出訊息：比照原方法的前置檢查，轉成 error_occurred；成功時補發本機 ChatItem
    original_broadcast = node._broadcast_encrypted_message

    def broadcast(text: str, corrupt_first_byte: bool = False) -> None:
        if len(text) > max_message_chars:
            msg = f"訊息超過 {max_message_chars} 字元上限（目前 {len(text)} 字），已取消發送。"
            node.ui.print_warning(msg)
            on_error(msg)
            return
        if len(text.encode("utf-8")) > max_message_bytes:
            msg = f"訊息編碼後超過 {max_message_bytes} Bytes 上限，已取消發送。"
            node.ui.print_warning(msg)
            on_error(msg)
            return
        authed_sessions = [
            session
            for pid, session in node.room.peers.items()
            if node.identity.is_authenticated(pid)
        ]
        if not authed_sessions:
            msg = "目前尚無已完成加密握手的節點，訊息未發送。"
            node.ui.print_system(msg)
            on_error(msg)
            return

        original_broadcast(text, corrupt_first_byte)
        on_chat(
            ChatItem(
                msg_type="text",
                sender_id=node.node_id.hex(),
                sender_name=node.name,
                text=text,
                timestamp=_now_hhmm(),
                is_self=True,
            )
        )

    node._broadcast_encrypted_message = broadcast

    # IPv6 直連：除了原本每 3 秒的地區廣播，追加對初始目標的單播 DISCOVER 重試
    original_send_discover = node._send_discover

    def target_authenticated() -> bool:
        if initial_target is None:
            return False
        for pid, session in node.room.peers.items():
            ep = session.endpoint
            if (
                ep.ip == initial_target.ip
                and ep.port == initial_target.port
                and ep.family == initial_target.family
                and node.identity.is_authenticated(pid)
            ):
                return True
        return False

    def send_discover(target: PeerEndpoint | None = None) -> None:
        original_send_discover(target)
        if target is None and initial_target is not None and not target_authenticated():
            original_send_discover(initial_target)

    node._send_discover = send_discover

    # 收到完整訊息（含單一封包）時發出 Signal
    reassembler = node.reassembler
    original_add_chunk = reassembler.add_chunk

    def add_chunk(sender_id, msg_id, chunk_index, total_chunks, payload):
        full = original_add_chunk(
            sender_id=sender_id,
            msg_id=msg_id,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            payload=payload,
        )
        if full is not None:
            on_chat(
                ChatItem(
                    msg_type="text",
                    sender_id=sender_id.hex(),
                    sender_name=node.room.get_peer_name(sender_id),
                    text=full.decode("utf-8", errors="replace"),
                    timestamp=_now_hhmm(),
                    is_self=False,
                )
            )
        return full

    reassembler.add_chunk = add_chunk

    # 握手完成 → 加入通知（已認證節點重複握手不重發）
    identity = node.identity
    original_process_handshake = identity.process_handshake

    def process_handshake(peer_id, payload, local_sender_state):
        was_authenticated = identity.is_authenticated(peer_id)
        reply, peer_ratchet_state = original_process_handshake(
            peer_id=peer_id,
            payload=payload,
            local_sender_state=local_sender_state,
        )
        if peer_ratchet_state is not None and not was_authenticated:
            on_notice(f"{node.room.get_peer_name(peer_id)} 加入了聊天室")
        return reply, peer_ratchet_state

    identity.process_handshake = process_handshake

    # 成員離開（主動 LEAVE／心跳逾時／傳輸逾時）→ 離開通知
    room = node.room
    original_handle_departure = room.handle_peer_departure

    def handle_peer_departure(peer_id):
        was_authenticated = identity.is_authenticated(peer_id)
        name = original_handle_departure(peer_id)
        if name is not None and was_authenticated:
            on_notice(f"{name} 離開了聊天室")
        return name

    room.handle_peer_departure = handle_peer_departure


class ChatWorker(QThread):
    """GUI 與網路引擎之間的橋接執行緒。"""

    session_started = Signal(str, str, int)
    message_received = Signal(ChatItem)
    system_notice = Signal(str)
    error_occurred = Signal(str)
    room_left = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._config: SessionConfig | None = None
        self._commands: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._node = None

    # ---- GUI 執行緒呼叫：只排指令，不直接碰網路狀態 ----
    def start_session(self, config: SessionConfig) -> None:
        """啟動背景網路迴圈並嘗試綁定 UDP 埠。"""
        if self.isRunning():
            self.error_occurred.emit("目前已有進行中的工作階段，請先離開聊天室。")
            return
        self._config = config
        self._commands = queue.Queue()
        self.start()

    def send_text_message(self, text: str) -> None:
        if not text.strip():
            return
        self._commands.put(("send", text))

    def connect_peer(self, endpoint_str: str) -> None:
        try:
            parse_endpoint(endpoint_str)
        except ValueError as exc:
            self.error_occurred.emit(f"位址格式無效: {exc}")
            return
        self._commands.put(("connect", endpoint_str))

    def update_nickname(self, new_name: str) -> None:
        self._commands.put(("nickname", new_name))

    def leave_room(self) -> None:
        if not self.isRunning():
            return
        self._commands.put(("leave", None))

    # ---- QThread 進入點：原 P2PChatNode.run() 的 while 迴圈在此執行緒中運行 ----
    def run(self) -> None:
        config = self._config
        if config is None:
            self.error_occurred.emit("尚未設定工作階段參數。")
            return

        mode = (config.mode or "lan").lower()
        if mode not in ("lan", "ipv6"):
            self.error_occurred.emit(f"不支援的連線模式: {config.mode}")
            return

        try:
            port = int(config.port)
        except (TypeError, ValueError):
            self.error_occurred.emit(f"通訊埠格式無效: {config.port}")
            return
        if not (1 <= port <= 65535):
            self.error_occurred.emit(f"通訊埠需介於 1 到 65535: {config.port}")
            return

        initial_target: PeerEndpoint | None = None
        target_text = (config.initial_target_ip or "").strip()
        if mode == "ipv6" and target_text:
            try:
                initial_target = parse_endpoint(target_text)
            except ValueError as exc:
                self.error_occurred.emit(f"目標位址格式無效: {exc}")
                return

        name = (config.nickname or "").strip() or socket.gethostname()

        try:
            node_cls = _load_p2p_node_class()
            module = sys.modules.get(node_cls.__module__)
            max_chars = getattr(module, "MAX_MESSAGE_CHARS", 4000)
            max_bytes = getattr(module, "MAX_MESSAGE_BYTES", 12000)
            node = node_cls(name=name, room_id=config.room_id, port=port)
        except OSError as exc:
            self.error_occurred.emit(f"無法綁定 UDP 埠 {port}（可能已被其他程式占用）: {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            self.error_occurred.emit(f"啟動工作階段失敗: {exc}")
            return

        _wire_node(
            node,
            on_chat=self.message_received.emit,
            on_notice=self.system_notice.emit,
            on_error=self.error_occurred.emit,
            commands=self._commands,
            initial_target=initial_target,
            max_message_chars=max_chars,
            max_message_bytes=max_bytes,
        )

        self._node = node
        self.session_started.emit(node.node_id.hex(), node.room_id, node.net.bind_port)

        try:
            node.run()
        except Exception as exc:  # noqa: BLE001
            self.error_occurred.emit(f"網路引擎異常終止: {exc}")
        finally:
            self._node = None
            # node.run() 的 finally 已關閉 socket；無論是主動離開或引擎異常終止，
            # 都在這裡通知 GUI 回到啟動頁，避免介面停留在已結束的聊天頁。
            self.room_left.emit()
