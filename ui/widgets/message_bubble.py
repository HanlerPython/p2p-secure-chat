from dataclasses import dataclass
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import current_theme, get_palette, theme_changed_signal

# 對接成員 A 的資料模型（未合併時自動啟用相容定義）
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


# 對接成員 B 的圓形頭像元件（未合併時自動啟用預設頭像繪製）
try:
    from ui.widgets.avatar_label import AvatarLabel
except ImportError:

    class AvatarLabel(QLabel):  # type: ignore[no-redef]
        def __init__(
            self,
            avatar_path: str | None = None,
            fallback_text: str = "?",
            size: int = 38,
            parent: QWidget | None = None,
        ) -> None:
            super().__init__(parent)
            self._size = size
            self._fallback_text = (fallback_text[:1] or "?").upper()
            self.setFixedSize(size, size)
            self.set_avatar(avatar_path)

        def set_avatar(self, avatar_path: str | None) -> None:
            scale_factor = 3
            hi_size = self._size * scale_factor
            canvas = QPixmap(hi_size, hi_size)
            canvas.fill(Qt.GlobalColor.transparent)

            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            clip = QPainterPath()
            clip.addEllipse(1.5, 1.5, hi_size - 3.0, hi_size - 3.0)
            painter.setClipPath(clip)

            loaded = QPixmap(avatar_path) if avatar_path and Path(avatar_path).exists() else QPixmap()
            if not loaded.isNull():
                scaled = loaded.scaled(
                    hi_size,
                    hi_size,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = (hi_size - scaled.width()) // 2
                y = (hi_size - scaled.height()) // 2
                painter.drawPixmap(x, y, scaled)
            else:
                painter.fillRect(0, 0, hi_size, hi_size, QColor("#64748B"))
                painter.setPen(QColor("#FFFFFF"))
                font = painter.font()
                font.setBold(True)
                font.setPointSize(max(10, (hi_size // 3)))
                painter.setFont(font)
                painter.drawText(
                    0, 0, hi_size, hi_size, Qt.AlignmentFlag.AlignCenter, self._fallback_text
                )
            painter.end()

            final_pixmap = canvas.scaled(
                self._size,
                self._size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.setPixmap(final_pixmap)


_LONG_UNBROKEN_RE = re.compile(r"[^\s]{36,}")
_COLLAPSE_CHAR_THRESHOLD = 600
_COLLAPSE_LINE_THRESHOLD = 12
_PREVIEW_CHAR_LIMIT = 450
_PREVIEW_LINE_LIMIT = 8
_MAX_WIDGET_HEIGHT = 16777215


def _format_wrappable_text(text: str, step: int = 36) -> str:
    def _insert_breaks(match: re.Match[str]) -> str:
        token = match.group(0)
        return "\n".join(token[i : i + step] for i in range(0, len(token), step))

    return _LONG_UNBROKEN_RE.sub(_insert_breaks, text)


def _should_collapse(text: str) -> bool:
    if len(text) > _COLLAPSE_CHAR_THRESHOLD:
        return True
    lines = text.splitlines()
    if len(lines) > _COLLAPSE_LINE_THRESHOLD:
        return True
    estimated_lines = sum(max(1, (len(line) + 35) // 36) for line in (lines or [""]))
    return estimated_lines > _COLLAPSE_LINE_THRESHOLD


def _make_preview_text(text: str) -> str:
    lines = text.splitlines()
    if len(lines) > _PREVIEW_LINE_LIMIT:
        text = "\n".join(lines[:_PREVIEW_LINE_LIMIT])
    if len(text) > _PREVIEW_CHAR_LIMIT:
        text = text[:_PREVIEW_CHAR_LIMIT].rstrip()
    return f"{text}..."


class MessageBubble(QWidget):
    """左右雙向對話氣泡元件：本機訊息靠右，他人訊息靠左。"""

    def __init__(
        self,
        item: ChatItem,
        avatar_path: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self._is_collapsible = _should_collapse(item.text)
        self._expanded = False
        self._name_label: QLabel | None = None
        self._toggle_btn: QPushButton | None = None
        self._init_ui(avatar_path)
        self.apply_theme(current_theme())
        theme_changed_signal().connect(self.apply_theme)

    def _displayed_raw_text(self) -> str:
        if self._is_collapsible and not self._expanded:
            return _make_preview_text(self.item.text)
        return self.item.text

    def _apply_bubble_geometry(self, formatted: str) -> None:
        raw_stripped = self._displayed_raw_text().strip()
        is_short_square = (not self._expanded) and ("\n" not in formatted) and (len(raw_stripped) <= 3)

        self._bubble_label.setMinimumHeight(0)
        self._bubble_label.setMaximumHeight(_MAX_WIDGET_HEIGHT)
        self.setMinimumHeight(0)
        self.setMaximumHeight(_MAX_WIDGET_HEIGHT)

        if is_short_square:
            self._bubble_label.setMinimumWidth(44)
            self._bubble_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._bubble_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self._bubble_label.setFixedHeight(42)
        else:
            self._bubble_label.setMinimumWidth(0)
            self._bubble_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self._bubble_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            self._bubble_label.adjustSize()

        self._bubble_label.updateGeometry()
        self.adjustSize()
        self.updateGeometry()
        if not self._expanded:
            self.setFixedHeight(self.sizeHint().height())

        parent_widget = self.parentWidget()
        if parent_widget is not None:
            parent_widget.adjustSize()
            parent_widget.updateGeometry()

    def _toggle_expand(self) -> None:
        self._expanded = not self._expanded
        formatted = _format_wrappable_text(self._displayed_raw_text())
        self._bubble_label.setText(formatted)
        if self._toggle_btn is not None:
            self._toggle_btn.setText("收合" if self._expanded else "展開全部")
        self._apply_bubble_geometry(formatted)

    def apply_theme(self, theme_name: str) -> None:
        p = get_palette(theme_name)
        self.setStyleSheet("background-color: transparent;")
        if self._name_label is not None:
            self._name_label.setStyleSheet(
                f"color: {p['text_muted']}; font-size: 12px; font-weight: 600; padding: 0px;"
            )
        self._time_label.setStyleSheet(f"color: {p['text_time']}; font-size: 11px;")

        if self.item.is_self:
            self._bubble_label.setStyleSheet(
                f"""
                QLabel {{
                    background-color: {p["bubble_self_bg"]};
                    color: {p["bubble_self_text"]};
                    border-radius: 14px;
                    border-bottom-right-radius: 6px;
                    padding: 10px 14px;
                    font-size: 14px;
                }}
                """
            )
        else:
            self._bubble_label.setStyleSheet(
                f"""
                QLabel {{
                    background-color: {p["bubble_peer_bg"]};
                    color: {p["bubble_peer_text"]};
                    border: 1px solid {p["bubble_peer_border"]};
                    border-radius: 14px;
                    border-bottom-left-radius: 6px;
                    padding: 10px 14px;
                    font-size: 14px;
                }}
                """
            )

        if self._toggle_btn is not None:
            self._toggle_btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: transparent;
                    color: {p["accent"]};
                    border: none;
                    padding: 2px 4px;
                    font-size: 12px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    text-decoration: underline;
                }}
                """
            )

    def _init_ui(self, avatar_path: str | None) -> None:
        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(16, 2, 16, 2)
        root_layout.setSpacing(10)

        resolved_avatar = avatar_path or "assets/default_avatar.png"
        avatar = AvatarLabel(
            avatar_path=resolved_avatar,
            fallback_text=self.item.sender_name,
            size=38,
        )

        content_col = QVBoxLayout()
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(2)

        if not self.item.is_self:
            name_label = QLabel(self.item.sender_name)
            name_label.setFixedHeight(16)
            self._name_label = name_label
            content_col.addWidget(name_label, alignment=Qt.AlignmentFlag.AlignLeft)

        bubble_row = QHBoxLayout()
        bubble_row.setContentsMargins(0, 0, 0, 0)
        bubble_row.setSpacing(6)

        formatted = _format_wrappable_text(self._displayed_raw_text())
        bubble_label = QLabel(formatted)
        bubble_label.setWordWrap(True)
        bubble_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_label.setMaximumWidth(520)
        self._bubble_label = bubble_label

        time_label = QLabel(self.item.timestamp)
        time_label.setFixedHeight(16)
        self._time_label = time_label

        if self.item.is_self:
            bubble_row.addWidget(time_label, alignment=Qt.AlignmentFlag.AlignBottom)
            bubble_row.addWidget(bubble_label)
        else:
            bubble_row.addWidget(bubble_label)
            bubble_row.addWidget(time_label, alignment=Qt.AlignmentFlag.AlignBottom)

        content_col.addLayout(bubble_row)

        if self._is_collapsible:
            toggle_btn = QPushButton("展開全部")
            toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle_btn.clicked.connect(self._toggle_expand)
            self._toggle_btn = toggle_btn
            btn_align = (
                Qt.AlignmentFlag.AlignRight if self.item.is_self else Qt.AlignmentFlag.AlignLeft
            )
            content_col.addWidget(toggle_btn, alignment=btn_align)

        if self.item.is_self:
            root_layout.addStretch(1)
            root_layout.addLayout(content_col)
            root_layout.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
        else:
            root_layout.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
            root_layout.addLayout(content_col)
            root_layout.addStretch(1)

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._apply_bubble_geometry(formatted)