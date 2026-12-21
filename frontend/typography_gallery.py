"""Choose a typography theme in Appearance settings from cards set in each theme's own type."""

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QWidget,
)

from .theme import TYPOGRAPHY_ROLES, TYPOGRAPHY_THEMES, resolve_typography, theme_color, typography_style
from .widgets import SmoothScrollArea

_CARD_WIDTH, _PREVIEW_HEIGHT = 214, 90


class TypographyCard(QPushButton):
    """A checkable typography theme, previewed with a title, a parameter and a metric."""

    def __init__(self, key, choices):
        theme = TYPOGRAPHY_THEMES[key]
        super().__init__(theme.name)
        self.key, self.theme = key, theme
        self.setObjectName("themeCard")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{theme.name} typography")
        self.setAccessibleDescription(theme.description)
        self.setToolTip(theme.description)
        self.set_choices(choices)

    def set_choices(self, choices):
        """Preview the theme with the font choices the user made for it."""
        styles = resolve_typography(self.key, choices)
        self._fonts = {}
        for role in ("title", "parameter_label", "parameter_value", "metric", "subtitle"):
            family, size = typography_style(role, 1.0, styles)
            # Scale the theme's own sizes into the card, so display faces keep their proportions.
            reference = {"title": 21, "metric": 15}.get(role, 11)
            font = QFont(family)
            font.setPixelSize(max(9, round(reference * size / TYPOGRAPHY_ROLES[role].size)))
            if role == "title":
                font.setWeight(QFont.Weight(self.theme.display_weight))
            self._fonts[role] = font
        self.update()

    def sizeHint(self):
        return QSize(_CARD_WIDTH, _PREVIEW_HEIGHT + 22 + self.fontMetrics().height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        width = self.width() - 16
        preview = QRectF(8, 8, width, _PREVIEW_HEIGHT)
        outline = QPainterPath()
        outline.addRoundedRect(preview, 4, 4)
        painter.fillPath(outline, QColor(theme_color("base")))
        painter.setPen(QColor(theme_color("border")))
        painter.drawPath(outline)

        inner = preview.adjusted(10, 5, -10, -5)
        title = self._fonts["title"]
        title_height = QFontMetrics(title).height()
        self._text(painter, title, "text", QRectF(inner.x(), inner.y(), inner.width(), title_height), self.theme.specimen)

        y = inner.y() + title_height + 2
        caption = "Learning rate" if self.theme.friendly_captions else "learning_rate"
        label_font, value_font = self._fonts["parameter_label"], self._fonts["parameter_value"]
        row = QFontMetrics(label_font).height()
        self._text(painter, label_font, "muted", QRectF(inner.x(), y, inner.width() * 0.6, row), caption)
        self._text(painter, value_font, "text", QRectF(inner.x(), y, inner.width(), row), "3e-4", Qt.AlignmentFlag.AlignRight)

        metric, subtitle = self._fonts["metric"], self._fonts["subtitle"]
        y = max(y + row + 2, inner.bottom() - QFontMetrics(metric).height())
        metric_rect = QRectF(inner.x(), y, inner.width(), QFontMetrics(metric).height())
        self._text(painter, metric, "primary", metric_rect, "212.4")
        offset = QFontMetrics(metric).horizontalAdvance("212.4") + 6
        self._text(painter, subtitle, "muted", metric_rect.adjusted(offset, 0, 0, 0), "mean return")

        if self.isChecked():
            x, y = self.width() - 26, preview.bottom() + 6
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme_color("accent")))
            painter.drawEllipse(QRectF(x, y, 14, 14))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme_color("base")), 1.6, cap=Qt.PenCapStyle.RoundCap,
                                join=Qt.PenJoinStyle.RoundJoin))
            check = QPainterPath()
            check.moveTo(x + 4, y + 7)
            check.lineTo(x + 6, y + 9)
            check.lineTo(x + 10, y + 5)
            painter.drawPath(check)

        name = QRectF(8, preview.bottom() + 6, width - 22, self.fontMetrics().height())
        self._text(painter, self.font(), "text", name, self.theme.name)

    @staticmethod
    def _text(painter, font, color, rect, text, align=Qt.AlignmentFlag.AlignLeft):
        painter.setFont(font)
        painter.setPen(QColor(theme_color(color)))
        elided = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        painter.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, elided)


class TypographyGallery(SmoothScrollArea):
    """One card per typography theme; choosing a card emits its key."""

    theme_selected = pyqtSignal(str)

    def __init__(self, choices):
        super().__init__()
        self.setObjectName("themeSection")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setObjectName("themeViewport")
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        cards = QWidget()
        cards.setObjectName("themeCards")
        layout = QHBoxLayout(cards)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.cards = {key: TypographyCard(key, choices) for key in TYPOGRAPHY_THEMES}
        self._group = QButtonGroup(self)
        for card in self.cards.values():
            layout.addWidget(card)
            self._group.addButton(card)
        self._group.buttonClicked.connect(lambda card: self.theme_selected.emit(card.key))
        self.setWidget(cards)

    def sizeHint(self):
        # Reserve room for the scrollbar so narrowing the page never clips the cards.
        return QSize(0, self.widget().sizeHint().height() + self.horizontalScrollBar().sizeHint().height())

    def sync(self, selected, choices):
        for key, card in self.cards.items():
            card.set_choices(choices)
            if key == selected:
                card.setChecked(True)
