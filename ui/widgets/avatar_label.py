import hashlib
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import (
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

# 1. 【放檔案上方】取得專案根目錄下的 avatar.png 路徑
# 如果你的 avatar.png 放在 assets/ 資料夾裡，請改成：
DEFAULT_AVATAR_PATH = Path(__file__).resolve().parents[2] / "assets" / "aeb9da3288fef177e17a0c2e5408e615.png"
# DEFAULT_AVATAR_PATH = Path(__file__).resolve().parents[2] / "avatar.png"

# 當 avatar.png 找不到時的備用色票
DEFAULT_PALETTE = [
    "#4A6FA5",  # 霧霾藍
    "#5B8E7D",  # 鼠尾草綠
    "#BC4B51",  # 磚紅
    "#8D6A9F",  # 煙燻紫
    "#D97D54",  # 陶土橘
    "#3D5A80",  # 深海藍
    "#6B705C",  # 橄欖灰
]


class AvatarLabel(QWidget):
    """純 Python 繪製的圓形頭像元件，預設載入 avatar.png 並支援圓形裁切。"""

    clicked = Signal()

    def __init__(
        self,
        size: int = 48,
        nickname: str = "?",
        image_path: Optional[str] = None,
        clickable: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._size = size
        self._nickname = nickname.strip() or "?"
        self._pixmap: Optional[QPixmap] = None
        self._clickable = clickable
        self._hovered = False

        self.setFixedSize(size, size)
        if self._clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        # 2. 【放 __init__ 裡面】優先載入傳入圖片；若未傳入則預設載入專案的 avatar.png
        target_image = image_path or (
            str(DEFAULT_AVATAR_PATH) if DEFAULT_AVATAR_PATH.is_file() else None
        )
        if target_image:
            self.set_image(target_image)

    def set_nickname(self, nickname: str) -> None:
        """更新暱稱（影響無圖片時的預設首字母與底色）。"""
        self._nickname = nickname.strip() or "User"
        self.update()

    def set_image(self, image_path: Optional[str]) -> bool:
        """載入並設定頭像圖片；若路徑無效則退回預設圖或文字頭像。"""
        if not image_path or not Path(image_path).is_file():
            self._pixmap = None
            self.update()
            return False

        pix = QPixmap(str(image_path))
        if pix.isNull():
            self._pixmap = None
            self.update()
            return False

        self._pixmap = pix
        self.update()
        return True

    def set_pixmap(self, pixmap: Optional[QPixmap]) -> None:
        """直接從記憶體中的 QPixmap 設定頭像（適合接收網路傳輸的頭像資料）。"""
        self._pixmap = pixmap if (pixmap and not pixmap.isNull()) else None
        self.update()

    def _get_bg_color(self) -> QColor:
        """根據暱稱雜湊出固定的背景顏色。"""
        digest = hashlib.md5(self._nickname.encode("utf-8")).hexdigest()
        idx = int(digest[:8], 16) % len(DEFAULT_PALETTE)
        return QColor(DEFAULT_PALETTE[idx])

    def enterEvent(self, event) -> None:
        if self._clickable:
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._clickable:
            self._hovered = False
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0, 0, self._size, self._size)

        # 建立正圓形裁切路徑
        clip_path = QPainterPath()
        clip_path.addEllipse(rect)
        painter.setClipPath(clip_path)

        if self._pixmap:
            # 等比例放大並置中裁切（Center Crop）
            scaled = self._pixmap.scaled(
                self._size,
                self._size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x_offset = (scaled.width() - self._size) // 2
            y_offset = (scaled.height() - self._size) // 2
            painter.drawPixmap(0, 0, scaled, x_offset, y_offset, self._size, self._size)
        else:
            # 繪製預設純色底與首字母（備用）
            painter.fillRect(rect, self._get_bg_color())
            painter.setPen(QColor("#FFFFFF"))

            font = QFont("Microsoft JhengHei", int(self._size * 0.42), QFont.Weight.Bold)
            painter.setFont(font)
            initial = self._nickname[0].upper()
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, initial)

        # 若可點擊且滑鼠懸停，疊加半透明暗色提示遮罩
        if self._clickable and self._hovered:
            painter.fillRect(rect, QColor(0, 0, 0, 110))
            painter.setPen(QColor("#FFFFFF"))
            hint_font = QFont("Microsoft JhengHei", max(9, int(self._size * 0.16)))
            painter.setFont(hint_font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "更換")

        # 畫一圈細微外框
        painter.setClipping(False)
        pen = QPen(QColor(255, 255, 255, 40), 1.5)
        painter.setPen(pen)
        painter.drawEllipse(rect.adjusted(0.75, 0.75, -0.75, -0.75))

# if __name__ == "__main__":
#     import sys
#     from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout

#     app = QApplication(sys.argv)
#     window = QWidget()
#     window.setWindowTitle("AvatarLabel 元件測試")
#     window.setStyleSheet("background-color: #1E1E2E;")
#     layout = QHBoxLayout(window)

#     # 1. 小尺寸聊天室訊息頭像（預設文字）
#     chat_avatar = AvatarLabel(size=40, nickname="Alice")

#     # 2. 中尺寸聯絡人頭像（不同暱稱自動配不同底色）
#     peer_avatar = AvatarLabel(size=56, nickname="王小明")

#     # 3. 大尺寸可點擊設定頭像（點擊可選擇本機圖片測試裁切）
#     setup_avatar = AvatarLabel(size=96, nickname="Me", clickable=True)

#     def choose_image():
#         path, _ = QFileDialog.getOpenFileName(
#             window, "選擇頭像圖片", "", "Images (*.png *.jpg *.jpeg *.webp)"
#         )
#         if path:
#             setup_avatar.set_image(path)

#     setup_avatar.clicked.connect(choose_image)

#     layout.addWidget(chat_avatar)
#     layout.addWidget(peer_avatar)
#     layout.addWidget(setup_avatar)
#     window.resize(320, 160)
#     window.show()
#     sys.exit(app.exec())