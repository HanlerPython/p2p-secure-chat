from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

LIGHT_PALETTE: dict[str, str] = {
    "mode": "light",
    "bg_app": "#FFFFFF",
    "bg_surface": "#F8FAFC",
    "bg_elevated": "#FFFFFF",
    "bg_hover": "#F1F5F9",
    "bg_menu_selected": "#EFF6FF",
    "text_primary": "#0F172A",
    "text_secondary": "#334155",
    "text_muted": "#64748B",
    "text_time": "#94A3B8",
    "border": "#CBD5E1",
    "border_subtle": "#E2E8F0",
    "accent": "#2563EB",
    "accent_hover": "#1D4ED8",
    "accent_disabled": "#93C5FD",
    "bubble_self_bg": "#2563EB",
    "bubble_self_text": "#FFFFFF",
    "bubble_peer_bg": "#F1F5F9",
    "bubble_peer_text": "#0F172A",
    "bubble_peer_border": "#E2E8F0",
    "danger_bg": "#FEE2E2",
    "danger_hover": "#FECACA",
    "danger_text": "#B91C1C",
    "danger_border": "#FECACA",
    "error_text": "#DC2626",
}

DARK_PALETTE: dict[str, str] = {
    "mode": "dark",
    "bg_app": "#0F172A",
    "bg_surface": "#1E293B",
    "bg_elevated": "#1E293B",
    "bg_hover": "#334155",
    "bg_menu_selected": "#1E3A8A",
    "text_primary": "#F8FAFC",
    "text_secondary": "#E2E8F0",
    "text_muted": "#94A3B8",
    "text_time": "#64748B",
    "border": "#475569",
    "border_subtle": "#334155",
    "accent": "#3B82F6",
    "accent_hover": "#2563EB",
    "accent_disabled": "#1E40AF",
    "bubble_self_bg": "#2563EB",
    "bubble_self_text": "#FFFFFF",
    "bubble_peer_bg": "#1E293B",
    "bubble_peer_text": "#F1F5F9",
    "bubble_peer_border": "#334155",
    "danger_bg": "#450A0A",
    "danger_hover": "#7F1D1D",
    "danger_text": "#FCA5A5",
    "danger_border": "#991B1B",
    "error_text": "#F87171",
}


def normalize_theme(theme: str | None) -> str:
    return "dark" if str(theme).strip().lower() == "dark" else "light"


def get_palette(theme: str | None) -> dict[str, str]:
    return DARK_PALETTE if normalize_theme(theme) == "dark" else LIGHT_PALETTE


def build_base_qss(theme: str | None) -> str:
    p = get_palette(theme)
    return f"""
    QWidget {{
        background-color: {p["bg_app"]};
        color: {p["text_primary"]};
    }}
    QDialog {{
        background-color: {p["bg_elevated"]};
        color: {p["text_primary"]};
    }}
    QLabel {{
        background-color: transparent;
        color: {p["text_primary"]};
    }}
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {{
        background-color: {p["bg_elevated"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border"]};
        border-radius: 6px;
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
        border: 1px solid {p["accent"]};
    }}
    QMenu {{
        background-color: {p["bg_elevated"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border"]};
        padding: 4px;
    }}
    QMenu::item:selected {{
        background-color: {p["bg_menu_selected"]};
        color: {p["text_primary"]};
    }}
    QScrollBar:vertical {{
        background: {p["bg_surface"]};
        width: 10px;
        margin: 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {p["border"]};
        min-height: 24px;
        border-radius: 5px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p["text_muted"]};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """


class _ThemeBus(QObject):
    theme_changed = Signal(str)


_bus = _ThemeBus()
_current_theme = "light"


def current_theme() -> str:
    return _current_theme


def theme_changed_signal() -> Signal:
    return _bus.theme_changed


def apply_theme(theme: str | None, target: QWidget | None = None) -> str:
    global _current_theme
    normalized = normalize_theme(theme)
    _current_theme = normalized
    qss = build_base_qss(normalized)

    if target is not None:
        target.setStyleSheet(qss)
    else:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(qss)

    _bus.theme_changed.emit(normalized)
    return normalized