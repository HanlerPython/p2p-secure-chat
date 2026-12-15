import socket
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.widgets.avatar_label import AvatarLabel, DEFAULT_AVATAR_PATH


class SetupView(QWidget):
    """啟動設定頁面：負責收集使用者頭像、暱稱、房間與網路連線模式設定。"""

    # 按下「進入聊天室」時發送設定字典給 MainWindow
    start_requested = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._avatar_path: Optional[str] = None
        self._mode: str = "lan"  # "lan" 或 "ipv6"
        self._init_ui()
        self._apply_styles()
        self._on_mode_changed("lan")

    def _init_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root_layout.setContentsMargins(24, 24, 24, 24)

        # 中央卡片容器
        card = QFrame()
        card.setObjectName("setupCard")
        card.setFixedWidth(430)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 28, 32, 28)
        card_layout.setSpacing(14)

        # 標題區
        title_label = QLabel("P2P 加密聊天室")
        title_label.setObjectName("titleLabel")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        subtitle_label = QLabel("設定你的身分與連線參數以加入安全通訊")
        subtitle_label.setObjectName("subtitleLabel")
        subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card_layout.addWidget(title_label)
        card_layout.addWidget(subtitle_label)
        card_layout.addSpacing(4)

        # 頭像選擇區
        default_name = socket.gethostname() or "User"
        avatar_box = QVBoxLayout()
        avatar_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_box.setSpacing(8)

        self.avatar_widget = AvatarLabel(
            size=92,
            nickname=default_name,
            clickable=True,
        )
        self.avatar_widget.clicked.connect(self._on_choose_avatar)

        avatar_btn_row = QHBoxLayout()
        avatar_btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_btn_row.setSpacing(8)

        self.choose_avatar_btn = QPushButton("選擇頭像")
        self.choose_avatar_btn.setObjectName("secondaryBtn")
        self.choose_avatar_btn.clicked.connect(self._on_choose_avatar)

        self.reset_avatar_btn = QPushButton("重設預設")
        self.reset_avatar_btn.setObjectName("ghostBtn")
        self.reset_avatar_btn.clicked.connect(self._on_reset_avatar)

        avatar_btn_row.addWidget(self.choose_avatar_btn)
        avatar_btn_row.addWidget(self.reset_avatar_btn)

        avatar_box.addWidget(self.avatar_widget, alignment=Qt.AlignmentFlag.AlignCenter)
        avatar_box.addLayout(avatar_btn_row)
        card_layout.addLayout(avatar_box)
        card_layout.addSpacing(4)

        # 連線模式切換區（分段控制鈕）
        mode_container = QFrame()
        mode_container.setObjectName("modeSwitchBox")
        mode_layout = QHBoxLayout(mode_container)
        mode_layout.setContentsMargins(4, 4, 4, 4)
        mode_layout.setSpacing(4)

        self.lan_mode_btn = QPushButton("同區網連線 (LAN)")
        self.lan_mode_btn.setObjectName("modeBtn")
        self.lan_mode_btn.setCheckable(True)
        self.lan_mode_btn.setChecked(True)
        self.lan_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.ipv6_mode_btn = QPushButton("IPv6 / 節點直連")
        self.ipv6_mode_btn.setObjectName("modeBtn")
        self.ipv6_mode_btn.setCheckable(True)
        self.ipv6_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.lan_mode_btn)
        self.mode_group.addButton(self.ipv6_mode_btn)

        self.lan_mode_btn.clicked.connect(lambda: self._on_mode_changed("lan"))
        self.ipv6_mode_btn.clicked.connect(lambda: self._on_mode_changed("ipv6"))

        mode_layout.addWidget(self.lan_mode_btn)
        mode_layout.addWidget(self.ipv6_mode_btn)
        card_layout.addWidget(mode_container)

        # 模式說明提示文字
        self.mode_hint_label = QLabel("")
        self.mode_hint_label.setObjectName("hintLabel")
        self.mode_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.mode_hint_label)

        # 表單輸入區
        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.nickname_input = QLineEdit()
        self.nickname_input.setText(default_name)
        self.nickname_input.setPlaceholderText("請輸入顯示暱稱")
        self.nickname_input.setMaxLength(24)
        self.nickname_input.textChanged.connect(self._on_nickname_changed)

        self.room_input = QLineEdit()
        self.room_input.setText("nuk-cs-room")
        self.room_input.setPlaceholderText("例如：nuk-cs-room")
        self.room_input.setMaxLength(32)

        self.port_input = QSpinBox()
        self.port_input.setRange(1024, 65535)
        self.port_input.setValue(50000)

        self.peer_label = QLabel("直連節點")
        self.peer_input = QLineEdit()
        self.peer_input.setPlaceholderText("例如：[2001:db8::1]:50001 或 127.0.0.1:50001")

        form_layout.addRow("顯示暱稱", self.nickname_input)
        form_layout.addRow("房間識別碼", self.room_input)
        form_layout.addRow("監聽埠 (UDP)", self.port_input)
        form_layout.addRow(self.peer_label, self.peer_input)

        card_layout.addLayout(form_layout)

        # 錯誤提示標籤（預設隱藏）
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        card_layout.addWidget(self.error_label)

        card_layout.addSpacing(4)

        # 啟動按鈕
        self.start_btn = QPushButton("進入聊天室")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setFixedHeight(42)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self._on_submit)
        self.nickname_input.returnPressed.connect(self._on_submit)
        self.peer_input.returnPressed.connect(self._on_submit)

        card_layout.addWidget(self.start_btn)
        root_layout.addWidget(card)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            SetupView {
                background-color: #181825;
                font-family: "Microsoft JhengHei", sans-serif;
            }
            QFrame#setupCard {
                background-color: #1E1E2E;
                border: 1px solid #313244;
                border-radius: 16px;
            }
            QFrame#modeSwitchBox {
                background-color: #11111B;
                border: 1px solid #313244;
                border-radius: 10px;
            }
            QPushButton#modeBtn {
                background-color: transparent;
                color: #A6ADC8;
                border: none;
                border-radius: 7px;
                padding: 7px 10px;
                font-size: 12px;
                font-weight: bold;
            }
            QPushButton#modeBtn:hover {
                color: #CDD6F4;
            }
            QPushButton#modeBtn:checked {
                background-color: #313244;
                color: #89B4FA;
            }
            QLabel {
                color: #CDD6F4;
                font-size: 13px;
            }
            QLabel#titleLabel {
                color: #FFFFFF;
                font-size: 22px;
                font-weight: bold;
            }
            QLabel#subtitleLabel {
                color: #A6ADC8;
                font-size: 12px;
            }
            QLabel#hintLabel {
                color: #89B4FA;
                font-size: 11px;
            }
            QLabel#errorLabel {
                color: #F38BA8;
                font-size: 12px;
            }
            QLineEdit, QSpinBox {
                background-color: #11111B;
                color: #CDD6F4;
                border: 1px solid #313244;
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 13px;
                min-width: 215px;
            }
            QLineEdit:focus, QSpinBox:focus {
                border: 1px solid #89B4FA;
            }
            QPushButton#primaryBtn {
                background-color: #89B4FA;
                color: #11111B;
                border: none;
                border-radius: 8px;
                font-size: 14px;
                font-weight: bold;
            }
            QPushButton#primaryBtn:hover {
                background-color: #B4BEFE;
            }
            QPushButton#primaryBtn:pressed {
                background-color: #74C7EC;
            }
            QPushButton#secondaryBtn {
                background-color: #313244;
                color: #CDD6F4;
                border: none;
                border-radius: 6px;
                padding: 5px 12px;
                font-size: 12px;
            }
            QPushButton#secondaryBtn:hover {
                background-color: #45475A;
            }
            QPushButton#ghostBtn {
                background-color: transparent;
                color: #A6ADC8;
                border: 1px solid #313244;
                border-radius: 6px;
                padding: 5px 12px;
                font-size: 12px;
            }
            QPushButton#ghostBtn:hover {
                color: #CDD6F4;
                border-color: #45475A;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                width: 0px;
                border: none;
            }
            """
        )

    def _on_mode_changed(self, mode: str) -> None:
        self._mode = mode
        if self.error_label.isVisible():
            self.error_label.hide()

        if mode == "lan":
            self.lan_mode_btn.setChecked(True)
            self.mode_hint_label.setText("自動透過 UDP 廣播探索同一區域網路內的房間成員")
            self.peer_label.hide()
            self.peer_input.hide()
        else:
            self.ipv6_mode_btn.setChecked(True)
            self.mode_hint_label.setText("向指定的 IPv6 或 IPv4 節點發起點對點安全連線")
            self.peer_label.show()
            self.peer_input.show()
            self.peer_input.setFocus()

    def _on_nickname_changed(self, text: str) -> None:
        self.avatar_widget.set_nickname(text)
        if self.error_label.isVisible():
            self.error_label.hide()

    def _on_choose_avatar(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇個人頭像",
            "",
            "圖片檔案 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path and self.avatar_widget.set_image(path):
            self._avatar_path = path

    def _on_reset_avatar(self) -> None:
        self._avatar_path = None
        if DEFAULT_AVATAR_PATH.is_file():
            self.avatar_widget.set_image(str(DEFAULT_AVATAR_PATH))
        else:
            self.avatar_widget.set_image(None)

    @staticmethod
    def _is_valid_endpoint(endpoint: str) -> bool:
        """驗證 IPv4:Port 或 [IPv6]:Port 格式是否合法。"""
        if endpoint.startswith("["):
            if "]:" not in endpoint:
                return False
            host_part, port_part = endpoint.rsplit("]:", 1)
            host = host_part[1:]
        else:
            if endpoint.count(":") != 1:
                return False
            host, port_part = endpoint.split(":", 1)

        if not host or not port_part.isdigit():
            return False
        port_num = int(port_part)
        return 1 <= port_num <= 65535

    def _on_submit(self) -> None:
        nickname = self.nickname_input.text().strip()
        room_id = self.room_input.text().strip()
        port = self.port_input.value()
        peer_addr = self.peer_input.text().strip()

        if not nickname:
            self._show_error("請輸入顯示暱稱後再繼續")
            self.nickname_input.setFocus()
            return

        if not room_id:
            self._show_error("請輸入房間識別碼")
            self.room_input.setFocus()
            return

        if self._mode == "ipv6":
            if not peer_addr:
                self._show_error("直連模式下請輸入目標節點位址（例如 [::1]:50001 或 127.0.0.1:50001）")
                self.peer_input.setFocus()
                return
            if not self._is_valid_endpoint(peer_addr):
                self._show_error("節點位址格式錯誤，請使用 [IPv6]:Port 或 IPv4:Port")
                self.peer_input.setFocus()
                return

        self.error_label.hide()
        config = {
            "nickname": nickname,
            "room_id": room_id,
            "port": port,
            "mode": self._mode,
            "peer_addr": peer_addr if self._mode == "ipv6" else None,
            "avatar_path": self._avatar_path,
        }
        self.start_requested.emit(config)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()