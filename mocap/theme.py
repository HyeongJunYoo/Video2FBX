"""Shared colours, stylesheet, fonts and line icons.

Chrome stays grey; one accent marks what is chosen, running or next. Skeleton sides and
warnings keep their own data colours.
"""
import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

SIDE, STAGE, VIEW, SHEET = '#232325', '#111113', '#000000', '#2c2c2e'
TEXT, TEXT_2, TEXT_3 = '#f5f5f7', '#9d9da2', '#5f5f64'
ACCENT, ON_ACCENT, PLAY_INK = '#fa2d48', '#ffffff', '#111111'
LEFT, RIGHT, WARN, BAD = '#5b9bd5', '#e5735c', '#ffd60a', '#ff453a'
RANGE = ACCENT  # the chosen analysis range wears the accent
# Fills sit on the frame-coloured stage, so they stay translucent; QSS only.
FILL, FILL_2 = 'rgba(120, 120, 128, 56)', 'rgba(120, 120, 128, 92)'
SEP, GLASS = 'rgba(255, 255, 255, 18)', 'rgba(22, 22, 24, 215)'
FONT_FILE = Path(__file__).with_name('fonts') / 'PretendardVariable.ttf'
FONTS = ['Pretendard Variable', 'Segoe UI Variable Text', 'Segoe UI', 'Malgun Gothic']
CARD_MARGINS = (32, 8, 32, 22)  # left, top, right, bottom around a video card: room for its shadow

# Never set font-family here: the app font carries the tnum feature and QSS would drop it.
STYLE = f'''
QWidget {{ background: transparent; color: {TEXT}; }}
QMainWindow, QWidget#side, QListWidget#library {{ background: {SIDE}; }}
QDialog, QComboBoxPrivateContainer {{ background: {SHEET}; }}
QLabel#brand {{ font-size: 15px; font-weight: 700; }}
QLabel#title, QLabel#steptext {{ font-weight: 600; }}
QLabel#sheet {{ font-size: 15px; font-weight: 600; }}
QLabel#heading {{ font-size: 20px; font-weight: 700; }}
QLabel#sub, QLabel#meta {{ color: {TEXT_3}; font-size: 12px; }}
QLabel#sub[warn="true"] {{ color: {WARN}; }}
QLabel#muted {{ color: {TEXT_2}; }}
QLabel#num {{ color: {TEXT_2}; font-size: 11px; }}
QLabel#status {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#status[tone="warn"] {{ color: {WARN}; }}
QLabel#status[tone="bad"] {{ color: {BAD}; }}
QLabel#pill {{ background: {GLASS}; border: 1px solid {SEP}; border-radius: 16px; padding: 7px 14px; font-size: 12px; }}
QLabel#pill[warn="true"] {{ color: {WARN}; }}
QFrame#result {{ background: {GLASS}; border: 1px solid {SEP}; border-radius: 18px; }}
QFrame#steps {{ background: rgba(255, 255, 255, 15); border: 1px solid rgba(255, 255, 255, 15); border-radius: 18px; }}
QFrame#step {{ border-radius: 15px; }}
QFrame#step[state="now"] {{ background: rgba(255, 255, 255, 36); }}
QLabel#thumb {{ background: rgba(255, 255, 255, 13); border-radius: 6px; }}
QLabel#dot {{ background: {ACCENT}; border-radius: 4px; }}
QLabel#tile {{ background: qlineargradient(x1: 0, y1: 0, x2: 0.4, y2: 1, stop: 0 rgba(255, 255, 255, 31), stop: 1 rgba(255, 255, 255, 8));
  border: 1px solid rgba(255, 255, 255, 20); border-radius: 24px; }}
QLabel#tile[active="true"] {{ border: 2px solid {ACCENT}; }}
QLabel#alert {{ background: rgba(255, 255, 255, 20); border-radius: 32px; }}
QLabel#alert[tone="bad"] {{ background: rgba(255, 69, 58, 41); }}
QLabel#alert[tone="warn"] {{ background: rgba(255, 214, 10, 31); }}

QPushButton, QToolButton {{ background: {FILL}; border: 0; border-radius: 18px; padding: 0 16px; min-height: 36px; }}
QLineEdit QToolButton {{ min-height: 0; padding: 0; }}
QPushButton:hover, QToolButton:hover {{ background: {FILL_2}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {TEXT_3}; }}
QPushButton#primary {{ background: {ACCENT}; color: {ON_ACCENT}; font-weight: 600; padding: 0 18px; }}
QPushButton#primary:hover {{ background: #ff4a60; }}
QPushButton#primary:disabled {{ background: rgba(250, 45, 72, 77); color: rgba(255, 255, 255, 110); }}
QPushButton#icon, QToolButton#icon, QPushButton#solid {{ padding: 0; min-width: 36px; max-width: 36px; max-height: 36px; }}
QPushButton#icon, QToolButton#icon {{ background: transparent; }}
QPushButton#icon:hover, QToolButton#icon:hover {{ background: {FILL}; }}
QPushButton#icon[next="true"], QToolButton#icon:checked {{ background: rgba(250, 45, 72, 41); }}
QToolButton#play {{ background: {TEXT}; padding: 0; min-width: 46px; max-width: 46px; min-height: 46px; max-height: 46px; border-radius: 23px; }}
QToolButton#play:hover {{ background: #ffffff; }}
QToolButton#speed {{ padding: 0; min-width: 36px; max-width: 36px; min-height: 22px; max-height: 22px; border-radius: 11px;
  color: {TEXT_2}; font-size: 11px; font-weight: 600; }}
QToolButton#chip {{ background: transparent; padding: 0; min-height: 0; border-radius: 26px; }}
QToolButton#chip:hover {{ background: rgba(255, 255, 255, 18); }}
QPushButton#mini {{ min-height: 28px; max-height: 28px; border-radius: 14px; padding: 0 11px; font-size: 12px; }}
QPushButton#quiet, QToolButton#quiet {{ background: transparent; color: {TEXT_2}; }}
QPushButton#quiet:hover, QToolButton#quiet:hover {{ background: {FILL}; color: {TEXT}; }}
QPushButton#link {{ background: transparent; padding: 0; min-height: 0; color: {TEXT_3}; text-decoration: underline; font-size: 12px; }}
QPushButton#link:hover {{ color: {TEXT}; }}
QPushButton#send {{ background: {ACCENT}; padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; border-radius: 15px; }}
QPushButton#send:disabled {{ background: {FILL}; }}
QFrame#segment {{ background: rgba(0, 0, 0, 64); border-radius: 9px; }}
QPushButton#seg {{ background: transparent; border-radius: 7px; min-height: 32px; color: {TEXT_2}; }}
QPushButton#seg:checked {{ background: {FILL_2}; color: {TEXT}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QFrame#field {{ background: rgba(0, 0, 0, 64); border: 1px solid rgba(255, 255, 255, 18); border-radius: 9px; }}
QLineEdit {{ padding: 0 10px; min-height: 36px; selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit#url {{ background: {FILL}; border: 2px solid transparent; border-radius: 20px; }}
QLineEdit#url:focus {{ border-color: rgba(250, 45, 72, 150); }}
QComboBox {{ background: {FILL}; border: 0; border-radius: 18px; padding: 0 14px; min-height: 36px; }}
QComboBox:hover {{ background: {FILL_2}; }}
QComboBox::drop-down {{ border: 0; width: 18px; }}
QComboBox QAbstractItemView, QMenu {{ background: {SHEET}; border: 1px solid rgba(255, 255, 255, 26); padding: 4px;
  selection-background-color: rgba(255, 255, 255, 26); }}
QMenu::item {{ padding: 5px 20px; border-radius: 5px; }}
QMenu::item:selected {{ background: rgba(255, 255, 255, 26); }}
QListWidget#library {{ border: 0; outline: 0; padding: 2px 10px 12px 10px; }}
QListWidget::item {{ border: 0; border-radius: 8px; margin-bottom: 2px; }}
QListWidget::item:hover {{ background: rgba(255, 255, 255, 13); }}
QListWidget::item:selected {{ background: rgba(255, 255, 255, 26); }}
QSplitter::handle {{ background: {SEP}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 40); border-radius: 3px; min-height: 30px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {SHEET}; color: {TEXT}; border: 1px solid rgba(255, 255, 255, 26); padding: 4px 6px; }}
QPlainTextEdit {{ background: rgba(0, 0, 0, 64); border: 1px solid rgba(255, 255, 255, 18); border-radius: 9px; }}
'''

_LINK = '<path d="M7 9a2.5 2.5 0 0 0 3.5 0l2-2A2.5 2.5 0 0 0 9 3.5l-.7.7M9 7a2.5 2.5 0 0 0-3.5 0l-2 2A2.5 2.5 0 0 0 7 12.5l.7-.7"/>'
_SOLID = 'fill="currentColor" stroke="none"'
_PATHS = {
    'plus': '<path d="M8 3.5v9M3.5 8h9"/>',
    'range': '<path d="M2.5 8h11M5 4.5v7M11 4.5v7"/>',
    'person': '<circle cx="8" cy="5.3" r="2.5"/><path d="M3.5 13.5c.5-2.5 2.3-3.9 4.5-3.9s4 1.4 4.5 3.9"/>',
    'spark': '<path d="M6.5 2.5 7.6 5.9 11 7 7.6 8.1 6.5 11.5 5.4 8.1 2 7l3.4-1.1z"/><path d="M12 9.8v3.4M10.3 11.5h3.4"/>',
    'export': '<path d="M8 2.5v7.5M5.4 5.1 8 2.5l2.6 2.6"/><path d="M5.6 7.3H4.3a.8.8 0 0 0-.8.8v4.6c0 .4.4.8.8.8h7.4c.4 0 .8-.4.8-.8V8.1a.8.8 0 0 0-.8-.8h-1.3"/>',
    'import': '<path d="M8 2.5v7M5 6.5l3 3 3-3"/><path d="M2.5 9.5v2a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2v-2"/>',
    'play': f'<path d="M5 3.3v9.4c0 .5.5.8.9.5l7-4.7a.6.6 0 0 0 0-1L5.9 2.8c-.4-.3-.9 0-.9.5z" {_SOLID}/>',
    'pause': f'<rect x="4" y="3" width="2.6" height="10" rx=".8" {_SOLID}/><rect x="9.4" y="3" width="2.6" height="10" rx=".8" {_SOLID}/>',
    'prev': f'<path d="M4 3.8v8.4"/><path d="M12 4.2v7.6a.5.5 0 0 1-.8.4L6.4 8.4a.5.5 0 0 1 0-.8l4.8-3.8a.5.5 0 0 1 .8.4z" {_SOLID}/>',
    'next': f'<path d="M12 3.8v8.4"/><path d="M4 4.2v7.6a.5.5 0 0 0 .8.4l4.8-3.8a.5.5 0 0 0 0-.8L4.8 3.8a.5.5 0 0 0-.8.4z" {_SOLID}/>',
    'left': '<path d="M10 3.5 5.5 8l4.5 4.5"/>',
    'right': '<path d="M6 3.5 10.5 8 6 12.5"/>',
    'reset': '<path d="M3.2 8a4.8 4.8 0 1 0 1.5-3.5"/><path d="M4.5 2v2.8h2.8"/>',
    'redo': '<path d="M12.8 8a4.8 4.8 0 1 1-1.5-3.5"/><path d="M11.5 2v2.8H8.7"/>',
    'skel': '<circle cx="8" cy="3.3" r="1.6"/><path d="M8 5.3v4.2M4.3 6.8 8 6l3.7.8M8 9.5l-2.4 4M8 9.5l2.4 4"/>',
    'wand': '<path d="m2.8 13.2 7.4-7.4M9 4.6l2.4 2.4"/><path d="M12.5 1.8v2.6M11.2 3.1h2.6M4.5 2.5v1.8M3.6 3.4h1.8"/>',
    'warn': '<path d="M7.1 2.9a1 1 0 0 1 1.8 0l5.2 9.3a1 1 0 0 1-.9 1.5H2.8a1 1 0 0 1-.9-1.5z"/><path d="M8 6.3v3M8 11.3h.01"/>',
    'alert': '<circle cx="8" cy="8" r="5.8"/><path d="M8 5v3.4M8 10.9h.01"/>',
    'folder': '<path d="M2.5 4.8c0-.7.5-1.3 1.2-1.3h2.6l1.4 1.4h4.6c.7 0 1.2.6 1.2 1.3v5.3c0 .7-.5 1.3-1.2 1.3H3.7c-.7 0-1.2-.6-1.2-1.3z"/>',
    'link': _LINK,
    'unlink': _LINK + '<path d="M2.5 2.5l11 11"/>',
    'up': '<path d="M8 12.5v-9M4.5 7 8 3.5 11.5 7"/>',
    'globe': '<circle cx="8" cy="8" r="5.5"/><path d="M2.5 8h11M8 2.5c1.6 1.6 2.3 3.5 2.3 5.5S9.6 11.9 8 13.5C6.4 11.9 5.7 10 5.7 8S6.4 4.1 8 2.5z"/>',
    'camera': '<rect x="2" y="4.5" width="8.5" height="7" rx="1.5"/><path d="M10.5 7 14 5v6l-3.5-2"/>',
    'check': '<path d="M3.5 8.5 6.5 11.5 12.5 4.5"/>',
    'doc': '<path d="M4.5 2.5h4.8l2.7 2.7v7.6a.7.7 0 0 1-.7.7H4.5a.7.7 0 0 1-.7-.7V3.2c0-.4.3-.7.7-.7z"/><path d="M9.3 2.5v2.7H12"/>',
    'overlay': '<rect x="3" y="3" width="10" height="10" rx="2"/><circle cx="8" cy="7" r="1.6"/><path d="M5.5 12c.4-1.4 1.3-2.2 2.5-2.2s2.1.8 2.5 2.2"/>',
    'trash': '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5M7 7v3.5M9 7v3.5"/>',
}


def _pixmap(name, color, size):
    """Stroke icons drawn at 2x so they stay sharp on scaled Windows displays."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" stroke="{color}" '
           f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" color="{color}">{_PATHS[name]}</svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


def icon(name, color=TEXT_2, size=16):
    return QIcon(_pixmap(name, color, size))


def toggle_icon(name, size=18):
    """Grey when off, accent when checked: for checkable tool buttons."""
    result = QIcon(_pixmap(name, TEXT_2, size))
    result.addPixmap(_pixmap(name, ACCENT, size), QIcon.Mode.Normal, QIcon.State.On)
    return result


def load_fonts():
    """Register the bundled Pretendard once and make it the app font with tabular digits."""
    app = QApplication.instance()
    if app.property('mocapFontLoaded') is None:
        loaded = QFontDatabase.addApplicationFont(str(FONT_FILE)) >= 0
        font = QFont()
        font.setFamilies(FONTS)
        font.setPixelSize(13)
        font.setFeature(QFont.Tag('tnum'), 1)
        app.setFont(font)
        app.setProperty('mocapFontLoaded', loaded)
    return bool(app.property('mocapFontLoaded'))


def dark_caption(widget):
    """Windows 11 dark title bar in the sidebar colour; silently skipped elsewhere."""
    if sys.platform != 'win32':
        return
    side = QColor(SIDE)
    # DWMWA_USE_IMMERSIVE_DARK_MODE = 20, DWMWA_CAPTION_COLOR = 35 (COLORREF is 0x00BBGGRR)
    for attribute, value in ((20, 1), (35, side.blue() << 16 | side.green() << 8 | side.red())):
        data = ctypes.c_int(value)
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(widget.winId())), attribute,
                                                       ctypes.byref(data), ctypes.sizeof(data))
        except (AttributeError, OSError):
            return


def fit(rect, width, height):
    """Largest width×height rectangle inside `rect` minus the card margins, centred."""
    left, top, right, bottom = CARD_MARGINS
    box = QRectF(rect).adjusted(left, top, -right, -bottom)
    scale = max(0., min(box.width() / width, box.height() / height))
    w, h = width * scale, height * scale
    return QRectF(box.left() + (box.width() - w) / 2, box.top() + (box.height() - h) / 2, w, h)


def card(painter, area, radius=12):
    """Rounded video card: a soft shadow, then everything painted after is clipped to the card.

    ponytail: two translucent rounded rects stand in for a blurred shadow; cheap enough per frame.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for grow, alpha in ((14, 26), (6, 46)):
        painter.setBrush(QColor(0, 0, 0, alpha))
        painter.drawRoundedRect(area.adjusted(-grow, -grow / 2, grow, grow * 1.5), radius + grow, radius + grow)
    painter.restore()
    path = QPainterPath()
    path.addRoundedRect(area, radius, radius)
    painter.setClipPath(path)


def color(value, alpha=255):
    result = QColor(value)
    result.setAlpha(alpha)
    return result


def mark(widget, **properties):
    """Set QSS properties such as state="now" and re-apply the stylesheet."""
    for key, value in properties.items():
        widget.setProperty(key, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
