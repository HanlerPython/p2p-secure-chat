from pathlib import Path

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

from ui.theme import current_theme, get_palette, theme_changed_signal


class SettingsDialog(QDialog):
    """個人設定對話框：設定顯示暱稱與頭像圖片路徑。"""

    def __init__(
        self,
        current_name: str,
        current_avatar: str = "",
        current_theme: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("個人設定")
        self.setMinimumWidth(420)
        self._init_ui(current_name, current_avatar)
        self.apply_theme(current_theme or globals()["current_theme"]())
        theme_changed_signal().connect(self.apply_theme)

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
                padding: 6px 8px;
            }}
            QLineEdit:focus {{
                border: 1px solid {p["accent"]};
            }}
            QPushButton {{
                background-color: {p["bg_hover"]};
                color: {p["text_primary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 6px 12px;
            }}
            QPushButton:hover {{
                background-color: {p["border"]};
            }}
            """
        )
        self._title_label.setStyleSheet(
            f"font-size: 16px; font-weight: 700; color: {p['text_primary']}; background-color: transparent;"
        )
        self._hint_label.setStyleSheet(
            f"color: {p['text_muted']}; font-size: 12px; background-color: transparent;"
        )
        self._save_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {p["accent"]};
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                padding: 6px 16px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: {p["accent_hover"]};
            }}
            """
        )

    def _init_ui(self, current_name: str, current_avatar: str) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(14)

        self._title_label = QLabel("個人設定")
        root_layout.addWidget(self._title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(10)

        self._name_input = QLineEdit(current_name)
        self._name_input.setPlaceholderText("輸入顯示暱稱")
        self._name_input.setMaxLength(32)
        form_layout.addRow("顯示暱稱：", self._name_input)

        avatar_row = QHBoxLayout()
        avatar_row.setSpacing(6)

        self._avatar_input = QLineEdit(current_avatar)
        self._avatar_input.setPlaceholderText("留空則使用預設頭像（assets/default_avatar.png）")
        avatar_row.addWidget(self._avatar_input)

        browse_btn = QPushButton("選擇圖片")
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(self._browse_avatar)
        avatar_row.addWidget(browse_btn)

        form_layout.addRow("頭像圖檔：", avatar_row)
        root_layout.addLayout(form_layout)

        self._hint_label = QLabel(
            "提示：暱稱留空時會保留原本名稱；頭像支援 PNG、JPG、JPEG、WEBP。"
        )
        self._hint_label.setWordWrap(True)
        root_layout.addWidget(self._hint_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        self._save_btn = QPushButton("儲存")
        self._save_btn.setDefault(True)
        self._save_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._save_btn)

        root_layout.addLayout(btn_row)

    def _browse_avatar(self) -> None:
        start_dir = ""
        current_path = self._avatar_input.text().strip()
        if current_path:
            p = Path(current_path)
            start_dir = str(p.parent if p.parent.exists() else "")

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇頭像圖片",
            start_dir,
            "圖片檔案 (*.png *.jpg *.jpeg *.webp);;所有檔案 (*.*)",
        )
        if file_path:
            self._avatar_input.setText(file_path)

    def get_settings(self) -> tuple[str, str]:
        name = self._name_input.text().strip()
        avatar = self._avatar_input.text().strip()
        return name, avatar