"""Светлая и тёмная тема окна настроек (Qt Style Sheets)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

from screen_translator.ui import winutil

DARK = {
    "bg": "#1e1f24", "panel": "#26282e", "panel2": "#2e3138", "text": "#e9eaee", "muted": "#a3a7b3",
    "border": "#3a3d46", "accent": "#4f8cff", "accent_text": "#ffffff", "hover": "#353944",
    "ok": "#3ecf8e", "warn": "#f5b74e", "err": "#ff6b6b", "input": "#1a1b20",
}
LIGHT = {
    "bg": "#f4f5f8", "panel": "#ffffff", "panel2": "#eef0f4", "text": "#1d1f24", "muted": "#5f6470",
    "border": "#d6d9e0", "accent": "#2f6fec", "accent_text": "#ffffff", "hover": "#e6e9f0",
    "ok": "#17a673", "warn": "#c98500", "err": "#d93a3a", "input": "#ffffff",
}


def resolve(theme: str) -> str:
    if theme in ("dark", "light"):
        return theme
    dark = winutil.system_prefers_dark()
    if dark is None:
        try:
            dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except Exception:
            dark = True
    return "dark" if dark else "light"


def colors(theme: str) -> dict:
    return DARK if resolve(theme) == "dark" else LIGHT


def stylesheet(theme: str) -> str:
    c = colors(theme)
    check_icon = _check_icon()
    return f"""
    QWidget {{ background: {c['bg']}; color: {c['text']}; font-size: 10pt; }}
    QToolTip {{ background: {c['panel2']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 6px; }}
    QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: 8px; background: {c['panel']}; top: -1px; }}
    QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 8px 16px; border: none;
                   border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
    QTabBar::tab:hover {{ color: {c['text']}; }}
    QGroupBox {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px; margin-top: 14px;
                padding: 12px 10px 10px 10px; font-weight: 600; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {c['muted']}; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-size: 15pt; font-weight: 700; }}
    QLabel#muted, QLabel[muted="true"] {{ color: {c['muted']}; }}
    QPushButton {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 6px; padding: 6px 14px; }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton:disabled {{ color: {c['muted']}; }}
    QPushButton#primary {{ background: {c['accent']}; color: {c['accent_text']}; border: none; font-weight: 600;
                          padding: 8px 18px; }}
    QPushButton#primary:hover {{ background: {c['accent']}; }}
    QPushButton#primary[active="true"] {{ background: {c['err']}; }}
    QPushButton#flat {{ background: transparent; border: none; padding: 4px 8px; }}
    QPushButton#flat:hover {{ background: {c['hover']}; }}
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit, QPlainTextEdit, QTableWidget {{
        background: {c['input']}; border: 1px solid {c['border']}; border-radius: 6px; padding: 4px 6px;
        selection-background-color: {c['accent']}; }}
    QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']}; }}
    QHeaderView::section {{ background: {c['panel2']}; border: none; padding: 4px; color: {c['muted']}; }}
    QTableWidget {{ gridline-color: {c['border']}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {c['border']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {c['accent']}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
    QCheckBox, QRadioButton {{ background: transparent; spacing: 8px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 1.5px solid {c['muted']};
                                                    background: {c['input']}; }}
    QCheckBox::indicator {{ border-radius: 4px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']};
                                   image: url({check_icon}); }}
    QRadioButton::indicator:checked {{ background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                                      stop:0 {c['accent_text']}, stop:0.35 {c['accent_text']}, stop:0.45 {c['accent']},
                                      stop:1 {c['accent']}); border-color: {c['accent']}; }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {c['accent']}; }}
    QProgressBar {{ border: 1px solid {c['border']}; border-radius: 6px; text-align: center; background: {c['input']}; }}
    QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
    QScrollArea {{ border: none; }}
    """


_CHECK_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" '
              'fill="none" stroke="white" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _check_icon() -> str:
    """Галочка для флажков: Qt Style Sheets берут картинку только из файла."""
    from screen_translator import paths
    p = paths.local_data_dir() / "check.svg"
    try:
        if not p.exists() or p.read_text("utf-8") != _CHECK_SVG:
            p.write_text(_CHECK_SVG, "utf-8")
    except OSError:
        return ""
    return p.as_posix()


def apply(app, theme: str) -> None:
    app.setStyle("Fusion")
    c = colors(theme)
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "input"), (QPalette.AlternateBase, "panel2"),
                      (QPalette.Text, "text"), (QPalette.WindowText, "text"), (QPalette.Button, "panel2"),
                      (QPalette.ButtonText, "text"), (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "accent_text"), (QPalette.ToolTipBase, "panel2"),
                      (QPalette.ToolTipText, "text"), (QPalette.PlaceholderText, "muted")):
        pal.setColor(role, QColor(c[key]))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(theme))
