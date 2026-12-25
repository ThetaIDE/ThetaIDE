"""Theme palettes, application-wide preview, and portable local preferences."""
import copy
import json
import re
import tempfile
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt6.QtWidgets import QApplication

from .settings import file_revision, settings_lock

ROLES = {
    "base": ("Window / editor background", "#1d2021"),
    "panel": ("Panel background", "#282828"),
    "surface": ("Cards / dock headers", "#32302f"),
    "raised": ("Buttons / plot grid", "#3c3836"),
    "border": ("Borders / selection", "#504945"),
    "disabled": ("Disabled text", "#665c54"),
    "text": ("Main text", "#ebdbb2"),
    "muted": ("Secondary text", "#a89984"),
    "comment": ("Code comments", "#928374"),
    "accent": ("Accent / logo", "#fabd2f"),
    "secondary": ("Secondary curve / code keys", "#83a598"),
    "primary": ("Primary action / reward curve", "#b8bb26"),
    "primary_hover": ("Primary action hover", "#c7c94b"),
    "focus": ("Focus / logo shading", "#d79921"),
    "number": ("Code numbers", "#d3869b"),
}


def preset(name, values):
    return {"name": name, "colors": dict(zip(ROLES, values.split()))}


BASIC_THEMES = {
    "Theta Light": preset("Theta Light",
        "#ffffff #f5f5f5 #ededed #e2e2e2 #c4c4c4 #929292 "
        "#232323 #585858 #686868 #2458a6 #17685f #276c43 #20814a #854710 #873c77"),
    "Theta Dark": preset("Theta Dark",
        "#171717 #202020 #282828 #343434 #484848 #777777 "
        "#ededed #b6b6b6 #a0a0a0 #91baff #82d5c7 #8dcc9f #a7e1b3 #f6b477 #e8a7d8"),
}

BUILTINS = {
    **BASIC_THEMES,
    "Gruvbox Dark": {"name": "Gruvbox Dark", "colors": {key: value for key, (_, value) in ROLES.items()}},
    "Gruvbox Light": preset("Gruvbox Light", "#fbf1c7 #f9f5d7 #f2e5bc #ebdbb2 #d5c4a1 #a89984 #3c3836 #665c54 #7c6f64 #9d6000 #076678 #79740e #8b8610 #af3a03 #8f3f71"),
    "Nord": preset("Nord", "#242933 #2e3440 #343c4b #3b4252 #4c566a #69768c #eceff4 #b4bfd1 #8996ad #88c0d0 #81a1c1 #a3be8c #b5cf9f #8fbcbb #b48ead"),
    "Dracula": preset("Dracula", "#21222c #282a36 #303341 #383b4b #44475a #6272a4 #f8f8f2 #bcc2dc #929dc4 #bd93f9 #8be9fd #50fa7b #80ff9f #ffb86c #ff79c6"),
    "Catppuccin": preset("Catppuccin", "#1e1e2e #181825 #313244 #45475a #585b70 #6c7086 #cdd6f4 #a6adc8 #7f849c #cba6f7 #89b4fa #a6e3a1 #94e2d5 #fab387 #f5c2e7"),
    "Catppuccin Macchiato": preset("Catppuccin Macchiato", "#24273a #1e2030 #363a4f #494d64 #5b6078 #6e738d #cad3f5 #a5adcb #8087a2 #eed49f #8aadf4 #a6da95 #8bd5ca #c6a0f6 #f5bde6"),
    "Catppuccin Latte": preset("Catppuccin Latte", "#eff1f5 #e6e9ef #ccd0da #bcc0cc #acb0be #9ca0b0 #4c4f69 #6c6f85 #8c8fa1 #8839ef #1e66f5 #40a02b #179299 #fe640b #ea76cb"),
    "Paper": preset("Paper", "#ffffff #f5f7fa #edf0f5 #e2e7ef #c1cad8 #8794a6 #202b3b #526176 #65748a #6246b5 #176b91 #287448 #328a57 #8851c5 #a03876"),
}

GREEK_THEMES = {
    # The major gods: seven light palettes, then seven dark.
    # Zeus — Storm-white sky, thunderhead blue and lightning gold (Light / Bright)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Zeus": preset("Zeus",
        "#f5f6f8 #e9ecf0 #dfe2e8 #d3d8e0 #ccd2db #8e96a4 "
        "#1c2230 #5e6676 #6e7686 #a07800 #3a5f9c #8a6600 #9c7400 #a67a00 #6a4f9c"),
    # Hera — Ivory, peacock teal, blue and green, pomegranate and royal violet (Light / Cool)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Hera": preset("Hera",
        "#f5f1ec #ebe5e0 #e0d9d4 #d6ccce #cdc2c4 #998e92 "
        "#2a2030 #6c6072 #7c7282 #0e6b6e #2c5a98 #4b7637 #5b8944 #a3303d #74408a"),
    # Athena — White marble + Aegean sky + oxidized bronze (Light / Cool)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Athena": preset("Athena",
        "#f1f3f0 #e4e9e7 #d8dfdc #cbdad9 #c8d0cd #939f9e "
        "#252b2c #737d7d #7b8580 #397b7d #496a8c #55745f #658770 #a96e3f #6d617f"),
    # Apollo — Sunlit marble + Attic pottery (Light / Warm)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Apollo": preset("Apollo",
        "#f5f0e6 #eae2d3 #dfd6c5 #d9c8a9 #d1c6b4 #9c9485 "
        "#292722 #817a6d #918a76 #b56d32 #496a8a #637447 #748754 #a34832 #765b7a"),
    # Aphrodite — Seashell blush, rose, sea foam, myrtle and coral (Light / Warm)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Aphrodite": preset("Aphrodite",
        "#fbf3f1 #f3e7e5 #eadcda #e5cfd0 #dccacb #a8959a "
        "#33222a #765f68 #887078 #a63d62 #24707c #567553 #668a62 #b85a33 #7f4a92"),
    # Demeter — Threshing-floor wheat, barley green, cornflower, poppy and pomegranate (Light / Warm)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Demeter": preset("Demeter",
        "#f6f1e1 #ece4cf #e1d8bf #d8cba8 #cfc3a5 #9e9378 "
        "#2d271a #6e644a #7f745a #925f0c #46658f #556f25 #66842f #a33f26 #873b58"),
    # Hermes — Quicksilver, road terracotta, olive and coin gold (Light / Neutral)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Hermes": preset("Hermes",
        "#f1f3f1 #e5e8e5 #d9ddd9 #ccd3d2 #c2c8c5 #8f9692 "
        "#1f2526 #5d6564 #6d7573 #a44a22 #3d6a84 #5f7428 #708a31 #80620c #634f93"),
    # Poseidon — Abyss, deep water, submerged stone, sea foam & kelp (Dark / Cool)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Poseidon": preset("Poseidon",
        "#080f14 #0d171d #122129 #18343c #1c2b31 #3d4f55 "
        "#d3dedc #66777c #526369 #3f9698 #527ba3 #527d69 #63947e #b77d4e #716b8c"),
    # Hades — Matte underworld black, ash grey and blood red (Dark / Neutral)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Hades": preset("Hades",
        "#0a0a0a #111111 #181818 #222222 #2c2c2c #555555 "
        "#dcdcdc #9a9a9a #767676 #e04848 #a3a8ae #d85050 #dc5e5e #e0605a #c98a8a"),
    # Artemis — Midnight indigo, moon silver, twilight violet and pale moon gold (Dark / Cool)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Artemis": preset("Artemis",
        "#11121e #171827 #1e2031 #282a3e #31344b #575a74 "
        "#e0e2ee #9a9db6 #777a94 #c4cdee #8aa8e0 #9e94d8 #b0a8e2 #e6d79a #d49ab8"),
    # Ares — Charcoal, blackened iron, bone, vermilion blood & fire bronze (Dark / Warm-Iron)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Ares": preset("Ares",
        "#171514 #211c1a #2b2522 #38302c #472522 #5a524c "
        "#e4ddd2 #877d73 #6f6861 #c09a55 #596b7a #697354 #7b8663 #d04a3e #765866"),
    # Hephaestus — Gunmetal anvil, verdigris bronze, copper and forge sparks (Dark / Iron)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Hephaestus": preset("Hephaestus",
        "#141617 #1b1e1f #232728 #2d3233 #384042 #5a6264 "
        "#dde3e1 #98a3a0 #78837f #5cc08e #d08a5a #4fa87a #62ba8c #e0a040 #b7a07a"),
    # Dionysus — Blackened Fig, dark plum, warm ivory, pomegranate & wine (Dark / Warm)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Dionysus": preset("Dionysus",
        "#211820 #2d2029 #382833 #4a3040 #42303a #5e5257 "
        "#e5d8c8 #88787d #71656b #c5a05a #687a9b #71875a #839d69 #c45a5a #a66a91"),
    # Hestia — Hearth-lit mocha, candle flame, olive, sage and ember (Dark / Warm)
    #   base     panel    surface  raised   border   disabled
    #   text     muted    comment  accent   secondary primary  primary_hover focus  number
    "Hestia": preset("Hestia",
        "#251c16 #2d231c #362a22 #43352a #4e3e31 #75624f "
        "#f0e3cf #b8a48a #957f68 #f2c45e #9fb29b #a9b56a #bcc77e #e98a5a #d7a0a8"),
}
BUILTINS.update(GREEK_THEMES)
DEFAULT = BUILTINS["Gruvbox Dark"]
_SWATCH_ROLES = {value: key for key, (_, value) in ROLES.items()}


def current_theme():
    app = QApplication.instance()
    return getattr(app, "theta_theme", DEFAULT)


def theme_color(value):
    """Resolve a semantic role, or a Gruvbox swatch from the base stylesheet, in the current theme."""
    colors = current_theme()["colors"]
    return colors.get(_SWATCH_ROLES.get(value, value), value)


def paint_font(widget, point_size, weight=QFont.Weight.Normal) -> QFont:
    """The typography theme's family for text ``widget`` paints itself, at a point size."""
    font = QFont(widget.font()) if widget is not None else QFont()
    font.setPointSizeF(point_size)
    font.setWeight(weight)
    return font


def validate_theme(value):
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        raise ValueError("A theme needs a name and a colors object.")
    name = value["name"].strip()
    if not name or len(name) > 60 or any(ord(c) < 32 for c in name):
        raise ValueError("Theme names must contain 1–60 printable characters.")
    colors = value.get("colors")
    if not isinstance(colors, dict) or set(colors) != set(ROLES):
        raise ValueError("Theme colors must include exactly the supported color roles.")
    if any(not isinstance(c, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colors.values()):
        raise ValueError("Use six-digit hex colors, for example #fabd2f.")
    return {"name": name, "colors": {key: colors[key].lower() for key in ROLES}}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


_BASE_STYLE = """
* { color: #ebdbb2; font-family: .AppleSystemUIFont, "Segoe UI", system-ui, sans-serif; font-size: 12px; }
QMainWindow, QDialog { background: #1d2021; }
QWidget { background: #282828; }
QMenuBar, QMenu, QToolBar, QStatusBar { background: #1d2021; }
QMenuBar::item { background: transparent; padding: 7px 12px; }
QMenuBar::item:selected, QMenu::item:selected { background: #504945; }
QToolBar { border: 0; spacing: 12px; padding: 8px; }
QToolBar QLabel, QToolBar QLabel#badge, QToolBar QWidget#toolbarSpacer { background: transparent; }
QToolBar::separator { background: #504945; width: 1px; margin: 5px; }
QDockWidget { font-weight: 600; }
QDockWidget::title { background: #32302f; padding: 9px; border-bottom: 1px solid #504945; }
QTabWidget::pane { border: 1px solid #3c3836; }
QTabBar::tab { background: #1d2021; color: #a89984; padding: 11px 18px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { background: #282828; color: #fabd2f; border-bottom: 2px solid #fabd2f; }
QTabBar::tab:hover { color: #ebdbb2; background: #32302f; }
QTabWidget[documentTabs="true"] { background: #1d2021; }
QTabWidget[documentTabs="true"]::pane { border: 0; }
QTabBar[documentTabs="true"], QWidget#documentTabStrip { border-bottom: 1px solid #504945; background: #1d2021; }
QTabBar[documentTabs="true"]::tab {
    background: #1d2021; color: #a89984; padding: 0 12px; font-size: 13px;
    margin-top: 4px; border: 1px solid transparent;
    border-right-color: #3c3836; border-bottom-color: #504945;
}
QTabBar[documentTabs="true"]::tab:last, QTabBar[documentTabs="true"]::tab:only-one,
QTabBar[documentTabs="true"]::tab:previous-selected { border-right-color: transparent; }
QTabBar[documentTabs="true"]::tab:!selected:hover { background: #32302f; color: #ebdbb2; }
QTabBar[documentTabs="true"]::tab:selected {
    background: #282828; color: #ebdbb2; border-color: #504945;
    border-bottom-color: #282828; border-top-left-radius: 7px; border-top-right-radius: 7px;
}
QTabBar[documentTabs="true"][activePane="false"]::tab:selected { color: #a89984; }
QTabBar[documentTabs="true"]::tab:focus { color: #ebdbb2; }
QTabBar[documentActive="false"]::tab:selected {
    background: #1d2021; color: #a89984; border-color: transparent;
    border-right-color: #3c3836; border-bottom-color: #504945;
}
QTabBar[documentTabs="true"]::close-button {
    image: url("@TAB_CLOSE@"); width: 16px; height: 16px; border-radius: 3px;
}
QTabBar[documentTabs="true"]::close-button:hover { background: #504945; image: url("@TAB_CLOSE_HOVER@"); }
QToolButton#openDocumentTab {
    background: #1d2021; color: #a89984; font-size: 22px;
    border: 0; border-bottom: 1px solid #504945; padding: 0;
}
QToolButton#openDocumentTab:hover, QToolButton#openDocumentTab:focus { background: #32302f; color: #ebdbb2; }
QToolButton#openDocumentTab::menu-indicator { image: none; width: 0; }
QLabel#brand { color: #fabd2f; font-size: 24px; font-weight: 700; padding-right: 12px; }
QLabel#muted { color: #a89984; }
QLabel#heading { font-size: 23px; font-weight: 600; }
QLabel#hubHeading { background: transparent; font-size: 32px; font-weight: 700; }
QLabel#hubCardTitle { font-size: 17px; font-weight: 700; }
QLabel#hubDialogTitle { font-size: 15px; font-weight: 700; }
QLabel#hubCardMeta, QLabel#hubCardSource, QLabel#hubStatus { font-size: 11px; }
QLabel#hubCardSource, QLabel#hubMembersHeading { font-weight: 600; }
QLabel#hubCardDescription { font-size: 12px; }
QLabel#cardTitle { font-size: 16px; font-weight: 600; }
QLabel#eyebrow { color: #83a598; font-size: 10px; font-weight: 700; }
QLabel#badge { background: #3c3836; color: #fabd2f; border-radius: 4px; padding: 5px 9px; }
QLabel#value { color: #b8bb26; font-size: 25px; font-weight: 600; }
QFrame#card, QFrame[configBox="true"] { background: #32302f; border: 1px solid #504945; border-radius: 5px; }
QFrame#card QLabel, QFrame[configBox="true"] QLabel { background: transparent; }
QFrame[figureCard="true"]:hover, QFrame[figureCard="true"]:focus { border-color: #fabd2f; }
QFrame[choiceEntry="true"] { background: #3c3836; border: 1px solid #504945; border-radius: 4px; }
QFrame[choiceEntry="true"] QLabel { background: transparent; }
QWidget[configBoxBody="true"] { background: transparent; }
QWidget[parameterBoolean="true"] { background: transparent; }
QPushButton, QToolButton { background: #3c3836; border: 1px solid #504945; border-radius: 4px; padding: 7px 12px; }
QPushButton:hover, QToolButton:hover { background: #504945; border-color: #a89984; }
QWidget#sectionMoveControls { background: transparent; }
QToolButton#sectionMoveButton { background: #3c3836; border: 1px solid #504945; border-radius: 4px; padding: 0; }
QToolButton#sectionMoveButton:hover, QToolButton#sectionMoveButton:focus { background: #504945; border-color: #fabd2f; }
QToolButton#sectionMoveButton:pressed { background: #282828; }
QToolButton#sectionMoveButton::up-arrow { image: url("@ARROW_UP@"); width: 18px; height: 18px; }
QToolButton#sectionMoveButton::down-arrow { image: url("@ARROW_DOWN@"); width: 18px; height: 18px; }
QToolButton#sectionMoveButton::up-arrow:disabled { image: url("@ARROW_UP_OFF@"); }
QToolButton#sectionMoveButton::down-arrow:disabled { image: url("@ARROW_DOWN_OFF@"); }
QPushButton:checked { background: #504945; color: #fabd2f; border-color: #fabd2f; font-weight: 600; }
QPushButton#primary { background: #b8bb26; color: #1d2021; border-color: #b8bb26; font-weight: 700; }
QPushButton#primary:hover { background: #c7c94b; }
QPushButton:disabled, QPushButton#primary:disabled { color: #665c54; background: #32302f; border-color: #3c3836; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: #1d2021; border: 1px solid #504945; border-radius: 3px; padding: 6px; min-height: 18px; selection-background-color: #665c54; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #d79921; }
QLineEdit[parameterInvalid="true"], QComboBox[parameterInvalid="true"], QSpinBox[parameterInvalid="true"], QDoubleSpinBox[parameterInvalid="true"] { border-color: #d79921; }
QComboBox { combobox-popup: 0; padding-right: 30px; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: top right; width: 24px; background: #3c3836; border: 0; border-left: 1px solid #504945; border-top-right-radius: 3px; border-bottom-right-radius: 3px; }
QComboBox::drop-down:hover { background: #504945; }
QComboBox::drop-down:on { background: #665c54; }
QComboBox::down-arrow { image: url("@ARROW_DOWN@"); width: 10px; height: 10px; }
QComboBox::down-arrow:disabled { image: url("@ARROW_DOWN_OFF@"); }
QComboBox QAbstractItemView { background: #32302f; border: 1px solid #504945; padding: 0; outline: 0; selection-background-color: #504945; selection-color: #fabd2f; }
QComboBox QAbstractItemView::item { min-height: 26px; padding: 0 8px; }
QSpinBox, QDoubleSpinBox { padding-right: 6px; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button { width: 0; height: 0; border: 0; }
QPlainTextEdit, QTextEdit { background: #1d2021; border: 0; padding: 10px; selection-background-color: #504945; font-family: Menlo, Monaco, 'Cascadia Code', 'Consolas', monospace; font-size: 12px; }
QTextEdit[parameterText="true"] { background: #1d2021; border: 1px solid #504945; border-radius: 3px; padding: 6px; min-height: 18px; selection-background-color: #665c54; font-family: ".AppleSystemUIFont", "Segoe UI", system-ui, sans-serif; }
QTextEdit[parameterText="true"]:focus { border-color: #d79921; }
QTreeWidget, QTreeView[thetaFileTree="true"], QTableWidget, QListWidget#resultsRunHistory { background: #282828; alternate-background-color: #32302f; border: 0; outline: 0; }
QTreeWidget::item, QTreeView[thetaFileTree="true"]::item, QListWidget#resultsRunHistory::item { padding: 6px 2px; }
QTreeWidget::item:selected, QTreeView[thetaFileTree="true"]::item:selected, QTableWidget::item:selected, QListWidget#resultsRunHistory::item:selected { background: #504945; color: #fabd2f; }
QHeaderView::section { background: #32302f; color: #a89984; border: 0; border-bottom: 1px solid #504945; padding: 8px; }
QTableWidget::item { padding: 7px; }
QProgressBar { background: #3c3836; border: 0; height: 5px; border-radius: 2px; }
QProgressBar::chunk { background: #b8bb26; border-radius: 2px; }
QSplitter::handle { background: #1d2021; }
QScrollArea { border: 0; }
QScrollBar:vertical { background: #282828; width: 9px; }
QScrollBar::handle:vertical { background: #504945; min-height: 25px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: #282828; height: 9px; }
QScrollBar::handle:horizontal { background: #504945; min-width: 25px; border-radius: 4px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox, QRadioButton { background: transparent; spacing: 8px; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #504945; border-radius: 3px; background: #1d2021; }
QCheckBox::indicator:hover { border-color: #a89984; }
QCheckBox::indicator:checked { background: #d79921; border-color: #d79921; image: url("@CHECK@"); }
QCheckBox::indicator:disabled { background: #32302f; border-color: #3c3836; }
QCheckBox:disabled { color: #665c54; }
QSlider { background: transparent; }
QSlider::groove:horizontal { height: 4px; background: #3c3836; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #d79921; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: #ebdbb2; }
QSlider::handle:horizontal:hover { background: #fabd2f; }
QStatusBar { color: #a89984; border-top: 1px solid #504945; }
QToolTip { background: #3c3836; color: #ebdbb2; border: 1px solid #665c54; padding: 5px; }
QStatusBar QLabel { background: transparent; }
QToolButton#footerReload { background: transparent; border: 0; padding: 0 6px; max-height: 1em; }
QLabel#swatch { border: 1px solid #504945; border-radius: 4px; min-width: 28px; min-height: 24px; }
QWidget#themeGallery, QScrollArea#themeSection, QWidget#themeViewport,
QWidget#themeCards, QWidget#displayScale, ToggleSlider[settingsToggle="true"] { background: transparent; }
QFrame#settingsRule { background: #504945; }
QPushButton#themeCard { background: #282828; border-radius: 7px; padding: 0; }
QPushButton#themeCard:hover { background: #3c3836; }
QPushButton#themeCard:checked { background: #282828; color: #ebdbb2; border-color: #fabd2f; }
QPushButton#themeCard:focus { border: 2px solid #d79921; }
QLabel#themeError { color: #d79921; }
QWidget#sideTabs, QWidget#sideTabsEdge { background: #282828; border-right: 1px solid #3c3836; }
QToolButton#sideTab, QToolButton#sideTabLogo {
    background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 9px 0; color: #a89984;
}
QToolButton#sideTabLogo { padding: 1px 0; }
QToolButton#sideTab:hover, QToolButton#sideTabLogo:hover,
QToolButton#sideTab:checked, QToolButton#sideTabLogo:checked,
QToolButton#sideTab:pressed, QToolButton#sideTabLogo:pressed { background: transparent; color: #ebdbb2; }
QToolButton#sideTab:focus, QToolButton#sideTabLogo:focus { border-color: #665c54; }
QFrame#launcherCard { background: #282828; border: 1px solid #504945; border-radius: 12px; }
QLineEdit#launcherInput { background: transparent; border: 0; border-bottom: 1px solid #504945; border-radius: 0; padding: 14px 18px; font-size: 15px; color: #ebdbb2; }
QListWidget#launcherList { background: transparent; border: 0; outline: 0; padding: 3px 0; }
QLabel#launcherHint { color: #928374; font-size: 10px; padding: 4px 0 0 0; }
QToolButton#iconChoice { background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 0; }
QToolButton#iconChoice:hover, QToolButton#iconChoice:focus { background: #32302f; border-color: #665c54; }
QToolButton#iconChoice:checked { background: #32302f; border-color: #fabd2f; }
QToolButton#sideTabBin { background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 2px 1px 3px 1px; color: #a89984; font-size: 9px; font-weight: 600; }
QToolButton#sideTabBin:hover, QToolButton#sideTabBin:checked { background: transparent; color: #ebdbb2; }
QToolButton#sideTabBin:focus { border-color: #665c54; }
QLineEdit#sideTabBinEditor { font-size: 10px; padding: 1px 3px; border: 1px solid #fabd2f; border-radius: 4px; background: #1d2021; color: #ebdbb2; }
QFrame#monitorProblemBar { background: #1d2021; border: 1px solid #3c3836; border-radius: 6px; }
QPushButton#monitorViewButton { padding: 4px 10px; }
QPushButton#monitorViewButton[steady="true"]:checked { font-weight: 400; }
QPushButton#monitorViewButton::menu-indicator { image: none; width: 0; }
QToolButton#legendChip { background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 3px 8px 3px 6px; color: #a89984; }
QToolButton#legendChip:checked { color: #ebdbb2; }
QToolButton#legendChip:hover { background: #3c3836; }
QToolButton#legendChip[popupMode="1"] { padding-right: 20px; }
QToolButton#legendChip::menu-button { border: 0; width: 16px; }
QToolButton#legendChip::menu-indicator { image: none; width: 0; }
QPushButton#breadcrumbButton { background: transparent; border: 0; padding: 0 2px; font-size: 23px; font-weight: 600; text-align: left; }
QPushButton#breadcrumbButton:hover, QPushButton#breadcrumbButton:pressed, QPushButton#breadcrumbButton:open, QPushButton#breadcrumbButton:focus { background: #504945; }
QPushButton#breadcrumbButton::menu-indicator { image: none; width: 0; }
QFrame#resultsChartCard { border: 1px solid #3c3836; border-radius: 5px; }
QFrame#resultsChartCard[flat="true"] { border: 0; }
QWidget#resultsCardCorner, QLabel#resultsCardValue { background: transparent; }
QLabel#resultsCardValue { font-weight: 600; }
QToolButton#monitorPlotHide { background: transparent; border: 0; border-radius: 3px; color: #928374; font-size: 15px; font-weight: 500; padding: 0 5px; }
QToolButton#monitorPlotHide:hover { background: #32302f; color: #ebdbb2; }
QToolButton#resultsSection { background: transparent; border: 0; border-bottom: 1px solid #3c3836; border-radius: 0; color: #83a598; font-size: 10px; font-weight: 700; padding: 6px 2px; text-align: left; }
QToolButton#resultsSection:hover { color: #ebdbb2; }
QWidget#resultsKpiStrip { background: transparent; }
QFrame#resultsKpi { background: #32302f; border: 1px solid #3c3836; border-radius: 6px; }
QFrame#resultsKpi:hover { border-color: #504945; }
QFrame#resultsKpi[primary="true"] { border: 1px solid #fabd2f; }
QFrame#resultsKpi QLabel { background: transparent; }
QLabel#resultsKpiName { font-weight: 600; }
QLabel#resultsKpiCaption { color: #928374; font-size: 10px; }
QLabel#resultsKpiValue { font-size: 15px; font-weight: 600; }
QPushButton#resultsChip { background: #32302f; border: 1px solid #3c3836; border-radius: 4px; padding: 5px 10px; }
QPushButton#resultsChip:checked { background: #3c3836; border-color: #fabd2f; color: #fabd2f; }
QFrame#resultsSparkline { background: #32302f; border: 1px solid #3c3836; border-radius: 5px; }
QFrame#resultsSparkline:hover { border-color: #504945; }
QFrame#resultsSparkline[focused="true"] { border: 1px solid #fabd2f; }
QListWidget#resultsPlotsList { background: #282828; border: 0; outline: 0; }
QListWidget#resultsPlotsList::item { padding: 3px 2px; }
QPushButton#knowledgeSpace { background: #32302f; border: 1px solid #3c3836; border-radius: 10px; padding: 0; }
QPushButton#knowledgeSpace:hover { background: #3c3836; border-color: #504945; }
QPushButton#knowledgeSpace:pressed { border-color: #fabd2f; }
QPushButton#knowledgeSpace:focus { border-color: #504945; }
QLabel#knowledgeHeader { color: #ebdbb2; font-size: 15px; font-weight: 600; }
QLabel#knowledgeSpaceIcon, QLabel#knowledgeSpaceTitle, QLabel#knowledgeSpaceDescription { background: transparent; }
QLabel#knowledgeSpaceTitle { color: #ebdbb2; font-size: 15px; font-weight: 600; }
QLabel#knowledgeSpaceDescription { color: #a89984; font-size: 12px; }
QWidget#knowledgeBar { background: #282828; border-bottom: 1px solid #3c3836; }
QPushButton#knowledgeBack { background: transparent; border: 0; color: #a89984; padding: 4px 6px; }
QPushButton#knowledgeBack:hover { color: #ebdbb2; background: #32302f; }
QTextBrowser#projectDocText { background: #282828; border: 1px solid #3c3836; border-radius: 6px; padding: 14px 22px; font-family: .AppleSystemUIFont, "Segoe UI", system-ui, sans-serif; font-size: 13px; }
QPlainTextEdit#projectDocEditor { background: #282828; border: 1px solid #3c3836; border-radius: 6px; padding: 14px 22px; font-family: Menlo, Monaco, 'Cascadia Code', 'Consolas', monospace; font-size: 13px; selection-background-color: #504945; }
QPlainTextEdit#projectDocEditor:focus { border-color: #504945; }
QLabel#configOk { color: #b8bb26; }
QLabel#configError { color: #d79921; }
"""


_CHEVRON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><polyline points="{points}" fill="none" '
            'stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>')
_CHEVRON_POINTS = {"UP": "2 6.5 5 3.5 8 6.5", "DOWN": "2 3.5 5 6.5 8 3.5", "CHECK": "2 5.2 4.2 7.4 8 2.8"}


def _chevron(direction, color):
    """Write a chevron in this color for spin-box arrows; Qt stylesheets can only load them from files."""
    folder = Path(tempfile.gettempdir()) / "thetaide_style"
    path = folder / f"chevron_{direction.lower()}_{color.lstrip('#')}.svg"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(_CHEVRON.format(points=_CHEVRON_POINTS[direction], color=color), encoding="utf-8")
    return path.as_posix()


@cache
def _tab_close_icon(color):
    folder = Path(tempfile.gettempdir()) / "thetaide_style"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"tab_close_{color.lstrip('#')}.svg"
    if not path.exists():
        source = Path(__file__).with_name("icons") / "close.svg"
        path.write_text(source.read_text(encoding="utf-8").replace("currentColor", color), encoding="utf-8")
    return path.as_posix()


_TITLE_EDITOR_STYLE = """
QLineEdit#groupEditor, QLineEdit#titleEditor { padding: 2px 8px; border-radius: 4px; }
QLineEdit#methodEditor, QLineEdit#newMethodEditor { padding: 2px 6px; border-radius: 4px; }
"""

@dataclass(frozen=True)
class TypographyRole:
    """A text style. Its selectors get its family and size, or with ``properties`` set, a widget class's
    ``<properties>Family`` and ``<properties>PixelSize`` properties, for text a delegate draws."""
    label: str
    size: int
    selectors: str
    properties: str = ""


# The value editors of parameter rows (configure_editor marks them), not their wrappers or descriptions.
_PARAMETER_EDITORS = ", ".join(f'{kind}[parameterManaged="true"]'
                               for kind in ("QLineEdit", "QComboBox", "QSpinBox", "QDoubleSpinBox"))


def _parameter_editors(state=""):
    return ", ".join(f"{selector}{state}" for selector in _PARAMETER_EDITORS.split(", "))


TYPOGRAPHY_ROLES = {
    "interface": TypographyRole("General interface", 13, '*, QTextEdit[parameterText="true"]'),
    "title": TypographyRole(
        "Experiment and run titles", 23, 'QLabel#heading, QPushButton#breadcrumbButton, QLineEdit#titleEditor, QLabel#hubHeading',
    ),
    "breadcrumb": TypographyRole(
        "Experiment group and path", 23, 'QLabel#heading[typographyRole="breadcrumb"], QPushButton#breadcrumbButton[typographyRole="breadcrumb"], QLineEdit#groupEditor',
    ),
    "section": TypographyRole(
        "Panel and section headings", 16,
        'QLabel#heading[typographyRole="section"], QLabel#cardTitle, QLabel#hubCardTitle, QLabel#hubDialogTitle',
    ),
    "subsection": TypographyRole(
        "Method and subsection headings", 14,
        'QLabel#cardTitle[typographyRole="methodGroup"], QLabel#muted[typographyRole="subsection"], '
        'QLineEdit#methodEditor, QLineEdit#newMethodEditor, '
        'QToolButton#resultsSection, QLabel#eyebrow[typographyRole="section"]',
    ),
    "subtitle": TypographyRole(
        "Subtitles and hints", 12,
        'QLabel#muted[typographyRole="subtitle"], QLabel#resultsKpiCaption, QLabel#launcherHint, '
        'QLabel#hubCardMeta, QLabel#hubCardSource, QLabel#hubStatus',
    ),
    "tree": TypographyRole("Explorer trees", 12, 'QTreeView[thetaFileTree="true"]'),
    "tree_group": TypographyRole("Tree group headings", 15, "ExplorerTree", properties="group"),
    "parameter_label": TypographyRole("Parameter labels", 13, "ParameterLabel"),
    "parameter_value": TypographyRole(
        "Parameter values", 13, _PARAMETER_EDITORS,
    ),
    "provenance": TypographyRole(
        "Inherited keys and source paths", 12,
        'ParameterLabel[typographyRole="literal"], QLabel#muted[typographyRole="provenance"]',
    ),
    "metric": TypographyRole("Highlighted metric values", 16, "QLabel#resultsCardValue, QLabel#resultsKpiValue"),
    "metric_table": TypographyRole("Metric table values", 12, "MetricComparisonTable"),
    "code": TypographyRole("Code and logs", 12, "QPlainTextEdit, QPlainTextEdit#projectDocEditor"),
    "doc_title": TypographyRole("Documentation titles", 30, ""),
    "doc_heading": TypographyRole("Documentation headings", 20, ""),
    "doc_body": TypographyRole("Documentation body", 15, ""),
}


@dataclass(frozen=True)
class TypographyTheme:
    """A complete type system: a family and size for every text role, plus weights and layout rules.

    A role missing from ``families`` uses the interface family, including one the user chose. An
    empty family means the platform's own font. ``sizes`` of None leaves sizes to the base stylesheet; otherwise a role
    missing from it uses the role's default size.
    """
    name: str
    description: str
    specimen: str
    families: dict = field(default_factory=dict)
    sizes: dict | None = field(default_factory=dict)
    display_weight: int = 600  # The weight of titles, for previews drawn outside the stylesheet.
    friendly_captions: bool = False  # "Learning rate" for learning_rate, with the key in the tooltip
    elide_titles: bool = False
    compact_trees: bool = False
    group_weight: int = 700  # The weight of tree group headings
    comparison_tables: bool = False  # Right-aligned tabular figures in metric tables
    css: str = ""

    def rules(self):
        def flag(value):
            return "true" if value else "false"
        return self.css + f"""
ParameterLabel {{ qproperty-friendlyCaption: {flag(self.friendly_captions)}; }}
TitleLabel {{ qproperty-elideTitle: false; }}
TitleLabel[typographyRole="document"] {{ qproperty-elideTitle: {flag(self.elide_titles)}; }}
ExplorerTree {{ qproperty-compactTypography: {flag(self.compact_trees)}; qproperty-groupWeight: {self.group_weight}; }}
MetricComparisonTable {{ qproperty-comparisonTypography: {flag(self.comparison_tables)}; }}
"""

    def size(self, role):
        return None if self.sizes is None else self.sizes.get(role, TYPOGRAPHY_ROLES[role].size)


_SERIF, _SANS, _MONO, _CRT = "Source Serif 4", "DM Sans", "JetBrains Mono", "VT323"

TYPOGRAPHY_THEMES = {
    "theta": TypographyTheme(
        "Theta", "The platform's own fonts at Theta's standard sizes.", "Aa Theta",
        families={"code": ""}, sizes=None,
        css="""
QLabel#heading[typographyRole="section"] { font-size: 23px; font-weight: 600; }
QLabel#cardTitle[typographyRole="methodGroup"],
QLineEdit#methodEditor, QLineEdit#newMethodEditor { font-size: 16px; font-weight: 600; }
QLineEdit#groupEditor, QLineEdit#titleEditor { font-size: 20px; font-weight: 600; }
""",
    ),
    # Light serif display type over a quiet geometric sans, after Anthropic's marketing pages.
    "editorial": TypographyTheme(
        "Editorial", "Light serif headlines over a quiet geometric sans, set like a research journal.", "Reward models",
        families={
            "interface": _SANS, "title": _SERIF, "breadcrumb": _SERIF, "section": _SERIF, "metric": _SERIF,
            "tree_group": _SERIF, "parameter_value": _MONO, "provenance": _MONO, "code": _MONO,
            "doc_title": _SERIF, "doc_heading": _SERIF, "doc_body": _SERIF,
        },
        sizes={
            "title": 26, "breadcrumb": 26, "section": 19, "subsection": 12, "tree": 13, "tree_group": 18,
            "parameter_value": 12,
            "provenance": 11, "metric": 22, "doc_title": 36, "doc_heading": 23, "doc_body": 16,
        },
        display_weight=400, group_weight=500, friendly_captions=True, elide_titles=True, compact_trees=True,
        comparison_tables=True,
        css="""
QLabel#heading, QPushButton#breadcrumbButton, QLineEdit#titleEditor, QLineEdit#groupEditor,
QLabel#hubHeading { font-weight: 400; }
TitleLabel { font-weight: 400; }
QLabel#heading[typographyRole="section"], QLabel#cardTitle, QLabel#hubCardTitle, QLabel#hubDialogTitle { font-weight: 500; }
QLabel#cardTitle[typographyRole="methodGroup"], QLabel#muted[typographyRole="subsection"],
QLineEdit#methodEditor, QLineEdit#newMethodEditor { color: #ebdbb2; font-weight: 600; }
QToolButton#resultsSection, QLabel#eyebrow[typographyRole="section"] { color: #a89984; font-weight: 600; }
QToolButton#resultsSection:hover { color: #ebdbb2; }
ParameterLabel { font-weight: 400; color: #a89984; }
ParameterLabel[typographyRole="parentParameter"] { font-weight: 500; color: #ebdbb2; }
QLabel#resultsKpiCaption, QLabel#launcherHint { color: #a89984; }
QLabel#resultsCardValue, QLabel#resultsKpiValue { font-weight: 400; }
""" + f"""
{_parameter_editors()} {{
    background: transparent; border: 0; border-bottom: 1px solid #504945; border-radius: 0; padding: 5px 4px;
}}
{_parameter_editors(":hover")} {{ border-bottom-color: #a89984; }}
{_parameter_editors(":focus")}, {_parameter_editors('[parameterInvalid="true"]')} {{ border-bottom-color: #d79921; }}
{_parameter_editors(":disabled")} {{ border-bottom-style: dotted; }}
QComboBox[parameterManaged="true"] {{ padding-right: 22px; }}
QComboBox[parameterManaged="true"]::drop-down {{ background: transparent; border: 0; width: 20px; }}
QComboBox[parameterManaged="true"]::drop-down:hover, QComboBox[parameterManaged="true"]::drop-down:on {{ background: transparent; }}
QTextEdit[parameterText="true"] {{ background: transparent; border-color: #3c3836; }}
""",
    ),
    "terminal": TypographyTheme(
        "Terminal", "Monospace everywhere, phosphor display type and raw config keys.", "> run_pipeline_",
        families={
            "interface": _MONO, "title": _CRT, "breadcrumb": _CRT, "section": _CRT, "metric": _CRT,
            "tree_group": _CRT, "doc_title": _CRT, "doc_heading": _CRT,
        },
        # VT323 is drawn small for its size, so its roles are set larger. Monospace parameter labels are
        # wider than the label column's proportional captions, so they are set a size down.
        sizes={
            "interface": 12, "title": 32, "breadcrumb": 32, "section": 24, "subsection": 12,
            "subtitle": 11, "parameter_label": 11, "parameter_value": 12, "provenance": 11,
            "tree_group": 22, "metric": 28, "doc_title": 44, "doc_heading": 30, "doc_body": 14,
        },
        display_weight=400, group_weight=400, elide_titles=True, compact_trees=True, comparison_tables=True,
        css="""
QLabel#heading, QPushButton#breadcrumbButton, QLineEdit#titleEditor, QLineEdit#groupEditor,
TitleLabel, QLabel#heading[typographyRole="section"], QLabel#cardTitle, QLabel#hubHeading,
QLabel#hubCardTitle, QLabel#hubDialogTitle, QLabel#resultsCardValue, QLabel#resultsKpiValue { font-weight: 400; }
QLabel#cardTitle[typographyRole="methodGroup"], QLabel#muted[typographyRole="subsection"],
QLineEdit#methodEditor, QLineEdit#newMethodEditor { color: #fabd2f; font-weight: 700; }
QToolButton#resultsSection, QLabel#eyebrow[typographyRole="section"] { color: #b8bb26; font-weight: 700; }
QToolButton#resultsSection:hover { color: #fabd2f; }
ParameterLabel { font-weight: 400; }
ParameterLabel[typographyRole="parentParameter"] { font-weight: 700; }
QLabel#resultsCardValue, QLabel#resultsKpiValue { color: #b8bb26; }
QLabel#resultsKpiCaption, QLabel#launcherHint { color: #928374; }
""",
    ),
}
DEFAULT_TYPOGRAPHY_THEME = "theta"
TYPOGRAPHY_SIZE_RANGE = (8, 48)
_TYPOGRAPHY_FONT_FILES = {
    _SANS: "fonts/DMSans-Variable.ttf",
    "IBM Plex Sans": "fonts/IBMPlexSans-Variable.ttf",
    _MONO: "terminal/vendor/JetBrainsMono-Variable.ttf",
    "Manrope": "fonts/Manrope-Variable.ttf",
    _SERIF: "fonts/SourceSerif4-Variable.ttf",
    _CRT: "fonts/VT323-Regular.ttf",
}


@cache
def _register_typography_fonts():
    root = Path(__file__).parent
    for path in _TYPOGRAPHY_FONT_FILES.values():
        QFontDatabase.addApplicationFont(str(root / path))


def typography_families():
    _register_typography_fonts()
    # Qt's stylesheet syntax uses a quoted family name. Offer only names we can represent as-is.
    families = (name for name in QFontDatabase.families() if not any(char in name for char in '"\\\r\n'))
    return sorted(families, key=lambda name: (name not in _TYPOGRAPHY_FONT_FILES, name.casefold()))


def typography_theme(key) -> TypographyTheme:
    return TYPOGRAPHY_THEMES.get(key, TYPOGRAPHY_THEMES[DEFAULT_TYPOGRAPHY_THEME])


def typography_overrides(theme_key, preferences):
    """The valid font family and size choices the user made for each role of one typography theme."""
    minimum, maximum = TYPOGRAPHY_SIZE_RANGE
    saved = preferences.get(theme_key, {}) if isinstance(preferences, dict) else {}
    saved = saved if isinstance(saved, dict) else {}
    entries = {key: saved[key] if isinstance(saved.get(key), dict) else {} for key in TYPOGRAPHY_ROLES}
    # Listing families needs the application's font database, so only when there is a family to check.
    available = set(typography_families()) if any(entry.get("family") for entry in entries.values()) else set()
    overrides = {}
    for key, entry in entries.items():
        family, size = entry.get("family"), entry.get("size")
        overrides[key] = {
            "family": family if isinstance(family, str) and family in available else "",
            "size": size if type(size) is int and minimum <= size <= maximum else None,
        }
    return overrides


def resolve_typography(theme_key, preferences):
    """Each role's family ("" for the platform font) and size (None to leave the base stylesheet's)."""
    theme = typography_theme(theme_key)
    overrides = typography_overrides(theme_key, preferences)
    interface = overrides["interface"]["family"] or theme.families.get("interface", "")
    resolved = {}
    for key in TYPOGRAPHY_ROLES:
        chosen = overrides[key]
        themed = theme.families[key] if key in theme.families else interface
        resolved[key] = {"family": chosen["family"] or themed, "size": chosen["size"] or theme.size(key)}
    return resolved


def _platform_family(key):
    system_font = QFontDatabase.SystemFont.FixedFont if key == "code" else QFontDatabase.SystemFont.GeneralFont
    return QFontDatabase.systemFont(system_font).family()


def default_typography_family(key, theme_key, preferences):
    """The family a role gets when the user has not chosen one, for the font picker's Default entry."""
    theme = typography_theme(theme_key)
    if key in theme.families:
        family = theme.families[key]
    elif key == "interface":
        family = ""
    else:
        family = typography_overrides(theme_key, preferences)["interface"]["family"] or theme.families.get("interface", "")
    return family or _platform_family(key)


def typography_style(key, zoom=1.0, styles=None) -> tuple[str, int]:
    """Resolve a text style to a font family and a size in display pixels."""
    entry = (styles or resolve_typography(DEFAULT_TYPOGRAPHY_THEME, {}))[key]
    family = entry["family"] or _platform_family(key)
    size = entry["size"] or TYPOGRAPHY_ROLES[key].size
    return family, max(6, round(size * zoom))


def stylesheet(theme, zoom: float = 1.0, *, typography: str = DEFAULT_TYPOGRAPHY_THEME, typography_choices=None):
    colors = theme["colors"]
    typeface = typography_theme(typography)
    if any(typeface.families.values()):
        _register_typography_fonts()  # A theme's own families are bundled; register them before use.
    source = _BASE_STYLE + _TITLE_EDITOR_STYLE + typeface.rules()
    style = re.sub(r"#[0-9a-fA-F]{6}", lambda m: colors[_SWATCH_ROLES[m[0]]], source)
    for direction in _CHEVRON_POINTS:
        style = style.replace(f"@ARROW_{direction}@", _chevron(direction, colors["text"]))
        style = style.replace(f"@ARROW_{direction}_OFF@", _chevron(direction, colors["disabled"]))
    style = style.replace("@CHECK@", _chevron("CHECK", colors["base"]))
    style = style.replace("@TAB_CLOSE@", _tab_close_icon(colors["muted"]))
    style = style.replace("@TAB_CLOSE_HOVER@", _tab_close_icon(colors["text"]))
    if abs(zoom - 1.0) > 1e-4:
        def _scale_font(m):
            size = int(m.group(1))
            scaled = max(6, round(size * zoom))
            return f"font-size: {scaled}px"
        style = re.sub(r"font-size:\s*(\d+)px", _scale_font, style)
    styles = resolve_typography(typography, typography_choices or {})
    for key, role in TYPOGRAPHY_ROLES.items():
        entry = styles[key]
        if role.properties:  # Always set, so a theme without them resets the last theme's.
            size = max(6, round(entry["size"] * zoom)) if entry["size"] is not None else 0
            style += (f'\n{role.selectors} {{ qproperty-{role.properties}Family: "{entry["family"]}"; '
                      f"qproperty-{role.properties}PixelSize: {size}; }}")
            continue
        declarations = []
        if entry["size"] is not None:
            declarations.append(f"font-size: {max(6, round(entry['size'] * zoom))}px;")
        if entry["family"]:
            declarations.append(f'font-family: "{entry["family"]}";')
        if role.selectors and declarations:
            style += f"\n{role.selectors} {{ {' '.join(declarations)} }}"
    return style


STYLE = stylesheet(DEFAULT)  # The stylesheet before the theme manager applies the selected theme.


APPEARANCE_VERSION = 2


class ThemeManager(QObject):
    changed = pyqtSignal()
    typography_changed = pyqtSignal()  # Font preferences or display scale changed
    committed = pyqtSignal(str)  # a theme the user chose to keep (not a builder preview)

    def __init__(self, path, parent=None, initial_theme: str | None = None, initial_zoom: float = 1.0,
                 *, typography: str = DEFAULT_TYPOGRAPHY_THEME, typography_choices=None):
        super().__init__(parent)
        self.path = Path(path)
        self.custom = {}
        self.active = copy.deepcopy(DEFAULT)
        self.error = None
        self.zoom = round(float(initial_zoom), 2)
        self.typography = typography
        self.typography_choices = typography_choices or {}
        # Widget that set_zoom() styled directly. A widget's own stylesheet overrides the
        # application's, so apply() must restyle it too or theme changes never reach it.
        self._style_target = None
        self._reload_custom()
        if initial_theme in self.themes():
            self.active = copy.deepcopy(self.themes()[initial_theme])
        self.apply(self.active, zoom=self.zoom)
        self._theme_watcher = QFileSystemWatcher(self)
        self._theme_watcher.directoryChanged.connect(self._refresh_custom)
        self._watch_theme_directory()
        self._theme_poll = QTimer(self)
        self._theme_poll.setInterval(500)
        self._theme_poll.timeout.connect(self._refresh_custom)
        self._theme_poll.start()

    def _watch_theme_directory(self):
        parent = str(self.path.parent)
        if self.path.parent.is_dir() and parent not in self._theme_watcher.directories():
            self._theme_watcher.addPath(parent)

    def _read_custom(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or set(data) != {"version", "themes"} \
                or data["version"] != APPEARANCE_VERSION or not isinstance(data["themes"], list):
            raise ValueError(f"Unsupported appearance settings format (expected version {APPEARANCE_VERSION} "
                             "with only 'version' and 'themes').")
        custom = {}
        for item in data["themes"]:
            theme = validate_theme(item)
            if theme["name"].casefold() in {name.casefold() for name in BUILTINS}:
                raise ValueError("A custom theme cannot replace a built-in theme.")
            custom[theme["name"]] = theme
        return custom

    def _reload_custom(self):
        self._custom_revision = file_revision(self.path)
        try:
            self.custom = self._read_custom()
            self.error = None
        except (OSError, ValueError, TypeError) as exc:
            self.error = f"Custom themes could not be loaded. {exc}"

    def _refresh_custom(self, _path=None):
        if file_revision(self.path) == self._custom_revision:
            return
        name = self.active["name"]
        previous = self.custom
        self._reload_custom()
        if previous.get(name) != self.custom.get(name):
            self.apply(self.custom.get(name, DEFAULT))

    def themes(self):
        return {**BUILTINS, **self.custom}

    def apply(self, theme, zoom: float | None = None):
        theme = validate_theme(theme)
        if zoom is not None:
            self.zoom = round(float(zoom), 2)
        app = QApplication.instance()
        app.theta_theme = copy.deepcopy(theme)
        self.active = copy.deepcopy(theme)
        colors = theme["colors"]
        palette = QPalette()
        for role, key in ((QPalette.ColorRole.Window, "panel"), (QPalette.ColorRole.Base, "base"),
                          (QPalette.ColorRole.AlternateBase, "surface"), (QPalette.ColorRole.Text, "text"),
                          (QPalette.ColorRole.WindowText, "text"), (QPalette.ColorRole.Button, "raised"),
                          (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.Highlight, "border"),
                          (QPalette.ColorRole.HighlightedText, "text"), (QPalette.ColorRole.PlaceholderText, "muted"),
                          (QPalette.ColorRole.ToolTipBase, "raised"), (QPalette.ColorRole.ToolTipText, "text"),
                          (QPalette.ColorRole.Link, "secondary")):
            palette.setColor(role, QColor(colors[key]))
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["disabled"]))
        app.setPalette(palette)
        sheet = stylesheet(theme, zoom=self.zoom, typography=self.typography, typography_choices=self.typography_choices)
        # QApplication.setStyleSheet repolishes each widget once per ancestor (O(widgets x depth):
        # ~15k restyles and ~2s for the main window), while QWidget.setStyleSheet restyles each
        # descendant about once. So once there is a style target, theme it alone: its dialogs,
        # menus, popups and tooltips are parented to it and inherit its sheet. The app-level sheet
        # only covers windows created without a parent, before the target exists.
        if not self._restyle_target(sheet):
            app.setStyleSheet(sheet)
        self.changed.emit()
        for widget in app.allWidgets():
            widget.update()

    def set_zoom(self, zoom: float, target_widget=None):
        """Update zoom factor and reapply current stylesheet without triggering full theme reload."""
        self.zoom = round(float(zoom), 2)
        self._refresh_stylesheet(target_widget)
        self.typography_changed.emit()

    def set_typography(self, theme: str, choices):
        """Switch to a typography theme with the user's font choices for its text roles."""
        if theme != self.typography or choices != self.typography_choices:
            self.typography = theme
            self.typography_choices = copy.deepcopy(choices)
            self._refresh_stylesheet()
            self.typography_changed.emit()

    def text_styles(self, *roles) -> tuple[tuple[str, int], ...]:
        styles = resolve_typography(self.typography, self.typography_choices)
        return tuple(typography_style(role, self.zoom, styles) for role in roles)

    def _refresh_stylesheet(self, target_widget=None):
        ss = stylesheet(self.active, zoom=self.zoom, typography=self.typography, typography_choices=self.typography_choices)
        if target_widget is None and self._restyle_target(ss):
            return
        target = target_widget or self.parent()
        if target is not None and hasattr(target, "setStyleSheet"):
            self._style_target = target
            target.setStyleSheet(ss)
        else:
            app = QApplication.instance()
            if app:
                app.setStyleSheet(ss)

    def _restyle_target(self, sheet):
        """Give the zoom target the new stylesheet; forget it if Qt has already deleted it.

        Returns True if a live target was restyled."""
        target = self._style_target
        if target is None:
            return False
        try:
            target.setStyleSheet(sheet)
        except RuntimeError:  # wrapped C++ widget was deleted
            self._style_target = None
            return False
        return True

    def select_by_name(self, name: str) -> bool:
        """Switch the active theme to *name* without writing to .appearance.json.

        Called by the :class:`SettingsManager` when a hot-reload or GUI
        selection changes ``appearance.theme`` in ``settings.toml``.

        Returns ``True`` if the named theme was found and applied.
        """
        self._reload_custom()
        theme = self.themes().get(name)
        if theme is None:
            return False
        self.apply(theme)
        return True

    def commit(self, theme):
        theme = validate_theme(theme)
        if theme["name"] in BUILTINS:
            if theme != BUILTINS[theme["name"]]:
                raise ValueError("Give your edited theme a new name to preserve the built-in preset.")
        else:
            if theme["name"].casefold() in {n.casefold() for n in BUILTINS}:
                raise ValueError("Choose a name different from the built-in themes.")
        # Read under the lock so another window's custom themes survive the save.
        with settings_lock(self.path):
            custom = self._read_custom()
            if theme["name"] not in BUILTINS:
                custom[theme["name"]] = theme
            write_json(self.path, {"version": APPEARANCE_VERSION, "themes": list(custom.values())})
            self._custom_revision = file_revision(self.path)
        self.custom = custom
        self._watch_theme_directory()
        self.apply(theme)
        self.committed.emit(theme["name"])
