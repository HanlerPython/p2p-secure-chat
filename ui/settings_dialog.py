from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    current_theme as get_current_theme,
    get_palette,
    theme_changed_signal,
)
from ui.widgets.avatar_label import AvatarLabel, DEFAULT_AVATAR_PATH


class SettingsDialog(QDialog):
    """聊天室內的個人設定彈窗：允許在不中斷連線的情況下修改暱稱與頭像。"""

    def __init__(
        self,
        current_config: dict | str,
        current_avatar: str = "",
        current_theme: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        # 相容成員 C 傳入 (current_name, current_avatar, ...) 與成員 B 傳入 (current_config_dict, parent)
        if isinstance(current_config, dict):
            actual_parent = current_avatar if isinstance(current_avatar, QWidget) else parent
            super().__init__(actual_parent)
            self._config = dict(current_config)
        else:
            super().__init__(parent)
            self._config = {
                "nickname": current_config,
                "avatar_path": current_avatar or None,
            }

        self._avatar_path: Optional[str] = self._config.get("avatar_path") or None

        self.setWindowTitle("個人設定")
        self.setFixedWidth(380)
        self.setModal(True)

        self._init_ui()
        resolved_theme = current_theme if current_theme is not None else get_current_theme()
        self.apply_theme(resolved_theme)
        theme_changed_signal().connect(self.apply_theme)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("編輯個人資料")
        title.setObjectName("dialogTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        # 頭像預覽與更換區
        current_name = self._config.get("nickname", "User")
        self.avatar_widget = AvatarLabel(
            size=88,
            nickname=current_name,
            image_path=self._avatar_path,
            clickable=True,
        )
        self.avatar_widget.clicked.connect(self._on_choose_avatar)

        avatar_btn_row = QHBoxLayout()
        avatar_btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_btn_row.setSpacing(8)

        self.choose_btn = QPushButton("更換頭像")
        self.choose_btn.setObjectName("secondaryBtn")
        self.choose_btn.clicked.connect(self._on_choose_avatar)

        self.reset_btn = QPushButton("恢復預設")
        self.reset_btn.setObjectName("ghostBtn")
        self.reset_btn.clicked.connect(self._on_reset_avatar)

        avatar_btn_row.addWidget(self.choose_btn)
        avatar_btn_row.addWidget(self.reset_btn)

        layout.addWidget(self.avatar_widget, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addLayout(avatar_btn_row)

        # 表單區
        form = QFormLayout()
        form.setSpacing(12)

        self.nickname_input = QLineEdit(current_name)
        self.nickname_input.setMaxLength(32)
        self.nickname_input.setPlaceholderText("請輸入顯示暱稱")
        self.nickname_input.textChanged.connect(self._on_nickname_changed)

        room_value = QLabel(str(self._config.get("room_id", "-")))
        room_value.setObjectName("readonlyValue")

        port_value = QLabel(str(self._config.get("port", "-")))
        port_value.setObjectName("readonlyValue")

        form.addRow("顯示暱稱", self.nickname_input)
        form.addRow("目前房間", room_value)
        form.addRow("本地埠號", port_value)

        layout.addLayout(form)

        # 錯誤提示
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        # 底部確認 / 取消按鈕
        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("ghostBtn")
        self.cancel_btn.setFixedHeight(36)
        self.cancel_btn.clicked.connect(self.reject)

        self.save_btn = QPushButton("儲存變更")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setFixedHeight(36)
        self.save_btn.clicked.connect(self._on_save)

        action_row.addWidget(self.cancel_btn)
        action_row.addWidget(self.save_btn)
        layout.addLayout(action_row)

    def apply_theme(self, theme_name: str) -> None:
        p = get_palette(theme_name)
        self.setStyleSheet(
            f"""
            SettingsDialog {{
                background-color: {p["bg_elevated"]};
                font-family: "Microsoft JhengHei", sans-serif;
            }}
            QLabel {{
                color: {p["text_secondary"]};
                background-color: transparent;
                font-size: 13px;
            }}
            QLabel#dialogTitle {{
                color: {p["text_primary"]};
                font-size: 18px;
                font-weight: bold;
            }}
            QLabel#readonlyValue {{
                color: {p["text_muted"]};
                padding: 4px 0;
            }}
            QLabel#errorLabel {{
                color: {p["error_text"]};
                font-size: 12px;
            }}
            QLineEdit {{
                background-color: {p["bg_app"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                border-radius: 8px;
                padding: 7px 10px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border: 1px solid {p["accent"]};
            }}
            QPushButton#primaryBtn {{
                background-color: {p["accent"]};
                color: #FFFFFF;
                border: none;
                border-radius: 8px;
                font-size: 13px;
                font-weight: bold;
            }}
            QPushButton#primaryBtn:hover {{
                background-color: {p["accent_hover"]};
            }}
            QPushButton#secondaryBtn {{
                background-color: {p["bg_hover"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 5px 12px;
                font-size: 12px;
            }}
            QPushButton#secondaryBtn:hover {{
                background-color: {p["border_subtle"]};
            }}
            QPushButton#ghostBtn {{
                background-color: transparent;
                color: {p["text_muted"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 5px 12px;
                font-size: 12px;
            }}
            QPushButton#ghostBtn:hover {{
                color: {p["text_primary"]};
                background-color: {p["bg_hover"]};
            }}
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
        self._avatar_path = None
        if DEFAULT_AVATAR_PATH.is_file():
            self.avatar_widget.set_image(str(DEFAULT_AVATAR_PATH))
        else:
            self.avatar_widget.set_image(None)

    def _on_save(self) -> None:
        nickname = self.nickname_input.text().strip()
        if not nickname:
            self.error_label.setText("暱稱不能為空白")
            self.error_label.show()
            self.nickname_input.setFocus()
            return

        self._config["nickname"] = nickname
        self._config["avatar_path"] = self._avatar_path
        self.accept()

    def get_updated_config(self) -> dict:
        """供成員 B 的 MainWindow 取得更新後的設定字典。"""
        return dict(self._config)

    def get_settings(self) -> tuple[str, str]:
        """相容成員 C 的 ChatView 呼叫介面：(nickname, avatar_path)。"""
        return (
            self._config.get("nickname", ""),
            self._config.get("avatar_path") or "",
        )