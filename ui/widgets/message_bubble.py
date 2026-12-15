from dataclasses import dataclass
from pathlib import Path
import re

from PySide6.QtCore import QFile, QIODevice, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImageReader, QMouseEvent, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import current_theme, get_palette, theme_changed_signal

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


try:
    from ui.widgets.avatar_label import AvatarLabel
except ImportError:

    class AvatarLabel(QLabel):  # type: ignore[no-redef]
        def __init__(
            self,
            size: int = 38,
            nickname: str = "?",
            image_path: str | None = None,
            parent: QWidget | None = None,
        ) -> None:
            super().__init__(parent)
            self._size = size
            self._fallback_text = (nickname[:1] or "?").upper()
            self.setFixedSize(size, size)
            self.set_image(image_path)

        def set_image(self, avatar_path: str | None) -> None:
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

            loaded = _load_pixmap_any_format(avatar_path)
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


def _load_pixmap_any_format(image_path: str | None) -> QPixmap:
    if not image_path or not Path(image_path).is_file():
        return QPixmap()
    pm = QPixmap(image_path)
    if not pm.isNull():
        return pm
    qf = QFile(image_path)
    if qf.open(QIODevice.OpenModeFlag.ReadOnly):
        reader = QImageReader()
        reader.setDecideFormatFromContent(True)
        reader.setAutoTransform(True)
        reader.setDevice(qf)
        img = reader.read()
        qf.close()
        if not img.isNull():
            return QPixmap.fromImage(img)
    return QPixmap()


class _ClickableImageLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ImagePreviewDialog(QDialog):
    """點擊圖片氣泡後開啟的原圖檢視視窗。"""

    def __init__(self, image_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"圖片預覽 - {Path(image_path).name}")
        self.resize(820, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setStyleSheet("background-color: #0F172A; border: none;")

        img_label = QLabel()
        img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pm = _load_pixmap_any_format(image_path)
        if not pm.isNull():
            if pm.width() > 1400 or pm.height() > 1000:
                pm = pm.scaled(
                    1400,
                    1000,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            img_label.setPixmap(pm)
        else:
            img_label.setText("無法載入圖片")
            img_label.setStyleSheet("color: #F8FAFC;")

        scroll.setWidget(img_label)
        layout.addWidget(scroll)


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
    """左右雙向對話氣泡元件：支援純文字與圖片訊息。"""

    def __init__(
        self,
        item: ChatItem,
        avatar_path: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self._is_image = item.msg_type == "image" and bool(getattr(item, "image_path", ""))
        self._is_collapsible = (not self._is_image) and _should_collapse(item.text)
        self._expanded = False
        self._name_label: QLabel | None = None
        self._toggle_btn: QPushButton | None = None
        self._image_size: tuple[int, int] = (240, 180)
        self._init_ui(avatar_path)
        theme_changed_signal().connect(self.apply_theme)

    def _displayed_raw_text(self) -> str:
        if self._is_collapsible and not self._expanded:
            return _make_preview_text(self.item.text)
        return self.item.text

    def _measure_bubble_size(self, formatted: str) -> tuple[int, int]:
        self._bubble_label.ensurePolished()
        fm = QFontMetrics(self._bubble_label.font())
        max_bubble_w = 520
        max_inner_w = max_bubble_w - 30

        total_lines = 0
        max_line_px = 0
        for raw_line in (formatted.splitlines() or [""]):
            if not raw_line:
                total_lines += 1
                continue
            line_px = fm.horizontalAdvance(raw_line)
            max_line_px = max(max_line_px, line_px)
            total_lines += max(1, (line_px + max_inner_w - 1) // max_inner_w)

        bubble_w = min(max_bubble_w, max(44, max_line_px + 32))
        line_h = max(fm.lineSpacing(), 20)
        bubble_h = max(42, total_lines * line_h + 24)
        return bubble_w, bubble_h

    def _apply_bubble_geometry(self, formatted: str) -> None:
        self._bubble_label.setMinimumHeight(0)
        self._bubble_label.setMaximumHeight(_MAX_WIDGET_HEIGHT)
        self.setMinimumHeight(0)
        self.setMaximumHeight(_MAX_WIDGET_HEIGHT)

        if self._is_image:
            img_w, img_h = self._image_size
            bubble_w = img_w + 14
            bubble_h = img_h + 14
            self._bubble_label.setFixedSize(bubble_w, bubble_h)
            self._bubble_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._bubble_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        else:
            raw_stripped = self._displayed_raw_text().strip()
            is_short_square = (not self._expanded) and ("\n" not in formatted) and (len(raw_stripped) <= 3)

            if is_short_square:
                self._bubble_label.setMinimumWidth(44)
                self._bubble_label.setFixedHeight(42)
                self._bubble_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self._bubble_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                bubble_h = 42
            else:
                bubble_w, bubble_h = self._measure_bubble_size(formatted)
                self._bubble_label.setMinimumWidth(bubble_w)
                self._bubble_label.setFixedHeight(bubble_h)
                self._bubble_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self._bubble_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        name_h = 18 if self._name_label is not None else 0
        toggle_h = 24 if self._toggle_btn is not None else 0
        total_h = max(44, name_h + bubble_h + toggle_h + 6)

        self._bubble_label.updateGeometry()
        self.setFixedHeight(total_h)
        self.updateGeometry()

        parent_widget = self.parentWidget()
        if parent_widget is not None:
            parent_widget.adjustSize()
            parent_widget.updateGeometry()

    def _open_image_preview(self) -> None:
        img_path = getattr(self.item, "image_path", "")
        if img_path and Path(img_path).is_file():
            dlg = ImagePreviewDialog(img_path, self.window())
            dlg.exec()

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

        pad = "6px" if self._is_image else "10px 14px"
        if self.item.is_self:
            self._bubble_label.setStyleSheet(
                f"""
                QLabel {{
                    background-color: {p["bubble_self_bg"]};
                    color: {p["bubble_self_text"]};
                    border-radius: 14px;
                    border-bottom-right-radius: 6px;
                    padding: {pad};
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
                    padding: {pad};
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

        resolved_avatar = (
            avatar_path
            if (avatar_path and Path(avatar_path).exists())
            else ("assets/default_avatar.png" if Path("assets/default_avatar.png").exists() else None)
        )
        avatar = AvatarLabel(
            size=38,
            nickname=self.item.sender_name,
            image_path=resolved_avatar,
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

        if self._is_image:
            img_label = _ClickableImageLabel()
            img_label.setCursor(Qt.CursorShape.PointingHandCursor)
            img_label.setToolTip("點擊檢視原圖")
            img_label.clicked.connect(self._open_image_preview)

            pm = _load_pixmap_any_format(getattr(self.item, "image_path", ""))
            if not pm.isNull():
                scaled = pm.scaled(
                    320,
                    260,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                # 圓角裁切縮圖
                rounded = QPixmap(scaled.size())
                rounded.fill(Qt.GlobalColor.transparent)
                painter = QPainter(rounded)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                clip = QPainterPath()
                clip.addRoundedRect(0, 0, scaled.width(), scaled.height(), 10, 10)
                painter.setClipPath(clip)
                painter.drawPixmap(0, 0, scaled)
                painter.end()

                img_label.setPixmap(rounded)
                self._image_size = (scaled.width(), scaled.height())
            else:
                img_label.setText("[圖片載入失敗]")
                self._image_size = (140, 40)
            bubble_label: QLabel = img_label
        else:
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

        self.apply_theme(current_theme())
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._apply_bubble_geometry(formatted)