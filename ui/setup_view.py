import socket
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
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

from ui.widgets.avatar_label import AvatarLabel


class SetupView(QWidget):
    """啟動設定頁面：負責收集使用者頭像、暱稱、房間與網路連線設定。"""

    # 按下「進入聊天室」時發送設定字典給 MainWindow
    start_requested = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)  # <--- 加上這一行！
        self._avatar_path: Optional[str] = None
        self._init_ui()
        self._apply_styles()

    def _init_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root_layout.setContentsMargins(24, 24, 24, 24)

        # 中央卡片容器
        card = QFrame()
        card.setObjectName("setupCard")
        card.setFixedWidth(420)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 32, 32, 32)
        card_layout.setSpacing(16)

        # 標題區
        title_label = QLabel("P2P 加密聊天室")
        title_label.setObjectName("titleLabel")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        subtitle_label = QLabel("設定你的身分與連線參數以加入安全通訊")
        subtitle_label.setObjectName("subtitleLabel")
        subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card_layout.addWidget(title_label)
        card_layout.addWidget(subtitle_label)
        card_layout.addSpacing(8)

        # 頭像選擇區
        default_name = socket.gethostname() or "User"
        avatar_box = QVBoxLayout()
        avatar_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_box.setSpacing(8)

        self.avatar_widget = AvatarLabel(
            size=96,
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

        self.peer_input = QLineEdit()
        self.peer_input.setPlaceholderText("選填，例如：127.0.0.1:50001")

        form_layout.addRow("顯示暱稱", self.nickname_input)
        form_layout.addRow("房間識別碼", self.room_input)
        form_layout.addRow("監聽埠 (UDP)", self.port_input)
        form_layout.addRow("直連節點", self.peer_input)

        card_layout.addLayout(form_layout)

        # 錯誤提示標籤（預設隱藏）
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
                min-width: 210px;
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
        from ui.widgets.avatar_label import DEFAULT_AVATAR_PATH

        self._avatar_path = None
        if DEFAULT_AVATAR_PATH.is_file():
            self.avatar_widget.set_image(str(DEFAULT_AVATAR_PATH))
        else:
            self.avatar_widget.set_image(None)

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

        if peer_addr and ":" not in peer_addr:
            self._show_error("直連節點格式錯誤，請使用 IP:Port（例如 127.0.0.1:50001）")
            self.peer_input.setFocus()
            return

        self.error_label.hide()
        config = {
            "nickname": nickname,
            "room_id": room_id,
            "port": port,
            "peer_addr": peer_addr or None,
            "avatar_path": self._avatar_path,
        }
        self.start_requested.emit(config)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

# if __name__ == "__main__":
#     import sys
#     from PySide6.QtWidgets import QApplication

#     app = QApplication(sys.argv)
#     view = SetupView()
#     view.setWindowTitle("SetupView 啟動設定頁測試")
#     view.resize(640, 620)
#     view.start_requested.connect(lambda cfg: print("收到啟動設定：", cfg))
#     view.show()
#     sys.exit(app.exec())