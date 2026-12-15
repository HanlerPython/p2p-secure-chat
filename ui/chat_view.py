from datetime import datetime
import ipaddress
import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import apply_theme, current_theme, get_palette, theme_changed_signal
from ui.widgets.message_bubble import ChatItem, MessageBubble
from ui.widgets.system_notice import SystemNotice

MAX_MESSAGE_CHARS = 4000


def validate_endpoint(endpoint_str: str) -> tuple[bool, str]:
    """驗證 IPv4:Port 或 [IPv6]:Port 格式，並回傳友善提示。"""
    s = endpoint_str.strip()
    if not s:
        return False, "請輸入目標節點的 IP 與埠號。"

    ipv6_match = re.fullmatch(r"\[([^\]]+)\]:(\d{1,5})", s)
    if ipv6_match:
        host, port_str = ipv6_match.group(1), ipv6_match.group(2)
        try:
            ip_obj = ipaddress.ip_address(host)
            if ip_obj.version != 6:
                return False, "中括號內必須為有效的 IPv6 位址。"
        except ValueError:
            return False, "IPv6 位址格式無效，範例：[2001:db8::1]:50000"
        port = int(port_str)
        if not (1 <= port <= 65535):
            return False, "埠號必須介於 1 到 65535 之間。"
        return True, ""

    if ":" in s and not s.startswith("["):
        parts = s.rsplit(":", 1)
        if len(parts) == 2:
            host, port_str = parts
            try:
                ip_obj = ipaddress.ip_address(host)
                if ip_obj.version != 4:
                    return False, "IPv6 位址請使用中括號包覆，例如：[fe80::1]:50000"
            except ValueError:
                return False, "IPv4 位址格式無效，範例：192.168.1.10:50000"
            if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
                return False, "埠號必須介於 1 到 65535 之間。"
            return True, ""

    return False, "格式錯誤，請輸入 IPv4:Port（如 192.168.1.10:50000）或 [IPv6]:Port。"


class IpConnectDialog(QDialog):
    """點擊輸入列左側 '...' 選單開啟的手動 IP 直連視窗。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("跨網段手動直連節點")
        self.setMinimumWidth(380)
        self.endpoint_value = ""
        self._init_ui()
        self.apply_theme(current_theme())

    def apply_theme(self, theme_name: str) -> None:
        p = get_palette(theme_name)
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p["bg_elevated"]};
                color: {p["text_primary"]};
            }}
            QLabel {{
                color: {p["text_primary"]};
                background-color: transparent;
            }}
            QLineEdit {{
                background-color: {p["bg_app"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 8px 10px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border: 1px solid {p["accent"]};
            }}
            """
        )
        self.desc.setStyleSheet(f"color: {p['text_secondary']}; font-size: 13px;")
        self.error_label.setStyleSheet(f"color: {p['error_text']}; font-size: 12px;")
        self.ok_btn.setStyleSheet(
            f"background-color: {p['accent']}; color: #FFFFFF; padding: 6px 14px; border-radius: 6px;"
        )
        self.cancel_btn.setStyleSheet(
            f"background-color: {p['bg_hover']}; color: {p['text_primary']}; padding: 6px 14px; border-radius: 6px;"
        )

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.desc = QLabel(
            "請輸入目標節點的位址與埠號：\n"
            "• IPv4 範例：192.168.1.25:50000\n"
            "• IPv6 範例：[2001:db8::1]:50000\n"
            "（若目前環境不支援 IPv6 路由，請優先使用 IPv4 位址連線）"
        )
        self.desc.setWordWrap(True)
        layout.addWidget(self.desc)

        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("例如：192.168.1.25:50000 或 [fe80::1]:50000")
        layout.addWidget(self.input_edit)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn.setText("發起連線")
        self.cancel_btn.setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        raw = self.input_edit.text().strip()
        ok, err_msg = validate_endpoint(raw)
        if not ok:
            self.error_label.setText(err_msg)
            self.error_label.show()
            return
        self.endpoint_value = raw
        self.accept()


class MessageInputEdit(QTextEdit):
    """支援 Enter 送出、Shift+Enter 換行的多行輸入框。"""

    send_triggered = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                event.accept()
                self.send_triggered.emit()
                return
        super().keyPressEvent(event)


class ChatView(QWidget):
    """聊天室主畫面（成員 C 負責）。"""

    send_message_requested = Signal(str)
    connect_peer_requested = Signal(str)
    open_settings_requested = Signal()
    leave_room_requested = Signal()
    theme_toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._room_id = "nuk-cs-room"
        self._port = 50000
        self._local_name = "Me"
        self._local_avatar_path: str | None = None
        self._init_ui()
        self.apply_theme(current_theme())
        theme_changed_signal().connect(self.apply_theme)

    def apply_theme(self, theme_name: str) -> None:
        p = get_palette(theme_name)
        is_dark = p["mode"] == "dark"

        self.setStyleSheet(f"background-color: {p['bg_app']};")
        self.top_bar.setStyleSheet(
            f"QFrame {{ background-color: {p['bg_surface']}; border-bottom: 1px solid {p['border_subtle']}; }}"
        )
        self.room_title_label.setStyleSheet(
            f"border: none; color: {p['text_primary']}; font-size: 15px; font-weight: 700;"
        )
        self.net_status_label.setStyleSheet(
            f"border: none; color: {p['text_muted']}; font-size: 12px;"
        )

        self.theme_btn.setText("淺色模式" if is_dark else "深色模式")
        self.theme_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p["bg_elevated"]};
                color: {p["text_secondary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton:hover {{ background-color: {p["bg_hover"]}; }}
            """
        )

        self.settings_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p["bg_elevated"]};
                color: {p["text_secondary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton:hover {{ background-color: {p["bg_hover"]}; }}
            """
        )
        self.leave_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p["danger_bg"]};
                color: {p["danger_text"]};
                border: 1px solid {p["danger_border"]};
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background-color: {p["danger_hover"]}; }}
            """
        )

        self.scroll_area.setStyleSheet(f"background-color: {p['bg_app']};")
        self.msg_container.setStyleSheet(f"background-color: {p['bg_app']};")

        self.bottom_bar.setStyleSheet(
            f"QFrame {{ background-color: {p['bg_surface']}; border-top: 1px solid {p['border_subtle']}; }}"
        )
        self.more_btn.setStyleSheet(
            f"""
            QToolButton {{
                background-color: {p["bg_elevated"]};
                color: {p["text_secondary"]};
                border: 1px solid {p["border"]};
                border-radius: 8px;
                font-weight: bold;
            }}
            QToolButton:hover {{ background-color: {p["bg_hover"]}; }}
            QToolButton::menu-indicator {{ image: none; }}
            """
        )
        self.more_menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {p["bg_elevated"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                padding: 4px;
            }}
            QMenu::item:selected {{
                background-color: {p["bg_menu_selected"]};
                color: {p["text_primary"]};
            }}
            """
        )
        self.input_edit.setStyleSheet(
            f"""
            QTextEdit {{
                background-color: {p["bg_elevated"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 14px;
            }}
            QTextEdit:focus {{ border: 1px solid {p["accent"]}; }}
            """
        )
        self.send_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p["accent"]};
                color: #FFFFFF;
                border: none;
                border-radius: 8px;
                font-size: 14px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background-color: {p["accent_hover"]}; }}
            QPushButton:disabled {{ background-color: {p["accent_disabled"]}; }}
            """
        )
        self._update_char_counter()

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. 頂部列
        self.top_bar = QFrame()
        top_layout = QHBoxLayout(self.top_bar)
        top_layout.setContentsMargins(16, 10, 16, 10)
        top_layout.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self.room_title_label = QLabel(f"房間：{self._room_id}")
        self.net_status_label = QLabel(f"本地 UDP 埠：{self._port} | 端對端加密就緒")
        info_col.addWidget(self.room_title_label)
        info_col.addWidget(self.net_status_label)

        top_layout.addLayout(info_col)
        top_layout.addStretch(1)

        self.theme_btn = QPushButton("深色模式")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        top_layout.addWidget(self.theme_btn)

        self.settings_btn = QPushButton("個人設定")
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.clicked.connect(self.open_settings_requested.emit)
        top_layout.addWidget(self.settings_btn)

        self.leave_btn = QPushButton("離開房間")
        self.leave_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.leave_btn.clicked.connect(self.leave_room_requested.emit)
        top_layout.addWidget(self.leave_btn)

        main_layout.addWidget(self.top_bar)

        # 2. 訊息捲動區
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)

        self.msg_container = QWidget()
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.setContentsMargins(0, 12, 0, 16)
        self.msg_layout.setSpacing(6)

        self.scroll_area.setWidget(self.msg_container)
        main_layout.addWidget(self.scroll_area, stretch=1)

        # 3. 底部輸入列
        self.bottom_bar = QFrame()
        bottom_outer = QVBoxLayout(self.bottom_bar)
        bottom_outer.setContentsMargins(14, 8, 14, 10)
        bottom_outer.setSpacing(4)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)

        self.more_btn = QToolButton()
        self.more_btn.setText("•••")
        self.more_btn.setToolTip("更多連線與測試工具")
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setFixedSize(38, 38)

        self.more_menu = QMenu(self.more_btn)
        connect_action = QAction("手動 IP 連線（IPv4 / IPv6）...", self)
        connect_action.triggered.connect(self._open_ip_connect_dialog)
        self.more_menu.addAction(connect_action)
        self.more_btn.setMenu(self.more_menu)
        input_row.addWidget(self.more_btn, alignment=Qt.AlignmentFlag.AlignBottom)

        self.input_edit = MessageInputEdit()
        self.input_edit.setPlaceholderText("輸入訊息（Enter 發送，Shift+Enter 換行）...")
        self.input_edit.setFixedHeight(44)
        self.input_edit.textChanged.connect(self._update_char_counter)
        self.input_edit.send_triggered.connect(self._handle_send_clicked)
        input_row.addWidget(self.input_edit, stretch=1)

        self.send_btn = QPushButton("發送")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setFixedSize(72, 38)
        self.send_btn.clicked.connect(self._handle_send_clicked)
        input_row.addWidget(self.send_btn, alignment=Qt.AlignmentFlag.AlignBottom)

        bottom_outer.addLayout(input_row)

        self.char_count_label = QLabel(f"0 / {MAX_MESSAGE_CHARS}")
        self.char_count_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        bottom_outer.addWidget(self.char_count_label)

        main_layout.addWidget(self.bottom_bar)

    def set_room_context(
        self,
        room_id: str,
        port: int,
        local_name: str,
        local_avatar_path: str | None = None,
        ipv6_available: bool = True,
    ) -> None:
        self._room_id = room_id
        self._port = port
        self._local_name = local_name
        self._local_avatar_path = local_avatar_path

        self.room_title_label.setText(f"房間：{room_id}")
        net_note = "IPv4 / IPv6 雙棧就緒" if ipv6_available else "僅 IPv4 模式（IPv6 不可用）"
        self.net_status_label.setText(f"本地 UDP 埠：{port} | {net_note}")

    def update_local_profile(self, local_name: str, local_avatar_path: str | None) -> None:
        self._local_name = local_name
        self._local_avatar_path = local_avatar_path

    def append_message(self, item: ChatItem, avatar_path: str | None = None) -> None:
        if item.msg_type == "system":
            self.append_system_notice(item.text)
            return

        if item.is_self:
            avatar = avatar_path or self._local_avatar_path
        else:
            avatar = avatar_path or "assets/default_avatar.png"
        bubble = MessageBubble(item=item, avatar_path=avatar)
        self._insert_widget(bubble)

    def append_system_notice(self, text: str) -> None:
        notice = SystemNotice(text=text)
        self._insert_widget(notice)

    def show_error(self, message: str) -> None:
        QMessageBox.warning(self, "連線或訊息提示", message)

    def clear_messages(self) -> None:
        while self.msg_layout.count() > 0:
            child = self.msg_layout.takeAt(0)
            if child and child.widget():
                child.widget().deleteLater()

    def _insert_widget(self, widget: QWidget) -> None:
        self.msg_layout.addWidget(widget)
        QTimer.singleShot(50, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        sb = self.scroll_area.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _update_char_counter(self) -> None:
        p = get_palette(current_theme())
        length = len(self.input_edit.toPlainText())
        self.char_count_label.setText(f"{length} / {MAX_MESSAGE_CHARS}")
        if length > MAX_MESSAGE_CHARS:
            self.char_count_label.setStyleSheet(
                f"border: none; color: {p['error_text']}; font-size: 11px; font-weight: 600;"
            )
            self.send_btn.setEnabled(False)
        else:
            self.char_count_label.setStyleSheet(
                f"border: none; color: {p['text_time']}; font-size: 11px;"
            )
            self.send_btn.setEnabled(True)

    def _handle_send_clicked(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        if len(text) > MAX_MESSAGE_CHARS:
            self.show_error(f"訊息超過 {MAX_MESSAGE_CHARS} 字元上限，請縮短後再發送。")
            return

        self.input_edit.clear()
        self.send_message_requested.emit(text)

    def _open_ip_connect_dialog(self) -> None:
        dialog = IpConnectDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.endpoint_value:
            self.append_system_notice(f"正在嘗試連線至 {dialog.endpoint_value} ...")
            self.connect_peer_requested.emit(dialog.endpoint_value)


if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)
    apply_theme("light")
    view = ChatView()
    view.theme_toggle_requested.connect(
        lambda: apply_theme("dark" if current_theme() == "light" else "light")
    )
    view.setWindowTitle("P2P 加密聊天室 - 成員 C 畫面獨立預覽")
    view.resize(760, 600)
    view.set_room_context(
        room_id="nuk-cs-room",
        port=50000,
        local_name="宏閔",
        ipv6_available=False,
    )

    view.append_system_notice("Alice 加入了聊天室")
    view.append_message(
        ChatItem(
            msg_type="text",
            sender_id="peer_a",
            sender_name="Alice",
            text="嗨！我已經連上房間並完成 X25519 金鑰交換了。",
            timestamp="20:50",
            is_self=False,
        )
    )
    view.append_message(
        ChatItem(
            msg_type="text",
            sender_id="self",
            sender_name="宏閔",
            text="收到！目前這邊測試僅 IPv4 模式也能正常收發加密訊息。",
            timestamp="20:51",
            is_self=True,
        )
    )
    view.append_system_notice("Bob 離開了聊天室（發送金鑰已輪換至 Epoch=2）")

    def _mock_send(msg_text: str) -> None:
        now_str = datetime.now().strftime("%H:%M")
        view.append_message(
            ChatItem(
                msg_type="text",
                sender_id="self",
                sender_name="宏閔",
                text=msg_text,
                timestamp=now_str,
                is_self=True,
            )
        )

    view.send_message_requested.connect(_mock_send)
    view.connect_peer_requested.connect(
        lambda ep: view.append_system_notice(f"[預覽] 已觸發 connect_peer('{ep}')")
    )
    view.open_settings_requested.connect(
        lambda: QMessageBox.information(view, "預覽", "此處將開啟成員 B 製作的個人設定彈窗。")
    )
    view.leave_room_requested.connect(
        lambda: QMessageBox.information(view, "預覽", "此處將呼叫 leave_room() 並切回啟動頁。")
    )

    view.show()
    sys.exit(app.exec())