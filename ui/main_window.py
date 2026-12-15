from pathlib import Path
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QWidget,
)

from core.chat_worker import AVATAR_CACHE_DIR, ChatWorker
from core.models import ChatItem, SessionConfig
from ui.chat_view import ChatView
from ui.settings_dialog import SettingsDialog
from ui.setup_view import SetupView
from ui.theme import apply_theme, current_theme


class MainWindow(QMainWindow):
    """應用程式主視窗：管理 SetupView 與 ChatView 的頁面切換與全域設定狀態。"""

    session_started = Signal(dict)
    profile_updated = Signal(dict)
    session_closed = Signal()

    def __init__(
        self,
        worker: Optional[ChatWorker] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.worker = worker
        self._current_config: dict = {}
        self._in_session: bool = False

        self.setWindowTitle("P2P 加密聊天室")
        self.resize(960, 680)
        self.setMinimumSize(760, 560)

        self._init_pages()
        self._connect_signals()

    def _init_pages(self) -> None:
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        # 第 0 頁：啟動設定頁
        self.setup_view = SetupView(self)
        self.setup_view.start_requested.connect(self._on_start_requested)
        self.stack.addWidget(self.setup_view)

        # 第 1 頁：聊天室主畫面
        self.chat_view = ChatView(self)
        self.stack.addWidget(self.chat_view)
        self.stack.setCurrentWidget(self.setup_view)

    def _connect_signals(self) -> None:
        self.chat_view.leave_room_requested.connect(self.return_to_setup)
        self.chat_view.open_settings_requested.connect(self.open_settings_dialog)
        self.chat_view.theme_toggle_requested.connect(self._on_toggle_theme)

        if self.worker is None:
            return

        self.chat_view.send_message_requested.connect(self.worker.send_text_message)
        if hasattr(self.chat_view, "send_image_requested"):
            self.chat_view.send_image_requested.connect(self.worker.send_image_message)
            
        self.chat_view.connect_peer_requested.connect(self.worker.connect_peer)

        self.worker.session_started.connect(self._on_worker_session_started)
        self.worker.message_received.connect(self._on_worker_message_received)
        self.worker.system_notice.connect(self.chat_view.append_system_notice)
        self.worker.error_occurred.connect(self._on_worker_error)
        self.worker.room_left.connect(self._on_worker_room_left)

    def _on_toggle_theme(self) -> None:
        next_theme = "dark" if current_theme() == "light" else "light"
        apply_theme(next_theme)

    @staticmethod
    def _format_peer_endpoint(peer_addr: object) -> str:
        if not peer_addr:
            return ""
        if isinstance(peer_addr, str):
            return peer_addr.strip()
        if isinstance(peer_addr, tuple) and len(peer_addr) == 2:
            host, port = peer_addr
            if ":" in str(host) and not str(host).startswith("["):
                return f"[{host}]:{port}"
            return f"{host}:{port}"
        return ""

    def _on_start_requested(self, config: dict) -> None:
        self._current_config = dict(config)

        if self.worker is None:
            self._enter_chat_view(
                node_id_hex="",
                room_id=config["room_id"],
                port=config["port"],
            )
            return

        target_ip = self._format_peer_endpoint(config.get("peer_addr"))
        session_cfg = SessionConfig(
            mode="ipv6" if target_ip else "lan",
            room_id=config["room_id"],
            port=int(config["port"]),
            nickname=config["nickname"],
            initial_target_ip=target_ip,
        )
        if hasattr(session_cfg, "avatar_path"):
            session_cfg.avatar_path = config.get("avatar_path") or ""
        self.worker.start_session(session_cfg)
        if config.get("avatar_path") and hasattr(self.worker, "update_profile"):
            self.worker.update_profile(config["nickname"], config.get("avatar_path"))

    def _on_worker_session_started(
        self, node_id_hex: str, room_id: str, port: int
    ) -> None:
        self._enter_chat_view(node_id_hex=node_id_hex, room_id=room_id, port=port)

    def _enter_chat_view(self, node_id_hex: str, room_id: str, port: int) -> None:
        self._in_session = True
        self._current_config["room_id"] = room_id
        self._current_config["port"] = port
        self._current_config["node_id_hex"] = node_id_hex
        self._current_config["node_id_short"] = node_id_hex[:8] if node_id_hex else ""

        nick = self._current_config.get("nickname", "User")
        self.setWindowTitle(f"P2P 加密聊天室 - {nick} ({room_id})")

        self.chat_view.clear_messages()
        self.chat_view.configure(self._current_config)
        short_id = node_id_hex[:8] if node_id_hex else "local"
        self.chat_view.append_system_notice(
            f"已連線房間：{room_id}（節點 ID：{short_id}，埠號：{port}）"
        )

        self.stack.setCurrentWidget(self.chat_view)
        self.session_started.emit(self._current_config)

    def _on_worker_message_received(self, item: ChatItem) -> None:
        if item.msg_type == "system":
            self.chat_view.append_system_notice(item.text)
            return

        if item.is_self:
            avatar = self._current_config.get("avatar_path")
        else:
            avatar = None
            for ext in ("webp", "png", "jpg"):
                cached = Path(AVATAR_CACHE_DIR) / f"{item.sender_id}.{ext}"
                if cached.is_file():
                    avatar = str(cached)
                    break
        self.chat_view.append_message(item, avatar_path=avatar)

    def return_to_setup(self) -> None:
        if self.worker is not None and self._in_session:
            self.worker.leave_room()
            return
        self._on_worker_room_left()

    def _on_worker_room_left(self) -> None:
        if self._in_session:
            self._in_session = False
            self.session_closed.emit()
        self.setWindowTitle("P2P 加密聊天室")
        self.stack.setCurrentWidget(self.setup_view)

    def _on_worker_error(self, message: str) -> None:
        QMessageBox.warning(self, "連線提示", message)

    def open_settings_dialog(self) -> None:
        dialog = SettingsDialog(self._current_config, self)
        if dialog.exec():
            updated = dialog.get_updated_config()
            self._current_config.update(updated)
            new_nick = self._current_config.get("nickname", "User")
            new_avatar = self._current_config.get("avatar_path")

            self.setWindowTitle(
                f"P2P 加密聊天室 - {new_nick} ({self._current_config.get('room_id')})"
            )
            self.chat_view.configure(self._current_config)
            self.chat_view.update_local_profile(new_nick, new_avatar)

            if self.worker is not None:
                self.worker.update_profile(new_nick, new_avatar)

            self.chat_view.append_system_notice(f"已更新個人設定：暱稱「{new_nick}」")
            self.profile_updated.emit(self._current_config)

    @property
    def current_config(self) -> dict:
        return dict(self._current_config)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._in_session:
            self._in_session = False
            if self.worker is not None:
                self.worker.leave_room()
                self.worker.wait(2000)
            self.session_closed.emit()
        super().closeEvent(event)