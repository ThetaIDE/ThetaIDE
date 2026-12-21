"""Page, section and row layouts shared by the IDE preferences."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QPushButton, QVBoxLayout, QWidget

from .config_panel.controls import (
    ConfigBox, NUMBER_FIELD_WIDTH, PAGE_SPACING, PARAM_FIELD_WIDTH, PARAM_LABEL_WIDTH,
    ParameterForm, ParameterRow,
)
from .widgets import ToggleSlider, label


def settings_page():
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(PAGE_SPACING)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    return page


def settings_row(title, editor, *, help_text="", expand=False, actions=(), compact=False, tooltip=""):
    """Align preference editors and wrap the field below its caption when space is tight."""
    width = NUMBER_FIELD_WIDTH if compact else PARAM_FIELD_WIDTH
    form = ParameterForm(compact=True, label_width=PARAM_LABEL_WIDTH, field_width=width)
    caption = label(title, wrap=True)
    caption.setBuddy(editor)
    if tooltip:
        caption.setToolTip(tooltip)
    if isinstance(editor, ToggleSlider):
        editor.setProperty("settingsToggle", True)
        row = ParameterRow()
        row.addWidget(caption, 1)
        for action in actions:
            row.addWidget(action)
        row.addWidget(editor)
        if not editor.accessibleName():
            editor.setAccessibleName(title)
        form.addRow(row)
    else:
        form.addRow(caption, ParameterRow(editor, expand=expand, extra_actions=actions))
    if help_text:
        form.setVerticalSpacing(2)
        form.addRow(label(help_text, "muted", wrap=True))
        editor.setAccessibleDescription(help_text)
    return form


def settings_rule():
    rule = QFrame()
    rule.setObjectName("settingsRule")
    rule.setFixedHeight(1)
    return rule


class SettingsSection(ConfigBox):
    def __init__(self, title, description="", *, subsection=False):
        super().__init__(section=title)
        if subsection:
            self.setObjectName("")
            self.setProperty("configBox", False)
            self.setProperty("configBoxBody", True)
            self.layout.setContentsMargins(0, 0, 0, 0)
        self.title_label = label(title, "cardTitle", wrap=True)
        self.add_widget(self.title_label)
        if description:
            self.add_widget(label(description, "muted", wrap=True))

    def add_setting(self, title, editor, **options):
        self.add_layout(settings_row(title, editor, **options))

    def add_subsection(self, title):
        self.add_widget(settings_rule())
        section = SettingsSection(title, subsection=True)
        self.add_widget(section)
        return section

    def add_action(self, title, slot, tooltip=""):
        button = QPushButton(title)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        if tooltip:
            button.setToolTip(tooltip)
        self.layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
