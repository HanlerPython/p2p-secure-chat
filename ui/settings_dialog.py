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


class SettingsDialog(QDialog):
    """個人設定對話框：設定顯示暱稱與頭像圖片路徑。"""

    def __init__(
        self,
        current_name: str,
        current_avatar: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("個人設定")
        self.setMinimumWidth(420)
        self._init_ui(current_name, current_avatar)

        self.setStyleSheet(
            """
            QDialog {
                background-color: #FFFFFF;
                color: #0F172A;
            }
            QLabel {
                color: #0F172A;
                background-color: transparent;
            }
            QLineEdit {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 6px 8px;
            }
            QLineEdit:focus {
                border: 1px solid #2563EB;
            }
            QPushButton {
                background-color: #F1F5F9;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 6px 12px;
            }
            QPushButton:hover {
                background-color: #E2E8F0;
            }
            """
        )

    def _init_ui(self, current_name: str, current_avatar: str) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(14)

        title_label = QLabel("個人設定")
        title_label.setStyleSheet("font-size: 16px; font-weight: 700; color: #0F172A;")
        root_layout.addWidget(title_label)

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

        hint_label = QLabel("提示：暱稱留空時會保留原本名稱；頭像支援 PNG、JPG、JPEG、WEBP。")
        hint_label.setStyleSheet("color: #64748B; font-size: 12px;")
        hint_label.setWordWrap(True)
        root_layout.addWidget(hint_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("儲存")
        save_btn.setDefault(True)
        save_btn.setStyleSheet(
            """
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                padding: 6px 16px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            """
        )
        save_btn.clicked.connect(self.accept)
        btn_row.addWidget(save_btn)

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