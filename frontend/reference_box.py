"""The Reference box: the papers a component, a figure or a Hub package is tied to.

Papers come from the ``references`` of component manifests (docs/reference/REFERENCES.md). Each is a
form of its keys. With ``edit`` the fields write back to the manifest; without it they only show.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from src.app.core.references import bibtex, reference_page

from .config_panel.controls import SUBTLE_ICON_COLORS, ConfigBox, ParameterForm, _make_subtle_tool_button, _parameter_row
from .config_panel.editors import set_error
from .sidetabs import svg_icon
from .widgets import ExpandingTextEdit, label

KEYS = ("title", "authors", "venue", "year", "doi", "url", "pdf", "abstract")


def field_text(value) -> str:
    """A key's value as its field shows it."""
    return ", ".join(value) if isinstance(value, list) else "" if value is None else str(value)


def field_value(key, text):
    """What a field's text means for ``key``; None when it is empty."""
    text = " ".join(text.split())
    if key == "authors":
        return [name for part in text.split(",") if (name := part.strip())] or None
    if key == "year" and text.isdecimal():
        return int(text)
    return text or None


class ReferenceField(ExpandingTextEdit):
    """One key of a paper. An edit is saved when the field loses focus, not while typing."""

    def __init__(self, key, value, save=None):
        super().__init__(field_text(value))
        self.key, self.value, self.save = key, value, save
        self.setReadOnly(save is None)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:  # its own context menu
            self.commit()

    def commit(self):
        value = field_value(self.key, self.toPlainText())
        if self.save is None:
            return
        if value != self.value:
            try:
                self.save(self.key, value)
            except (OSError, ValueError) as exc:
                set_error(self, str(exc))
                return
            self.value = value
        set_error(self, None)


class ReferenceBox(ConfigBox):
    """Every paper's keys, with buttons for its PDF, page and BibTeX. Several papers fold to their titles.

    ``edit(reference, key, value)`` saves one key and returns the paper as saved, or raises ValueError.
    """

    def __init__(self, references, parent=None, *, edit=None):
        super().__init__(parent=parent, section="reference")
        self.references = list(references)
        self.edit = edit
        self.papers = []  # each paper's form
        header = self.set_header("Reference")
        if len(self.references) == 1:
            self._actions(header, 0)
            self.add_widget(self._form(0))
            return
        self._button(header, "copy", "Copy BibTeX for every paper",
                     lambda: self._copy("\n\n".join(map(bibtex, self.references))))
        for index in range(len(self.references)):
            self.add_widget(self._entry(index))

    def _entry(self, index):
        """One of several papers: its title, unfolding to its form."""
        entry = QWidget()
        entry.setProperty("configBoxBody", True)
        column = QVBoxLayout(entry)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(4)
        form = self._form(index)
        form.hide()
        disclosure = _make_subtle_tool_button("bin_collapsed", "Show or hide this paper", size=20, icon_size=10)
        disclosure.setCheckable(True)

        def show(shown):
            disclosure.setIcon(svg_icon("bin_expanded" if shown else "bin_collapsed", SUBTLE_ICON_COLORS))
            form.setVisible(shown)

        disclosure.toggled.connect(show)
        row.addWidget(disclosure, 0, Qt.AlignmentFlag.AlignTop)
        title = label(self.references[index]["title"], wrap=True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        form.fields["title"].textChanged.connect(lambda: title.setText(form.fields["title"].toPlainText()))
        row.addWidget(title, 1)
        self._actions(row, index)
        column.addLayout(row)
        column.addWidget(form)
        return entry

    def _form(self, index):
        reference = self.references[index]
        body = QWidget()
        body.setProperty("configBoxBody", True)
        form = ParameterForm(body)
        body.fields = {}

        def save(key, value):
            self.references[index] = self.edit(self.references[index], key, value)

        for key in KEYS:
            if self.edit is None and key not in reference:
                continue
            field = ReferenceField(key, reference.get(key), save if self.edit else None)
            form.addRow(key, _parameter_row(field, expand=True))
            body.fields[key] = field
        if reference.get("used_by"):
            form.addRow("used_by", _parameter_row(ReferenceField("used_by", reference["used_by"]), expand=True))
        self.papers.append(body)
        return body

    def _actions(self, layout, index):
        """The paper's buttons. They read it when clicked, so they follow an edit."""
        reference = self.references[index]
        if self.edit or reference.get("pdf"):
            self._button(layout, "file", "Open PDF", lambda: self._open(self.references[index].get("pdf")))
        if self.edit or reference_page(reference):
            self._button(layout, "open_external", "Open the paper's page",
                         lambda: self._open(reference_page(self.references[index])))
        self._button(layout, "copy", "Copy BibTeX", lambda: self._copy(bibtex(self.references[index])))

    @staticmethod
    def _button(layout, icon, tip, action):
        button = _make_subtle_tool_button(icon, tip, size=24, icon_size=14)
        button.clicked.connect(lambda _: action())
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)

    @staticmethod
    def _open(address):
        if address:
            QDesktopServices.openUrl(QUrl(address))

    @staticmethod
    def _copy(text):
        QApplication.clipboard().setText(text)
