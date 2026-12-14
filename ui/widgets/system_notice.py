from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget


class SystemNotice(QWidget):
    """置中顯示的系統事件膠囊元件。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_ui(text)

    def _init_ui(self, text: str) -> None:
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel(text)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMaximumWidth(560)
        label.setMinimumHeight(28)
        label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        label.setStyleSheet(
            """
            QLabel {
                background-color: #E2E8F0;
                color: #334155;
                border-radius: 12px;
                padding: 6px 16px;
                font-size: 12px;
                font-weight: 500;
            }
            """
        )
        layout.addWidget(label)