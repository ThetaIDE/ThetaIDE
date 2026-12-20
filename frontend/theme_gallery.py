"""Browse saved themes and compare their palettes in Appearance settings."""

from pathlib import Path

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from .settings_controls import settings_rule
from .theme import BASIC_THEMES, BUILTINS, GREEK_THEMES, ThemeManager, theme_color
from .widgets import SmoothScrollArea

# Artwork for the Greek themes, one picture per god in that theme's colors, named after the theme.
THEME_IMAGES = Path(__file__).with_name("images") / "themes"


class ThemeCard(QPushButton):
    """A checkable theme choice with a miniature workspace, or artwork, and palette swatches."""

    def __init__(self, theme, image=None):
        name = theme["name"]
        super().__init__(name.replace("&", "&&"))
        self.name = name
        self.setObjectName("themeCard")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(self.name)
        self.setToolTip(self.name)
        self.colors = theme["colors"]
        self.image = QPixmap(str(image)) if image else None
        if self.image is not None and self.image.isNull():
            raise FileNotFoundError(f"Missing theme artwork: {image}")
        self._preview_height = 78 if self.image is not None else 51  # Artwork keeps its 16:9 frame.

    def sizeHint(self):
        return QSize(154, self._preview_height + 33 + self.fontMetrics().height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        width = self.width() - 16
        preview = QRectF(8, 8, width, self._preview_height)
        if self.image is not None:
            self._paint_image(painter, preview)
        else:
            self._paint_workspace(painter, preview)
        swatch_top = preview.bottom() + 6

        swatches = ("base", "surface", "text", "accent", "secondary", "primary", "number")
        swatch_width = (width - 3 * (len(swatches) - 1)) / len(swatches)
        painter.setPen(Qt.PenStyle.NoPen)
        for index, role in enumerate(swatches):
            painter.setBrush(QColor(self.colors[role]))
            painter.drawRoundedRect(QRectF(8 + index * (swatch_width + 3), swatch_top, swatch_width, 8), 2, 2)

        if self.isChecked():
            x, y = self.width() - 26, 13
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

        caption = QRectF(8, swatch_top + 13, width, self.fontMetrics().height())
        painter.setPen(QColor(theme_color("text")))
        caption_text = self.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, int(caption.width()))
        painter.drawText(caption, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, caption_text)

    def _paint_image(self, painter, preview):
        painter.save()
        outline = QPainterPath()
        outline.addRoundedRect(preview, 4, 4)
        painter.setClipPath(outline)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(preview, self.image, QRectF(self.image.rect()))
        painter.restore()
        painter.setPen(QColor(self.colors["border"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(preview, 4, 4)

    def _paint_workspace(self, painter, preview):
        colors = self.colors
        painter.save()
        outline = QPainterPath()
        outline.addRoundedRect(preview, 4, 4)
        painter.setClipPath(outline)
        painter.fillRect(preview, QColor(colors["base"]))

        x, y = preview.x(), preview.y()
        painter.fillRect(QRectF(x, y, preview.width(), 10), QColor(colors["surface"]))
        painter.fillRect(QRectF(x, y + 10, 33, 41), QColor(colors["panel"]))
        painter.fillRect(QRectF(x + 33, y + 10, 1, 41), QColor(colors["border"]))
        painter.fillRect(QRectF(x + 5, y + 16, 23, 9), QColor(colors["raised"]))
        for left, top, width, role in (
            (6, 4, 16, "accent"),
            (8, 19, 13, "accent"), (8, 31, 18, "muted"), (8, 39, 10, "muted"),
            (42, 17, 21, "secondary"), (67, 17, 37, "text"),
            (49, 25, 28, "primary"), (81, 25, 20, "number"),
            (49, 33, 43, "text"), (42, 41, 25, "muted"),
        ):
            painter.fillRect(QRectF(x + left, y + top, width, 2), QColor(colors[role]))
        painter.restore()
        painter.setPen(QColor(colors["border"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(preview, 4, 4)


class ThemeStrip(SmoothScrollArea):
    def __init__(self, cards):
        super().__init__()
        self.setObjectName("themeSection")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setObjectName("themeViewport")
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setWidget(cards)

    def sizeHint(self):
        # Reserve room for the scrollbar so narrowing the page never clips the cards.
        return QSize(0, self.widget().sizeHint().height() + self.horizontalScrollBar().sizeHint().height())


class ThemeGallery(QWidget):
    theme_selected = pyqtSignal(str)

    def __init__(self, manager: ThemeManager):
        super().__init__()
        self.setObjectName("themeGallery")
        self.manager = manager
        self._cards: dict[str, ThemeCard] = {}
        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(self._choose)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(14)

        self._add_section(BASIC_THEMES)
        self._add_section(GREEK_THEMES, images=True)
        other = {name: theme for name, theme in BUILTINS.items() if name not in BASIC_THEMES and name not in GREEK_THEMES}
        self._add_section(other)
        self._custom_section = None
        manager.changed.connect(self._sync)
        self._sync()

    def _add_section(self, themes, images=False):
        if self._layout.count():
            self._layout.addWidget(settings_rule())
        cards = QWidget()
        cards.setObjectName("themeCards")
        layout = QHBoxLayout(cards)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for theme in themes.values():
            image = THEME_IMAGES / f"{theme['name'].lower()}.jpg" if images else None
            self._add_card(cards, theme, image)
        self._layout.addWidget(ThemeStrip(cards))
        return cards

    def _add_card(self, section, theme, image=None):
        card = ThemeCard(theme, image)
        self._cards[card.name] = card
        section.layout().addWidget(card)
        self._group.addButton(card)

    def _choose(self, card):
        self.theme_selected.emit(card.name)
        self._sync()  # Restore the selection if saving failed.

    def _sync(self):
        if self.manager.custom and self._custom_section is None:
            self._custom_section = self._add_section(self.manager.custom)
        for name, theme in self.manager.custom.items():
            if name not in self._cards:
                self._add_card(self._custom_section, theme)
            card = self._cards[name]
            if card.colors != theme["colors"]:
                card.colors = theme["colors"]
                card.update()

        active = self.manager.active
        card = self._cards.get(active["name"])
        if card is not None and card.colors == active["colors"]:
            card.setChecked(True)
        elif checked := self._group.checkedButton():
            # A draft from the builder can be active without a matching saved card.
            self._group.setExclusive(False)
            checked.setChecked(False)
            self._group.setExclusive(True)
