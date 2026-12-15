from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage, QInputMethodEvent, QKeyEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import apply_theme, current_theme, get_palette, theme_changed_signal
from ui.widgets.message_bubble import MessageBubble

try:
    from core.models import ChatItem
except ImportError:

    @dataclass
    class ChatItem:  # type: ignore[no-redef]
        msg_type: str
        sender_id: str
        sender_name: str
        text: str
        timestamp: str
        is_self: bool
        image_path: str = ""


MAX_TEXT_CHARS = 4000
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


class _MessageInputEdit(QPlainTextEdit):
    """支援 Enter 發送、Shift+Enter 換行、Ctrl+V 貼上截圖，並修正 IME 組字時 placeholder 重疊的輸入框。"""

    submit_requested = Signal()
    image_pasted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._saved_placeholder = ""

    def setPlaceholderText(self, placeholderText: str) -> None:
        self._saved_placeholder = placeholderText
        super().setPlaceholderText(placeholderText)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        super().inputMethodEvent(event)
        if event.preeditString() or not self.document().isEmpty():
            if self.placeholderText():
                super().setPlaceholderText("")
        else:
            if not self.placeholderText() and self._saved_placeholder:
                super().setPlaceholderText(self._saved_placeholder)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
            else:
                event.accept()
                self.submit_requested.emit()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source: QMimeData) -> None:
        if source.hasUrls():
            for url in source.urls():
                if url.isLocalFile():
                    local_path = Path(url.toLocalFile())
                    if local_path.suffix.lower() in SUPPORTED_IMAGE_EXTS and local_path.is_file():
                        self.image_pasted.emit(str(local_path))
                        return

        if source.hasImage():
            image_obj = source.imageData()
            if isinstance(image_obj, QImage) and not image_obj.isNull():
                cache_dir = Path(".image_cache")
                cache_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                temp_path = cache_dir / f"clipboard_{stamp}.png"
                if image_obj.save(str(temp_path), "PNG"):
                    self.image_pasted.emit(str(temp_path))
                    return

        super().insertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        if source.hasUrls():
            for url in source.urls():
                if url.isLocalFile():
                    local_path = Path(url.toLocalFile())
                    if local_path.suffix.lower() in SUPPORTED_IMAGE_EXTS and local_path.is_file():
                        self.image_pasted.emit(str(local_path))
                        return

        if source.hasImage():
            image_obj = source.imageData()
            if isinstance(image_obj, QImage) and not image_obj.isNull():
                cache_dir = Path(".image_cache")
                cache_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                temp_path = cache_dir / f"clipboard_{stamp}.png"
                if image_obj.save(str(temp_path), "PNG"):
                    self.image_pasted.emit(str(temp_path))
                    return

        super().insertFromMimeData(source)


class ChatView(QWidget):
    """P2P 聊天室主畫面：支援純文字與最大 10 MB 圖片傳送。"""

    send_message_requested = Signal(str)
    send_image_requested = Signal(str)
    connect_peer_requested = Signal(str)
    theme_toggle_requested = Signal()
    leave_requested = Signal()
    leave_room_requested = Signal()
    settings_requested = Signal()
    open_settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._room_id = "nuk-cs-room"
        self._port = 50000
        self._local_name = "User"
        self._local_avatar_path: str | None = None
        self._ipv6_available = True
        self._applying_theme = False

        self.setAcceptDrops(True)
        self._init_ui()
        self.apply_theme(current_theme())
        theme_changed_signal().connect(self.apply_theme)

    def _init_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 頂部狀態與功能列
        self._header_bar = QFrame()
        self._header_bar.setFixedHeight(64)
        header_layout = QHBoxLayout(self._header_bar)
        header_layout.setContentsMargins(20, 10, 20, 10)
        header_layout.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)

        self._room_title_label = QLabel(f"房間：{self._room_id}")
        self._room_subtitle_label = QLabel(
            f"本地 UDP 埠：{self._port} | IPv4 / IPv6 雙棧就緒"
        )
        title_col.addWidget(self._room_title_label)
        title_col.addWidget(self._room_subtitle_label)

        header_layout.addLayout(title_col)
        header_layout.addStretch(1)

        self._theme_btn = QPushButton("淺色模式")
        self._theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme_btn.setFixedHeight(34)
        self._theme_btn.clicked.connect(self._on_toggle_theme)

        self._settings_btn = QPushButton("個人設定")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.setFixedHeight(34)
        self._settings_btn.clicked.connect(self._on_open_settings)

        self._leave_btn = QPushButton("離開房間")
        self._leave_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._leave_btn.setFixedHeight(34)
        self._leave_btn.clicked.connect(self._on_leave_room)

        header_layout.addWidget(self._theme_btn)
        header_layout.addWidget(self._settings_btn)
        header_layout.addWidget(self._leave_btn)

        root_layout.addWidget(self._header_bar)

        # 中央訊息捲動區
        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._messages_container = QWidget()
        self._messages_layout = QVBoxLayout(self._messages_container)
        self._messages_layout.setContentsMargins(8, 16, 8, 16)
        self._messages_layout.setSpacing(10)
        self._messages_layout.addStretch(1)

        self._scroll_area.setWidget(self._messages_container)
        root_layout.addWidget(self._scroll_area, 1)

        # 底部輸入區
        self._footer_bar = QFrame()
        footer_outer = QVBoxLayout(self._footer_bar)
        footer_outer.setContentsMargins(16, 10, 16, 8)
        footer_outer.setSpacing(4)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(10)

        self._more_btn = QPushButton("...")
        self._more_btn.setToolTip("傳送圖片（最大 10 MB）或更多功能")
        self._more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_btn.setFixedSize(44, 44)
        self._more_btn.clicked.connect(self._on_more_clicked)

        self._input_edit = _MessageInputEdit()
        self._input_edit.setPlaceholderText("輸入訊息（Enter 發送，Shift+Enter 換行）...")
        self._input_edit.setFixedHeight(44)
        self._input_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._input_edit.submit_requested.connect(self._on_send_clicked)
        self._input_edit.image_pasted.connect(self._emit_validated_image)
        self._input_edit.textChanged.connect(self._update_char_counter)

        self._send_btn = QPushButton("發送")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setFixedSize(76, 44)
        self._send_btn.clicked.connect(self._on_send_clicked)

        input_row.addWidget(self._more_btn)
        input_row.addWidget(self._input_edit, 1)
        input_row.addWidget(self._send_btn)

        self._char_count_label = QLabel(f"0 / {MAX_TEXT_CHARS}")
        self._char_count_label.setAlignment(Qt.AlignmentFlag.AlignRight)

        footer_outer.addLayout(input_row)
        footer_outer.addWidget(self._char_count_label)

        root_layout.addWidget(self._footer_bar)

    # ------------------------------------------------------------------
    # 公開介面（供 MainWindow 呼叫）
    # ------------------------------------------------------------------

    def configure(self, config: dict) -> None:
        self.set_room_context(
            room_id=str(config.get("room_id", "nuk-cs-room")),
            port=int(config.get("port", 50000)),
            local_name=str(config.get("nickname", "User")),
            local_avatar_path=config.get("avatar_path") or None,
            ipv6_available=True,
        )

    def set_room_context(
        self,
        *,
        room_id: str,
        port: int,
        local_name: str = "User",
        local_avatar_path: str | None = None,
        ipv6_available: bool = True,
    ) -> None:
        self._room_id = room_id
        self._port = port
        self._local_name = local_name
        self._local_avatar_path = local_avatar_path
        self._ipv6_available = ipv6_available

        self._room_title_label.setText(f"房間：{self._room_id}")
        stack_text = "IPv4 / IPv6 雙棧就緒" if ipv6_available else "IPv4 模式"
        self._room_subtitle_label.setText(f"本地 UDP 埠：{self._port} | {stack_text}")

    def update_local_profile(
        self, new_name: str, new_avatar_path: str | None = None
    ) -> None:
        self._local_name = new_name
        self._local_avatar_path = new_avatar_path or None

    def clear_messages(self) -> None:
        while self._messages_layout.count() > 1:
            item = self._messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def append_message(self, item: ChatItem, avatar_path: str | None = None) -> None:
        resolved_avatar = (
            self._local_avatar_path if item.is_self else avatar_path
        )
        bubble = MessageBubble(item=item, avatar_path=resolved_avatar, parent=self._messages_container)
        insert_pos = max(0, self._messages_layout.count() - 1)
        self._messages_layout.insertWidget(insert_pos, bubble)
        self._schedule_scroll_bottom()

    def append_system_notice(self, text: str) -> None:
        wrapper = QWidget(self._messages_container)
        wrapper.setStyleSheet("background-color: transparent;")
        row = QHBoxLayout(wrapper)
        row.setContentsMargins(16, 4, 16, 4)

        pill = QLabel(text)
        pill.setWordWrap(True)
        pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pill.setMaximumWidth(280)
        pill.setStyleSheet(
            """
            QLabel {
                background-color: #E2E8F0;
                color: #1E293B;
                border-radius: 12px;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: 500;
            }
            """
        )

        row.addStretch(1)
        row.addWidget(pill)
        row.addStretch(1)

        insert_pos = max(0, self._messages_layout.count() - 1)
        self._messages_layout.insertWidget(insert_pos, wrapper)
        self._schedule_scroll_bottom()

    # ------------------------------------------------------------------
    # 事件與互動邏輯
    # ------------------------------------------------------------------

    def _schedule_scroll_bottom(self) -> None:
        QTimer.singleShot(15, self._scroll_to_bottom)
        QTimer.singleShot(80, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        bar = self._scroll_area.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _update_char_counter(self) -> None:
        length = len(self._input_edit.toPlainText())
        self._char_count_label.setText(f"{length} / {MAX_TEXT_CHARS}")
        if length > MAX_TEXT_CHARS:
            self._char_count_label.setStyleSheet("color: #EF4444; font-size: 11px; font-weight: 600;")
        else:
            p = get_palette(current_theme())
            self._char_count_label.setStyleSheet(
                f"color: {p.get('text_muted', '#94A3B8')}; font-size: 11px;"
            )

    def _on_send_clicked(self) -> None:
        text = self._input_edit.toPlainText()
        if not text.strip():
            return
        if len(text) > MAX_TEXT_CHARS:
            QMessageBox.warning(
                self,
                "訊息過長",
                f"文字訊息上限為 {MAX_TEXT_CHARS} 字元（目前 {len(text)} 字）。",
            )
            return
        self._input_edit.clear()
        self._input_edit.verticalScrollBar().setValue(0)
        self._input_edit.horizontalScrollBar().setValue(0)
        self._input_edit.ensureCursorVisible()
        self.send_message_requested.emit(text)

    def _on_more_clicked(self) -> None:
        menu = QMenu(self)
        send_img_action = menu.addAction("傳送圖片（最大 10 MB）...")
        clear_action = menu.addAction("清空目前畫面訊息")

        action = menu.exec(
            self._more_btn.mapToGlobal(self._more_btn.rect().topLeft())
        )
        if action == send_img_action:
            self._on_select_image()
        elif action == clear_action:
            self.clear_messages()

    def _on_select_image(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇要傳送的圖片（最大 10 MB）",
            "",
            "圖片檔案 (*.png *.jpg *.jpeg *.webp *.gif *.bmp)",
        )
        if file_path:
            self._emit_validated_image(file_path)

    def _emit_validated_image(self, file_path: str) -> None:
        path = Path(file_path)
        if not path.is_file():
            return
        size = path.stat().st_size
        if size == 0:
            QMessageBox.warning(self, "檔案無效", "圖片檔案為空，無法發送。")
            return
        if size > MAX_IMAGE_BYTES:
            mb = size / (1024 * 1024)
            QMessageBox.warning(
                self,
                "檔案過大",
                f"圖片大小為 {mb:.2f} MB，超過 10 MB 上限，請重新選擇。",
            )
            return
        self.send_image_requested.emit(str(path))

    def _on_toggle_theme(self) -> None:
        self.theme_toggle_requested.emit()

    def _on_open_settings(self) -> None:
        self.settings_requested.emit()
        self.open_settings_requested.emit()

    def _on_leave_room(self) -> None:
        self.leave_requested.emit()
        self.leave_room_requested.emit()

    # ------------------------------------------------------------------
    # 拖曳圖片進視窗傳送
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in SUPPORTED_IMAGE_EXTS:
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    path = Path(url.toLocalFile())
                    if path.suffix.lower() in SUPPORTED_IMAGE_EXTS and path.is_file():
                        event.acceptProposedAction()
                        self._emit_validated_image(str(path))
                        return
        super().dropEvent(event)

    # ------------------------------------------------------------------
    # 主題套用（不覆寫 changeEvent 避免 PaletteChange 無限遞迴）
    # ------------------------------------------------------------------

    def apply_theme(self, theme_name: str) -> None:
        if self._applying_theme:
            return
        self._applying_theme = True
        try:
            p = get_palette(theme_name)
            is_dark = theme_name == "dark"

            bg_main = p.get("bg_app") or ("#0F172A" if is_dark else "#FFFFFF")
            bg_bar = p.get("bg_surface") or ("#1E293B" if is_dark else "#F8FAFC")
            bg_input = p.get("bg_elevated") or ("#1E293B" if is_dark else "#FFFFFF")
            border_col = p.get("border") or ("#475569" if is_dark else "#CBD5E1")
            text_primary = p.get("text_primary") or ("#F8FAFC" if is_dark else "#0F172A")
            text_muted = p.get("text_muted") or "#94A3B8"
            accent = p.get("accent") or ("#3B82F6" if is_dark else "#2563EB")

            self._theme_btn.setText("淺色模式" if is_dark else "深色模式")

            self.setStyleSheet(f"background-color: {bg_main};")
            self._header_bar.setStyleSheet(
                f"""
                QFrame {{
                    background-color: {bg_bar};
                    border-bottom: 1px solid {border_col};
                }}
                """
            )
            self._room_title_label.setStyleSheet(
                f"color: {text_primary}; font-size: 16px; font-weight: 700; border: none;"
            )
            self._room_subtitle_label.setStyleSheet(
                f"color: {text_muted}; font-size: 12px; border: none;"
            )

            btn_bg = "#1E293B" if is_dark else "#F1F5F9"
            btn_hover = "#334155" if is_dark else "#E2E8F0"
            common_btn_style = f"""
                QPushButton {{
                    background-color: {btn_bg};
                    color: {text_primary};
                    border: 1px solid {border_col};
                    border-radius: 8px;
                    padding: 0 14px;
                    font-size: 13px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background-color: {btn_hover};
                }}
            """
            self._theme_btn.setStyleSheet(common_btn_style)
            self._settings_btn.setStyleSheet(common_btn_style)

            leave_bg = "#3F1D24" if is_dark else "#FEE2E2"
            leave_fg = "#FCA5A5" if is_dark else "#DC2626"
            leave_hover = "#7F1D1D" if is_dark else "#FECACA"
            self._leave_btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: {leave_bg};
                    color: {leave_fg};
                    border: 1px solid {leave_hover};
                    border-radius: 8px;
                    padding: 0 14px;
                    font-size: 13px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background-color: {leave_hover};
                }}
                """
            )

            self._scroll_area.setStyleSheet(f"background-color: {bg_main}; border: none;")
            self._messages_container.setStyleSheet(f"background-color: {bg_main};")

            self._footer_bar.setStyleSheet(
                f"""
                QFrame {{
                    background-color: {bg_bar};
                    border-top: 1px solid {border_col};
                }}
                """
            )
            self._more_btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: {bg_input};
                    color: {text_primary};
                    border: 1px solid {border_col};
                    border-radius: 10px;
                    font-size: 16px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: {btn_hover};
                }}
                """
            )
            self._input_edit.setStyleSheet(
                f"""
                QPlainTextEdit {{
                    background-color: {bg_input};
                    color: {text_primary};
                    border: 1px solid {border_col};
                    border-radius: 10px;
                    padding: 9px 12px;
                    font-size: 14px;
                }}
                QPlainTextEdit:focus {{
                    border: 1px solid {accent};
                }}
                """
            )
            self._send_btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: {accent};
                    color: #FFFFFF;
                    border: none;
                    border-radius: 10px;
                    font-size: 14px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: #2563EB;
                }}
                """
            )
            self._update_char_counter()
        finally:
            self._applying_theme = False