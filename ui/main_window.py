from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.chat_worker import ChatWorker
from core.models import SessionConfig
from ui.setup_view import SetupView
from ui.widgets.avatar_label import AvatarLabel


class _PlaceholderChatView(QWidget):
    """在成員 C 的 ChatView 尚未合併前的臨時佔位畫面，方便成員 B 獨立測試流程。"""

    leave_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background-color: #181825; color: #CDD6F4;")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(14)

        self.avatar = AvatarLabel(size=72, nickname="User")
        self.info_label = QLabel("已進入聊天室（等待整合 ChatView）")
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info_label.setStyleSheet("font-size: 15px; color: #A6ADC8;")

        btn_row = QHBoxLayout()
        btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        btn_row.setSpacing(10)

        self.settings_btn = QPushButton("個人設定（預留）")
        self.settings_btn.setStyleSheet(
            "background-color: #313244; color: #CDD6F4; border-radius: 6px; padding: 8px 16px;"
        )
        self.settings_btn.clicked.connect(self.settings_requested.emit)

        self.leave_btn = QPushButton("返回啟動設定頁")
        self.leave_btn.setStyleSheet(
            "background-color: #F38BA8; color: #11111B; font-weight: bold; border-radius: 6px; padding: 8px 16px;"
        )
        self.leave_btn.clicked.connect(self.leave_requested.emit)

        btn_row.addWidget(self.settings_btn)
        btn_row.addWidget(self.leave_btn)

        layout.addWidget(self.avatar, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.info_label)
        layout.addLayout(btn_row)

    def configure(self, config: dict) -> None:
        from ui.widgets.avatar_label import DEFAULT_AVATAR_PATH

        self.avatar.set_nickname(config.get("nickname", "User"))
        avatar_path = config.get("avatar_path")
        if avatar_path:
            self.avatar.set_image(avatar_path)
        elif DEFAULT_AVATAR_PATH.is_file():
            self.avatar.set_image(str(DEFAULT_AVATAR_PATH))
        else:
            self.avatar.set_image(None)

        node_short = config.get("node_id_short", "")
        id_text = f" ｜ ID：{node_short}" if node_short else ""
        self.info_label.setText(
            f"已連線身分：{config.get('nickname')}{id_text} ｜ 房間：{config.get('room_id')} ｜ Port：{config.get('port')}"
        )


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
        self._connect_worker()

    def _init_pages(self) -> None:
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        # 第 0 頁：啟動設定頁
        self.setup_view = SetupView(self)
        self.setup_view.start_requested.connect(self._on_start_requested)
        self.stack.addWidget(self.setup_view)

        # 第 1 頁：聊天室主畫面
        try:
            from ui.chat_view import ChatView  # type: ignore

            self.chat_view = ChatView(self)
            self._is_placeholder = False
        except ImportError:
            self.chat_view = _PlaceholderChatView(self)
            self.chat_view.leave_requested.connect(self.return_to_setup)
            self.chat_view.settings_requested.connect(self.open_settings_dialog)
            self._is_placeholder = True

        self.stack.addWidget(self.chat_view)
        self.stack.setCurrentWidget(self.setup_view)

    def _connect_worker(self) -> None:
        """連接成員 A 的 ChatWorker 訊號。"""
        if self.worker is None:
            return
        self.worker.session_started.connect(self._on_worker_session_started)
        self.worker.room_left.connect(self._on_worker_room_left)
        self.worker.error_occurred.connect(self._on_worker_error)

    @staticmethod
    def _format_peer_endpoint(peer_addr: Optional[tuple[str, int]]) -> str:
        """將 (host, port) 轉回成員 A 要求的 IPv4:Port 或 [IPv6]:Port 字串。"""
        if not peer_addr:
            return ""
        host, port = peer_addr
        if ":" in host and not host.startswith("["):
            return f"[{host}]:{port}"
        return f"{host}:{port}"

    def _on_start_requested(self, config: dict) -> None:
        """接收 SetupView 表單設定，交給 ChatWorker 嘗試綁定 Port。"""
        self._current_config = dict(config)

        # 若無 worker（獨立預覽模式），直接切頁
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
        self.worker.start_session(session_cfg)

    def _on_worker_session_started(
        self, node_id_hex: str, room_id: str, port: int
    ) -> None:
        """確認 UDP Port 綁定成功後，才正式切換進聊天室畫面。"""
        self._enter_chat_view(node_id_hex=node_id_hex, room_id=room_id, port=port)

    def _enter_chat_view(self, node_id_hex: str, room_id: str, port: int) -> None:
        self._in_session = True
        self._current_config["room_id"] = room_id
        self._current_config["port"] = port
        self._current_config["node_id_hex"] = node_id_hex
        self._current_config["node_id_short"] = node_id_hex[:8] if node_id_hex else ""

        nick = self._current_config.get("nickname", "User")
        self.setWindowTitle(f"P2P 加密聊天室 - {nick} ({room_id})")

        if hasattr(self.chat_view, "configure"):
            self.chat_view.configure(self._current_config)

        self.stack.setCurrentWidget(self.chat_view)
        self.session_started.emit(self._current_config)

    def return_to_setup(self) -> None:
        """請求離開目前聊天室（若有 worker，等 room_left 訊號再切頁）。"""
        if self.worker is not None and self._in_session:
            self.worker.leave_room()
            return
        self._on_worker_room_left()

    def _on_worker_room_left(self) -> None:
        """Socket 已安全關閉，切回啟動設定頁。"""
        if self._in_session:
            self._in_session = False
            self.session_closed.emit()
        self.setWindowTitle("P2P 加密聊天室")
        self.stack.setCurrentWidget(self.setup_view)

    def _on_worker_error(self, message: str) -> None:
        """顯示核心層回報的錯誤訊息（如 Port 被佔用、位址錯誤等）。"""
        QMessageBox.warning(self, "連線提示", message)

    def open_settings_dialog(self) -> None:
        """開啟個人設定彈窗，儲存後同步更新畫面並通知 ChatWorker。"""
        try:
            from ui.settings_dialog import SettingsDialog  # type: ignore

            dialog = SettingsDialog(self._current_config, self)
            if dialog.exec():
                updated = dialog.get_updated_config()
                old_nick = self._current_config.get("nickname")
                self._current_config.update(updated)
                new_nick = self._current_config.get("nickname", "User")

                self.setWindowTitle(
                    f"P2P 加密聊天室 - {new_nick} ({self._current_config.get('room_id')})"
                )
                if hasattr(self.chat_view, "configure"):
                    self.chat_view.configure(self._current_config)

                if self.worker is not None and new_nick and new_nick != old_nick:
                    self.worker.update_nickname(new_nick)

                self.profile_updated.emit(self._current_config)
        except ImportError:
            QMessageBox.information(self, "提示", "個人設定彈窗（SettingsDialog）尚未建立。")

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