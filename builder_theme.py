"""Graphite palette, widget styling and scalable line icons."""

from functools import cache

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QComboBox

WINDOW = '#111419'
PANEL = '#1B2028'
CONTROL = '#252B35'
HOVER = '#313A48'
WELL = '#10141B'
BORDER = '#39414D'
TEXT = '#F1F4F8'
MUTED = '#AEB7C4'
DISABLED = '#818C9C'
BLUE = '#0866F5'
FOCUS = '#729FFF'
WARNING = '#F2C744'
ERROR = '#F06B62'

PADDING = 12
GAP = 8
HANDLE_WIDTH = 8
COMBO_ARROW_WIDTH = 23


def apply_theme(app):
    app.setStyle('Fusion')
    font = app.font()
    if 0 < font.pointSizeF() < 10.5:
        font.setPointSizeF(10.5)
        app.setFont(font)
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, WINDOW), (roles.WindowText, TEXT), (roles.Base, WELL),
        (roles.AlternateBase, PANEL), (roles.Text, TEXT), (roles.Button, CONTROL),
        (roles.ButtonText, TEXT), (roles.Highlight, BLUE), (roles.HighlightedText, '#FFFFFF'),
        (roles.PlaceholderText, MUTED), (roles.ToolTipBase, CONTROL), (roles.ToolTipText, TEXT),
        (roles.Light, HOVER), (roles.Mid, BORDER), (roles.Dark, WINDOW), (roles.Shadow, WELL),
        (roles.Link, FOCUS),
    ):
        palette.setColor(role, QColor(color))
    for role in (roles.WindowText, roles.Text, roles.ButtonText, roles.PlaceholderText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(DISABLED))
    app.setPalette(palette)
    app.setStyleSheet(f'''
        QFrame[panel="true"] {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
        QLabel[role="heading"] {{ font-weight: bold; font-size: 18px; }}
        QLabel[role="label"] {{ font-weight: bold; }}
        QLabel[role="muted"] {{ color: {MUTED}; }}
        QLabel[role="warning"] {{ color: {WARNING}; }}
        QLabel[role="error"] {{ color: {ERROR}; }}
        QPushButton, QLineEdit, QComboBox {{
            background: {CONTROL}; border: 1px solid {BORDER}; border-radius: 6px;
            min-height: 24px; padding: 3px 8px;
        }}
        QPushButton[compact="true"] {{ min-width: 20px; padding: 3px 5px; }}
        QComboBox {{ padding-right: {COMBO_ARROW_WIDTH}px; }}
        QComboBox::drop-down {{ subcontrol-origin: border; width: {COMBO_ARROW_WIDTH}px; border: 0; }}
        QComboBox::down-arrow {{ image: none; }}
        QComboBox QLineEdit {{ background: transparent; border: 0; padding: 0; min-height: 0; }}
        QLineEdit[readOnly="true"] {{ background: {PANEL}; color: {MUTED}; }}
        QAbstractItemView, QPlainTextEdit {{
            background: {WELL}; border: 1px solid {BORDER}; border-radius: 6px;
            selection-background-color: {BLUE}; selection-color: white;
        }}
        QListWidget::item {{ min-height: 20px; padding: 1px 5px; }}
        QListWidget::item:hover:!selected:enabled {{ background: {CONTROL}; }}
        QPlainTextEdit {{ padding: 4px; }}
        QPushButton:hover, QComboBox:hover {{ background: {HOVER}; }}
        QPushButton:pressed {{ background: {WELL}; }}
        QPushButton:focus, QLineEdit:focus, QComboBox:focus, QAbstractItemView:focus, QPlainTextEdit:focus {{
            border-color: {FOCUS};
        }}
        QPushButton[primary="true"] {{
            background: {BLUE}; color: white; font-weight: bold; font-size: 15px; min-height: 30px;
        }}
        QPushButton[primary="true"]:hover {{ background: #2377FB; }}
        QPushButton[primary="true"]:pressed {{ background: #0756D1; }}
        QPushButton[primary="true"]:disabled, QPushButton:disabled,
        QComboBox:disabled, QLineEdit:disabled {{ background: {PANEL}; color: {DISABLED}; border-color: {BORDER}; }}
        QAbstractItemView:disabled {{ color: {DISABLED}; selection-background-color: {CONTROL}; }}
        QSplitter::handle:vertical {{
            background: {BORDER}; border-top: 3px solid {WINDOW}; border-bottom: 3px solid {WINDOW};
        }}
        QSplitter::handle:vertical:hover {{ background: {FOCUS}; }}
        QScrollBar {{ background: {WELL}; border: 0; margin: 0; }}
        QScrollBar:vertical {{ width: 12px; }}
        QScrollBar:horizontal {{ height: 12px; }}
        QScrollBar::handle {{ background: #687485; border: 2px solid {WELL}; border-radius: 6px; min-height: 20px; min-width: 20px; }}
        QScrollBar::handle:hover {{ background: {MUTED}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    ''')


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        area = QRect(self.width() - COMBO_ARROW_WIDTH, 0, COMBO_ARROW_WIDTH, self.height())
        painter = QPainter(self)
        icon('down').paint(painter, area.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignCenter, mode)
        painter.end()


def status_tone(label, tone):
    color = {'normal': MUTED, 'pending': FOCUS, 'error': ERROR}[tone]
    palette = label.palette()
    palette.setColor(label.foregroundRole(), QColor(color))
    label.setPalette(palette)


def _stroke(painter, *points):
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))


class _LineIcon(QIconEngine):
    def __init__(self, name):
        super().__init__()
        self.name = name

    def clone(self):
        return _LineIcon(self.name)

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = min(rect.width(), rect.height())
        painter.translate(rect.x() + (rect.width() - size) / 2, rect.y() + (rect.height() - size) / 2)
        painter.scale(size / 16, size / 16)
        color = DISABLED if mode == QIcon.Mode.Disabled else ERROR if self.name == 'trash' else TEXT
        painter.setPen(QPen(QColor(color), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        if self.name == 'search':
            painter.drawEllipse(QRectF(2, 2, 8.5, 8.5))
            _stroke(painter, (9.5, 9.5), (14, 14))
        elif self.name == 'down':
            _stroke(painter, (3, 6), (8, 11), (13, 6))
        elif self.name == 'folder':
            _stroke(painter, (2, 13), (2, 3.5), (6.2, 3.5), (8, 5.5), (14, 5.5), (14, 13), (2, 13))
        elif self.name == 'trash':
            _stroke(painter, (2.5, 4.5), (13.5, 4.5))
            _stroke(painter, (6, 4.5), (6, 2.5), (10, 2.5), (10, 4.5))
            _stroke(painter, (4, 4.5), (5, 14), (11, 14), (12, 4.5))
            _stroke(painter, (7, 7), (7, 12))
            _stroke(painter, (9, 7), (9, 12))
        else:
            if self.name.endswith('left'):
                painter.translate(16, 0)
                painter.scale(-1, 1)
            if self.name.startswith('double'):
                for x in (3, 8):
                    _stroke(painter, (x, 3.5), (x + 4.5, 8), (x, 12.5))
            else:
                _stroke(painter, (2.5, 8), (13.5, 8))
                _stroke(painter, (9, 3.5), (13.5, 8), (9, 12.5))
        painter.restore()

    def scaledPixmap(self, size, mode, state, scale):
        pixmap = QPixmap(size * scale)
        pixmap.setDevicePixelRatio(scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRectF(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1)


@cache
def icon(name):
    return QIcon(_LineIcon(name))
