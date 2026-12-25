"""Theta Hub browser: a grid of package cards for one audience of the shared registry.

The Component Hub (a sidebar panel) lists experiment components: every kind except app
plugins. The plugin Hub (a dialog from Settings) lists only app plugins, including
packages that add a panel alongside other capabilities (such as a sink with its panel).
Both read the same registry through one ``HubClient``.
"""
from __future__ import annotations

from typing import Dict, List

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFontMetrics, QIcon
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src.app.components.models import HubComponent

from ..sidetabs import svg_icon
from ..theme import current_theme, theme_color
from .client import HubClient

# Uninstall/remove are destructive in every theme, so they keep one red (with white text, which
# reads on it at 4.9:1) rather than borrowing a theme role that is orange or purple in some palettes.
DANGER, DANGER_HOVER, ON_DANGER = "#cc241d", "#e0352b", "#ffffff"

COLUMNS = 3           # cards per row when the view is wide enough
CARD_MIN_WIDTH = 250  # below three of these side by side, fewer columns
CARD_HEIGHT = 178
GRID_SPACING = 12
DESCRIPTION_LINES = 3

# kind: (filter label, singular label, icon, theme role of the icon tile)
_KINDS = {
    "experiment": ("Experiments", "Experiment", "kind_experiment", "accent"),
    "suite": ("Suites", "Suite", "kind_suite", "secondary"),
    "package": ("Packages", "Package", "kind_package", "secondary"),
    "site": ("Sites", "Site", "backend", "focus"),
    "scheduler": ("Sites", "Scheduler", "backend", "focus"),
    "method": ("Algorithms", "Algorithm", "kind_algorithm", "primary"),
    "algorithm": ("Algorithms", "Algorithm", "kind_algorithm", "primary"),
    "model": ("Models", "Model", "kind_model", "number"),
    "env": ("Environments", "Environment", "kind_env", "focus"),
    "datamodule": ("Data loaders", "Data loader", "kind_data", "secondary"),
    "evaluator": ("Evaluators", "Evaluator", "kind_evaluator", "accent"),
    "objective": ("Objectives", "Objective", "kind_evaluator", "accent"),
    "monitor": ("Monitors", "Monitor", "monitor", "focus"),
    "plotter": ("Plotters", "Plotter", "plots", "number"),
    "tuner": ("Tuners", "Tuner", "kind_tuner", "primary"),
    "plugin": ("Plugins", "Plugin", "kind_plugin", "accent"),
}

SORTS = (("default", "Registry order"), ("name_asc", "Name (A–Z)"),
         ("installed_first", "Installed first"), ("uninstalled_first", "Not installed first"))


REFERENCE_WIDTH = 560


def _display_kind(component: HubComponent) -> str:
    kind = component.kind.lower()
    if kind == "package":
        if component.provides_panel:
            return "plugin"
        for capability in component.capabilities:
            capability_kind = capability.get("kind")
            if capability_kind in ("site", "scheduler"):
                return capability_kind
    return kind


def _kind_info(component: HubComponent):
    kind = _display_kind(component)
    return _KINDS.get(kind, (kind.title() + "s", kind.title(), "components", "secondary"))


def _luminance(color: str) -> float:
    def channel(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    q = QColor(color)
    return 0.2126 * channel(q.redF()) + 0.7152 * channel(q.greenF()) + 0.0722 * channel(q.blueF())


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _text_on(background: str) -> str:
    """The theme's base or text color, whichever reads better on `background`. Some palettes have
    mid-tone roles neither reaches 4.5:1 on (Catppuccin Latte's orange and green); black or white then."""
    best = max((theme_color("base"), theme_color("text")), key=lambda c: _contrast(c, background))
    if _contrast(best, background) >= 4.5:
        return best
    return max(("#000000", "#ffffff"), key=lambda c: _contrast(c, background))


def _hover(color: str) -> str:
    """`color` nudged away from the background: lighter on dark themes, darker on light ones."""
    q = QColor(color)
    return q.lighter(115).name() if _luminance(theme_color("base")) < 0.5 else q.darker(115).name()


def _tint(color: str, alpha: float) -> str:
    q = QColor(color)
    return f"rgba({q.red()}, {q.green()}, {q.blue()}, {alpha})"


def _theme_key():
    """Identifies the active palette, so a restyle runs only when the theme really changed."""
    return tuple(sorted(current_theme()["colors"].items()))


def _filled_button_css(background: str, hover: str, foreground: str) -> str:
    return (
        "QPushButton {"
        f"  background-color: {background}; color: {foreground};"
        f"  border: 1px solid {background}; border-radius: 5px;"
        "  font-weight: 700; padding: 3px 14px;"
        "}"
        f"QPushButton:hover {{ background-color: {hover}; border-color: {hover}; }}"
        + _disabled_button_css()
    )


def _outline_button_css(color: str) -> str:
    return (
        "QPushButton {"
        f"  background: transparent; color: {color}; border: 1px solid {color};"
        "  border-radius: 5px; font-weight: 600; padding: 3px 14px;"
        "}"
        f"QPushButton:hover {{ background-color: {_tint(color, 0.12)}; }}"
        + _disabled_button_css()
    )


def _disabled_button_css():
    """Disabled look for the action buttons, in the current theme's muted colors."""
    return (
        "QPushButton:disabled {"
        f"  background-color: {theme_color('surface')}; color: {theme_color('disabled')};"
        f"  border-color: {theme_color('raised')};"
        "}"
    )


def _set_action_label(button, label, *, show_text=False):
    button.setToolTip(label)
    button.setAccessibleName(label)
    button.setText(label if show_text else "")
    if show_text:
        button.setIcon(QIcon())


class HubComponentCard(QFrame):
    """One package with its description, management actions and primary install control."""

    def __init__(self, component: HubComponent, client: HubClient | None, parent=None):
        super().__init__(parent)
        self.component = component
        self.client = client
        self.setObjectName("hubCard")
        self.setFixedHeight(CARD_HEIGHT)
        self.setMinimumWidth(CARD_MIN_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._styled_for = None  # the theme the colors below were last set for
        self.child_rows = {}
        self.references = None
        self._bulk_queue = []
        self._bulk_current = None
        self._bulk_install = False
        self._build_ui()
        if self.has_members and self.client is not None:
            self.client.installFinished.connect(self._bulk_finished)
            self.client.uninstallFinished.connect(self._bulk_finished)

    # ── Kind ─────────────────────────────────────────────────────────────────
    @property
    def is_bundle(self):
        return self.component.kind.lower() in ("suite", "package")

    @property
    def has_members(self):
        return self.is_bundle or self.component.kind.lower() == "experiment"

    @property
    def _develops(self):
        """Experiment components can be edited, copied and hidden; app plugins cannot."""
        return self.client is not None and not self.component.provides_panel

    # ── Construction ─────────────────────────────────────────────────────────
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.icon_tile = QLabel()
        self.icon_tile.setFixedSize(40, 40)
        self.icon_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.icon_tile, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = QLabel()
        self.title_label.setObjectName("hubCardTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        titles.addWidget(self.title_label)
        self.meta_label = QLabel()
        self.meta_label.setObjectName("hubCardMeta")
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        details = QHBoxLayout()
        details.addWidget(self.meta_label, 1)
        self.source_label = QLabel()
        self.source_label.setObjectName("hubCardSource")
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        details.addWidget(self.source_label)
        titles.addLayout(details)
        header.addLayout(titles, 1)
        layout.addLayout(header)

        self.desc_label = QLabel(self.component.description)
        self.desc_label.setObjectName("hubCardDescription")
        self.desc_label.setWordWrap(True)
        self.desc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.desc_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.desc_label.setToolTip(self.component.description)
        layout.addWidget(self.desc_label, 1)
        self.operation_error = QLabel()  # shown in place of the description after a failure
        self.operation_error.setObjectName("hubCardDescription")
        self.operation_error.setWordWrap(True)
        self.operation_error.setTextFormat(Qt.TextFormat.PlainText)
        self.operation_error.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.operation_error.hide()
        layout.addWidget(self.operation_error, 1)

        actions = QHBoxLayout()
        actions.setSpacing(2)
        self.act_uninstall = self._add_action(actions, "Uninstall…", "trash", lambda: self._prompt_and_uninstall())
        self.act_edit = self._add_action(actions, "Edit", "pencil", self._edit_component)
        self.act_copy = self._add_action(actions, "Create editable copy", "copy", self._deep_copy_component)
        self.act_reference = self._add_action(actions, "Reference", "documentation", self._show_references)
        self.act_repo = self._add_action(actions, "Open repository", "open_external", self._open_repository)
        self.btn_members = None
        if self.has_members:
            self.btn_members = self._action_button()
            self.btn_members.clicked.connect(self._show_members)
            self.members = None
            self._member_signature = None
            self._sync_members()
            actions.addWidget(self.btn_members)
        actions.addStretch()
        self.btn_action = QPushButton()
        self.btn_action.setFixedHeight(28)
        self.btn_action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_action.clicked.connect(self._on_action_clicked)
        actions.addWidget(self.btn_action)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        layout.addLayout(actions)
        layout.addWidget(self.progress_bar)

        # Fonts come from the window's stylesheet (typography roles), which reaches a card once it
        # joins the window and again on every typography change: measure text again each time.
        for label in (self.title_label, self.meta_label, self.desc_label):
            label.installEventFilter(self)
        self.update_action_state()
        self._apply_theme()

    def _action_button(self):
        button = QToolButton(self)
        button.setObjectName("hubCardAction")
        button.setFixedSize(24, 28)
        button.setIconSize(QSize(15, 15))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _add_action(self, layout, text, icon, callback):
        action = QAction(text, self)
        action.setData(icon)
        action.triggered.connect(lambda: callback())
        button = self._action_button()
        button.setDefaultAction(action)
        action.changed.connect(lambda: button.setVisible(action.isVisible() and action.isEnabled()))
        layout.addWidget(button)
        return action

    def _open_repository(self):
        QDesktopServices.openUrl(QUrl(self.component.repository))

    def _show_references(self):
        """The package's papers in a popup under the card's text."""
        from ..reference_box import ReferenceBox
        if self.references is not None:
            self.references.deleteLater()
        self.references = ReferenceBox(self.component.references, self)
        self.references.setWindowFlags(Qt.WindowType.Popup)
        width = max(self.width(), REFERENCE_WIDTH)
        QWidget.layout(self.references).setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)  # grows as papers unfold
        self.references.resize(width, 0)
        self.references.move(self.desc_label.mapToGlobal(QPoint(0, 0)))
        self.references.show()

    def _sync_members(self):
        """The packages a suite or experiment includes, each installable on its own."""
        if self._bulk_current is not None:
            return
        ids = {*self.component.provides, *self.component.dependency_ids}
        children, visited = [], {self.component.id}

        def collect(parent, member_ids):
            for child in (self.client.components if self.client is not None else ()):
                if child.id in visited or not (child.suite == parent.id or child.id in member_ids):
                    continue
                visited.add(child.id)
                if child.kind.lower() in ("suite", "package"):
                    collect(child, {*child.provides, *child.dependency_ids})
                else:
                    children.append(child)

        collect(self.component, ids)
        signature = (self.component.name, tuple((child.id, child.name, child.kind) for child in children))
        if signature == self._member_signature:
            return
        self._member_signature = signature
        self.btn_members.setText(f"Contents ({len(children)})")
        self.btn_members.setToolTip(self.btn_members.text())
        self.btn_members.setVisible(bool(children))

        if self.members is not None:
            self.members.hide()
            self.members.deleteLater()
        self.child_rows.clear()
        # A popup is only a window while shown, so building it never flashes one.
        self.members = QFrame(self, Qt.WindowType.Popup)
        self.members.setObjectName("hubMembers")
        member_layout = QVBoxLayout(self.members)
        member_layout.setContentsMargins(12, 10, 12, 10)
        member_layout.setSpacing(6)
        heading = QLabel(f"{self.component.name} includes")
        heading.setObjectName("hubMembersHeading")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        member_layout.addWidget(heading)
        for child in children:
            row = QHBoxLayout()
            member_label = QLabel(f"{child.name}  ·  {_kind_info(child)[1]}")
            member_label.setTextFormat(Qt.TextFormat.PlainText)
            row.addWidget(member_label, 1)
            button = QPushButton()
            button.setFixedHeight(26)
            button.clicked.connect(lambda checked=False, cid=child.id: self._member_action(cid))
            row.addWidget(button)
            member_layout.addLayout(row)
            self.child_rows[child.id] = (child, button)
        bulk = QHBoxLayout()
        bulk.addStretch()
        self.btn_install_all = QPushButton()
        self.btn_uninstall_all = QPushButton()
        _set_action_label(self.btn_install_all, "Install all")
        _set_action_label(self.btn_uninstall_all, "Uninstall all")
        for button in (self.btn_install_all, self.btn_uninstall_all):
            button.setFixedHeight(26)
            bulk.addWidget(button)
        self.btn_install_all.clicked.connect(lambda: self._start_bulk(True))
        self.btn_uninstall_all.clicked.connect(lambda: self._start_bulk(False))
        member_layout.addLayout(bulk)

    def _show_members(self):
        self.update_action_state()
        self.members.adjustSize()
        self.members.move(self.btn_members.mapToGlobal(QPoint(0, self.btn_members.height() + 2)))
        self.members.show()

    # ── Theme ────────────────────────────────────────────────────────────────
    def changeEvent(self, event):
        # A theme switch sets the application palette, which reaches every widget as a PaletteChange
        super().changeEvent(event)
        if (event.type() == QEvent.Type.PaletteChange and self._styled_for is not None  # built and styled
                and self._styled_for != _theme_key()):
            self._apply_theme()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide_texts()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FontChange:
            self._fit_text()
        return super().eventFilter(watched, event)

    def _fit_text(self):
        lines = QFontMetrics(self.desc_label.font()).lineSpacing() * DESCRIPTION_LINES
        self.desc_label.setMaximumHeight(lines + 2)
        self.operation_error.setMaximumHeight(lines + 2)
        self._elide_texts()

    def _meta_text(self):
        parts = [_kind_info(self.component)[1], f"v{self.component.version}"]
        if self.component.author.name and self.component.author.name != "Unknown":
            parts.append(self.component.author.name)
        return "  ·  ".join(parts)

    def _elide_texts(self):
        for label, text in ((self.title_label, self.component.name), (self.meta_label, self._meta_text())):
            label.setText(QFontMetrics(label.font()).elidedText(text, Qt.TextElideMode.ElideRight, max(40, label.width())))
            label.setToolTip(text)

    def _apply_theme(self):
        """Set every color on the card from the current theme. Runs when built and on theme switches."""
        self._styled_for = _theme_key()
        self.setStyleSheet(
            f"QFrame#hubCard {{ background: {theme_color('surface')}; border: 1px solid {theme_color('border')};"
            " border-radius: 8px; }"
            f"QFrame#hubCard:hover {{ border-color: {theme_color('secondary')}; }}"
            f"QFrame#hubMembers {{ background: {theme_color('panel')}; border: 1px solid {theme_color('border')}; }}"
            "QLabel { background: transparent; }"
            "QToolButton#hubCardAction { background: transparent; border: none; padding: 0; }"
            f"QToolButton#hubCardAction:hover, QToolButton#hubCardAction:focus {{ background: {theme_color('raised')}; }}"
        )
        _, _, icon, role = _kind_info(self.component)
        self.icon_tile.setStyleSheet(f"background: {_tint(theme_color(role), 0.16)}; border-radius: 9px;")
        self.icon_tile.setPixmap(svg_icon(icon, {(QIcon.Mode.Normal, QIcon.State.Off): role}, size=22).pixmap(22, 22))
        # Colors only: fonts belong to the window's stylesheet, where typography themes set them.
        self.title_label.setStyleSheet(f"color: {theme_color('text')};")
        self.meta_label.setStyleSheet(f"color: {theme_color('comment')};")
        self.desc_label.setStyleSheet(f"color: {theme_color('text')};")
        self.operation_error.setStyleSheet(f"color: {DANGER};")
        icon_colors = {(QIcon.Mode.Normal, QIcon.State.Off): "text",
                       (QIcon.Mode.Disabled, QIcon.State.Off): "disabled"}
        for action in (self.act_uninstall, self.act_edit, self.act_copy, self.act_reference, self.act_repo):
            action.setIcon(svg_icon(action.data(), icon_colors, size=15))
        if self.btn_members is not None:
            self.btn_members.setIcon(svg_icon("kind_package", icon_colors, size=15))
        self._style_source()
        self._style_action_button()
        self._fit_text()

    def _style_source(self):
        role = "primary" if self.component.has_update else "muted"
        self.source_label.setStyleSheet(f"color: {theme_color(role)};")

    def _style_action_button(self):
        """Color the action buttons for their role. Leaves text and enabled state alone, so a theme
        switch during an install doesn't reset "Installing…" or re-enable the button."""
        role = self.btn_action.objectName()
        install = theme_color("primary")
        install_ink = _text_on(install)
        install_css = _filled_button_css(install, theme_color("primary_hover"), install_ink)
        uninstall_css = _outline_button_css(DANGER)
        install_icon = svg_icon("download", {(QIcon.Mode.Normal, QIcon.State.Off): install_ink,
                                            (QIcon.Mode.Disabled, QIcon.State.Off): "disabled"}, size=16)
        uninstall_icon = svg_icon("trash", {(QIcon.Mode.Normal, QIcon.State.Off): "text",
                                          (QIcon.Mode.Disabled, QIcon.State.Off): "disabled"}, size=16)
        if role == "actionUninstall":
            css = uninstall_css
        elif role == "actionUpdate":
            update = theme_color("secondary")
            css = _filled_button_css(update, _hover(update), _text_on(update))
        else:
            css = install_css
        self.btn_action.setStyleSheet(css)
        if not self.btn_action.text():
            self.btn_action.setIcon(uninstall_icon if role == "actionUninstall" else install_icon)
        if self.has_members:
            self.btn_install_all.setStyleSheet(install_css)
            self.btn_install_all.setIcon(install_icon)
            self.btn_uninstall_all.setStyleSheet(uninstall_css)
            self.btn_uninstall_all.setIcon(uninstall_icon)
            for child, button in self.child_rows.values():
                button.setStyleSheet(uninstall_css if child.is_installed else install_css)
                if not button.text():
                    button.setIcon(uninstall_icon if child.is_installed else install_icon)

    # ── State ────────────────────────────────────────────────────────────────
    def update_action_state(self):
        """Refresh text, visibility and roles from the component's installation state."""
        current = self.client.get_component(self.component.id) if self.client is not None else None
        if current is not None:
            self.component = current
        comp = self.component
        unmanaged = comp.is_installed and not comp.is_managed

        if comp.is_installed and comp.has_update:
            _set_action_label(self.btn_action, "Update", show_text=True)
            self.btn_action.setToolTip(f"Update to v{comp.version}")
            self.btn_action.setObjectName("actionUpdate")
        elif comp.is_installed:
            _set_action_label(self.btn_action, "Uninstall")
            self.btn_action.setObjectName("actionUninstall")
        else:
            _set_action_label(self.btn_action, "Install")
            self.btn_action.setObjectName("actionInstall")
        self.btn_action.setVisible(not unmanaged)
        self.btn_action.setEnabled(True)

        if unmanaged:
            badge = {"user": "Your source", "bundled": "Bundled"}.get(comp.installed_origin, "Not managed")
        elif comp.installed_problem:
            badge = "Can't load"
        elif comp.has_update:
            badge = "Update available"
        elif comp.extra.get("local_source") == "local":
            badge = "Local"
        else:
            badge = ""
        tips = {"Your source": "Your own component in the workspace; edit it in the Components panel.",
                "Bundled": "Ships with ThetaIDE.", "Local": "A retained local copy, not from the registry.",
                "Can't load": f"Theta cannot use the installed copy: {comp.installed_problem}",
                "Update available": f"Installed: v{comp.installed_version}"}
        self.source_label.setToolTip(tips.get(badge, ""))
        self.source_label.setText(badge)
        self.source_label.setVisible(bool(badge))
        self._style_source()

        self.act_uninstall.setVisible(comp.has_update)
        self.act_uninstall.setEnabled(self.client is not None and comp.id not in self.client._busy)
        self.act_edit.setVisible(self._develops)
        self.act_edit.setEnabled(comp.is_installed)
        self.act_copy.setVisible(self._develops and comp.kind != "experiment")
        self.act_copy.setEnabled(comp.is_installed)
        self.act_reference.setVisible(bool(comp.references))
        self.act_repo.setVisible(bool(comp.repository))

        busy = self._bulk_current is not None
        if self.has_members:
            for child_id, (child, button) in list(self.child_rows.items()):
                child = (self.client.get_component(child_id) or child) if self.client is not None else child
                self.child_rows[child_id] = (child, button)
                _set_action_label(button, "Uninstall" if child.is_installed else "Install")
                button.setVisible(not child.is_installed or child.is_managed)
                button.setEnabled(not busy and (self.client is None or child.id not in self.client._busy))
            rows = [child for child, _ in self.child_rows.values()]
            self.btn_install_all.setVisible(any(not child.is_installed for child in rows))
            self.btn_uninstall_all.setVisible(any(child.is_installed and child.is_managed for child in rows))
            self.btn_install_all.setEnabled(not busy)
            self.btn_uninstall_all.setEnabled(not busy)
            self.btn_action.setEnabled(not busy)
        self._style_action_button()
        if self.desc_label.toolTip() != comp.description:
            self.desc_label.setText(comp.description)
            self.desc_label.setToolTip(comp.description)
        self._elide_texts()
        if self.client is not None and comp.id in self.client._busy:
            self.btn_action.setEnabled(False)
            _set_action_label(self.btn_action, "Working…", show_text=True)
            self.progress_bar.show()

    def set_progress(self, percent: int):
        self.progress_bar.setValue(percent)

    def show_error(self, message: str):
        self.operation_error.setText(message)
        self.operation_error.setToolTip(message)
        self.operation_error.show()
        self.desc_label.hide()

    def clear_error(self):
        self.operation_error.hide()
        self.desc_label.show()

    # ── Actions ──────────────────────────────────────────────────────────────
    def _on_action_clicked(self):
        self.clear_error()
        self.btn_action.setEnabled(False)
        if self.component.is_installed and not self.component.has_update:
            self._prompt_and_uninstall()
        else:
            _set_action_label(self.btn_action, "Installing…", show_text=True)
            self.progress_bar.setValue(0)
            self.progress_bar.show()
            self.client.install_async(self.component)

    def _prompt_and_uninstall(self):
        if UninstallComponentDialog(self.component.name, parent=self).exec() != QDialog.DialogCode.Accepted:
            self.update_action_state()
            return
        self.clear_error()
        self.btn_action.setEnabled(False)
        _set_action_label(self.btn_action, "Uninstalling…", show_text=True)
        self.client.uninstall_async(self.component)

    def _member_action(self, component_id):
        child, button = self.child_rows[component_id]
        if component_id in self.client._busy:
            return
        if child.is_installed:
            if UninstallComponentDialog(child.name, parent=self).exec() != QDialog.DialogCode.Accepted:
                return
            _set_action_label(button, "Uninstalling…", show_text=True)
            button.setEnabled(False)
            self.client.uninstall_async(child)
        else:
            _set_action_label(button, "Installing…", show_text=True)
            button.setEnabled(False)
            self.client.install_async(child)

    def _start_bulk(self, install):
        children = [child for child, _ in self.child_rows.values()
                    if child.is_installed != install and (install or child.is_managed)]
        if not children or self._bulk_current is not None:
            return
        if not install and UninstallComponentDialog(
                f"all {len(children)} installed components in {self.component.name}", parent=self
        ).exec() != QDialog.DialogCode.Accepted:
            return
        self._bulk_install = install
        self._bulk_queue = children
        self._next_bulk()

    def _next_bulk(self):
        if not self._bulk_queue:
            self._bulk_current = None
            self._sync_members()
            self.update_action_state()
            return
        child = self._bulk_queue.pop(0)
        self._bulk_current = child.id
        self.update_action_state()
        _set_action_label(self.child_rows[child.id][1],
                          "Installing…" if self._bulk_install else "Uninstalling…", show_text=True)
        if self._bulk_install:
            self.client.install_async(child)
        else:
            self.client.uninstall_async(child)

    def _bulk_finished(self, component_id, success, message):
        if component_id != self._bulk_current:
            return
        if not success:
            self._bulk_queue.clear()
        self._bulk_current = None
        self._next_bulk()

    def _development_actions(self):
        from ..component_actions import ComponentDevelopmentActions
        return ComponentDevelopmentActions(self.client.workspace_dir, self, self.client)

    def _with_installed_config(self, action):
        try:
            config = self.client.local_components.installed_config(self.component, self.client.installer)
        except Exception as exc:
            QMessageBox.warning(self, "Component unavailable", str(exc))
            return
        action(config)

    def _edit_component(self):
        self._with_installed_config(self._development_actions().edit)

    def _deep_copy_component(self):
        self._with_installed_config(self._development_actions().deep_copy)


class UninstallComponentDialog(QDialog):
    """Confirm uninstall; the user's own config files are never removed."""

    def __init__(self, component_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Uninstall")
        self.setFixedWidth(430)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)
        title = QLabel(f"Uninstall {component_name}?")
        title.setObjectName("hubDialogTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setStyleSheet(f"color: {theme_color('text')};")
        layout.addWidget(title)
        desc = QLabel(
            "The installed package, including its default profiles, will be removed. It can be "
            "installed again from the Hub. Your files in the workspace config tree, including "
            "overrides of this package's profiles, are kept."
        )
        desc.setObjectName("hubCardDescription")
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color: {theme_color('muted')};")
        layout.addWidget(desc)
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        buttons.addStretch()
        confirm = QPushButton("Uninstall")
        confirm.setStyleSheet(_filled_button_css(DANGER, DANGER_HOVER, ON_DANGER))
        confirm.clicked.connect(self.accept)
        buttons.addWidget(confirm)
        layout.addLayout(buttons)


class HubView(QWidget):
    """Search, kind filter and a card grid for one audience: "components" or "plugins"."""

    close_requested = pyqtSignal()

    def __init__(self, client: HubClient, audience: str = "components", show_close: bool = False, parent=None):
        super().__init__(parent)
        if audience not in ("components", "plugins"):
            raise ValueError(f"Unknown Hub audience: {audience!r}")
        self.client = client
        self.audience = audience
        self.active_kind: str | None = None
        self.sort_mode = "default"
        self.cards: Dict[str, HubComponentCard] = {}
        self._ordered: List[str] = []
        self._kind_choices = None
        self._columns = 0
        self._column_limit = COLUMNS
        self._styled_for = None
        self._build_ui(show_close)
        self._apply_theme()
        self._wire_client()
        if self.client.components:
            self._populate_cards(self.client.components)
            if self.visible_ids():
                self._set_status(self.client.registry_notice)
            else:
                self.empty_label.hide()
        self.client.fetch_index_async()

    # ── Construction ─────────────────────────────────────────────────────────
    def _build_ui(self, show_close):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 12, 16, 12)
        main_layout.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self.heading = self.btn_search = self.btn_layout = None
        if self.audience == "components":
            self.heading = QLabel("Theta Hub")
            self.heading.setObjectName("hubHeading")
            self.heading.setContentsMargins(0, 8, 0, 8)
            main_layout.addWidget(self.heading)

        self.search_input = QLineEdit(self)
        search_label = "Search plugins" if self.audience == "plugins" else "Search components"
        self.search_input.setPlaceholderText(search_label)
        self.search_input.setAccessibleName(search_label)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(100 if self.heading is not None else 140)
        self.search_input.textChanged.connect(self._apply_filters)
        if self.audience == "components":
            self.search_input.hide()
            self.search_input.installEventFilter(self)
            self.btn_search = self._toolbar_button(search_label)
            self.btn_search.setCheckable(True)
            self.btn_search.toggled.connect(self._toggle_search)
            top_bar.addWidget(self.btn_search)

            self.btn_layout = self._toolbar_button("Switch to one column")
            self.btn_layout.setCheckable(True)
            self.btn_layout.toggled.connect(self._toggle_layout)
            top_bar.addWidget(self.btn_layout)
        else:
            top_bar.addWidget(self.search_input, 1)

        self.btn_filter = self._toolbar_button("Sort and filter")
        self.btn_filter.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.btn_filter)
        menu.addSection("Sort")
        self.sort_actions = QActionGroup(menu)
        for mode, label in SORTS:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(mode == self.sort_mode)
            action.setData(mode)
            self.sort_actions.addAction(action)
        self.sort_actions.triggered.connect(lambda action: self.set_sort(action.data()))
        self.show_installed = QAction("Show installed components", menu, checkable=True)
        self.show_installed.setChecked(True)
        self.local_only = QAction("Local components only", menu, checkable=True)
        if self.audience == "components":
            menu.addSection("Show")
            menu.addAction(self.show_installed)
            menu.addAction(self.local_only)
        self.show_installed.toggled.connect(self._apply_filters)
        self.local_only.toggled.connect(self._apply_filters)
        self.btn_filter.setMenu(menu)
        top_bar.addWidget(self.btn_filter)

        self.btn_refresh = self._toolbar_button("Reload the registry")
        self.btn_refresh.clicked.connect(self._reload_registry)
        top_bar.addWidget(self.btn_refresh)
        if self.audience == "components":
            top_bar.addWidget(self.search_input, 1)
            top_bar.addStretch()
        main_layout.addLayout(top_bar)

        body = QHBoxLayout()
        body.setSpacing(12)
        main_layout.addLayout(body, 1)

        self.kind_list = QListWidget(self)
        self.kind_list.setAccessibleName("Component categories")
        self.kind_list.setFrameShape(QFrame.Shape.NoFrame)
        self.kind_list.setFixedWidth(156)
        self.kind_list.setSpacing(2)
        self.kind_list.setUniformItemSizes(True)
        self.kind_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.kind_list.currentItemChanged.connect(self._kind_changed)
        self.kind_list.hide()
        body.addWidget(self.kind_list)

        results = QVBoxLayout()
        body.addLayout(results, 1)

        self.status_label = QLabel("Loading the registry…")
        self.status_label.setObjectName("hubStatus")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        results.addWidget(self.status_label)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.card_container = QWidget()
        outer = QVBoxLayout(self.card_container)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        outer.setContentsMargins(0, 2, 4, 2)
        self.scroll_area.setMinimumWidth(
            CARD_MIN_WIDTH + outer.contentsMargins().right() + self.scroll_area.verticalScrollBar().sizeHint().width()
        )
        self.grid = QGridLayout()
        self.grid.setSpacing(GRID_SPACING)
        outer.addLayout(self.grid)
        self.empty_label = QLabel()
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        outer.addWidget(self.empty_label)
        outer.addStretch()
        self.scroll_area.setWidget(self.card_container)
        self.scroll_area.viewport().installEventFilter(self)
        results.addWidget(self.scroll_area, 1)

        self.btn_close = None
        if show_close:
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.close_requested.emit)
            main_layout.addWidget(self.btn_close, 0, Qt.AlignmentFlag.AlignRight)

    def _toolbar_button(self, label):
        button = QToolButton(self)
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setFixedSize(30, 30)
        button.setIconSize(QSize(18, 18))
        button.setStyleSheet("QToolButton { padding: 0; } QToolButton::menu-indicator { image: none; width: 0; }")
        return button

    def _wire_client(self):
        self.client.indexLoaded.connect(self._on_index_loaded)
        self.client.fetchFailed.connect(self._on_fetch_failed)
        self.client.installProgress.connect(self._on_install_progress)
        self.client.installFinished.connect(self._on_install_finished)
        self.client.uninstallFinished.connect(self._on_uninstall_finished)

    # ── Theme and layout ─────────────────────────────────────────────────────
    def changeEvent(self, event):
        super().changeEvent(event)  # cards restyle themselves; this covers the view controls
        if (event.type() == QEvent.Type.PaletteChange and self._styled_for is not None
                and self._styled_for != _theme_key()):
            self._apply_theme()

    def _apply_theme(self):
        self._styled_for = _theme_key()
        normal = {(QIcon.Mode.Normal, QIcon.State.Off): "text"}
        self.btn_filter.setIcon(svg_icon("filter", normal, size=18))
        self.btn_refresh.setIcon(svg_icon("reload", normal, size=18))
        if self.btn_search is not None:
            self.btn_search.setIcon(svg_icon("search", normal, size=18))
            self._update_layout_icon()
        self.kind_list.setStyleSheet(f"""
            QListWidget {{ background: transparent; color: {theme_color('muted')}; }}
            QListWidget::item {{
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 8px 10px;
            }}
            QListWidget::item:hover {{
                background: {theme_color('surface')};
                color: {theme_color('text')};
            }}
            QListWidget::item:selected {{
                background: {theme_color('surface')};
                border-color: {theme_color('accent')};
                color: {theme_color('accent')};
            }}
        """)
        self.status_label.setStyleSheet(f"color: {theme_color('comment')};")
        self.empty_label.setStyleSheet(f"color: {theme_color('muted')}; padding: 40px;")

    def eventFilter(self, watched, event):
        if watched is self.search_input:
            if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.btn_search.setChecked(False)
                return True
        elif (event.type() == QEvent.Type.Resize and watched is self.scroll_area.viewport()
                and self._column_count() != self._columns):
            self._relayout(self.visible_ids())
        return super().eventFilter(watched, event)

    def _toggle_search(self, expanded):
        self.search_input.setVisible(expanded)
        label = "Close search" if expanded else "Search components"
        self.btn_search.setToolTip(label)
        self.btn_search.setAccessibleName(label)
        if expanded:
            self.search_input.setFocus()
        else:
            self.search_input.clear()
            self.btn_search.setFocus()

    def _column_count(self):
        width = self.scroll_area.viewport().width() - 4
        return max(1, min(self._column_limit, (width + GRID_SPACING) // (CARD_MIN_WIDTH + GRID_SPACING)))

    def _toggle_layout(self, single_column):
        self._column_limit = 1 if single_column else COLUMNS
        self._update_layout_icon()
        self._relayout(self.visible_ids())

    def _update_layout_icon(self):
        single_column = self.btn_layout.isChecked()
        icon = "layout_one_column" if single_column else "layout_three_columns"
        label = "Switch to three columns" if single_column else "Switch to one column"
        normal = {(QIcon.Mode.Normal, QIcon.State.Off): "text"}
        self.btn_layout.setIcon(svg_icon(icon, normal, size=18))
        self.btn_layout.setToolTip(label)
        self.btn_layout.setAccessibleName(label)

    def _relayout(self, ordered_ids):
        """Place the given cards row by row; every other card is hidden."""
        for card in self.cards.values():
            self.grid.removeWidget(card)
        self._columns = self._column_count()
        for column in range(COLUMNS):
            self.grid.setColumnStretch(column, 1 if column < self._columns else 0)
        for index, comp_id in enumerate(ordered_ids):
            self.grid.addWidget(self.cards[comp_id], index // self._columns, index % self._columns)
        shown = set(ordered_ids)
        for comp_id, card in self.cards.items():
            card.setVisible(comp_id in shown)
        self._ordered = list(ordered_ids)

    def visible_ids(self) -> List[str]:
        """IDs of the shown cards, in display order (row by row)."""
        return [cid for cid in self._ordered if cid in self.cards]

    # ── Filtering ────────────────────────────────────────────────────────────
    def _matches_audience(self, comp: HubComponent) -> bool:
        """Package-internal and hidden registry entries install through their package.
        A package that adds a panel (such as a sink with its panel) is a plugin to the user."""
        if comp.is_grouped_component or comp.hidden:
            return False
        return comp.provides_panel == (self.audience == "plugins")

    def _select_kind(self, kind_id: str):
        """Select a kind by ID ("all" for every kind). Before the registry loads, the
        request is kept and applied when the kinds are known."""
        self.active_kind = None if kind_id == "all" else kind_id
        for index in range(self.kind_list.count()):
            item = self.kind_list.item(index)
            kinds = item.data(Qt.ItemDataRole.UserRole)
            if (kind_id == "all" and kinds is None) or (kinds and kind_id in kinds):
                self.kind_list.setCurrentItem(item)
                return

    def _selected_kinds(self):
        item = self.kind_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _kind_changed(self):
        kinds = self._selected_kinds()
        self.active_kind = kinds[0] if kinds else None
        self._apply_filters()

    def _rebuild_kind_choices(self):
        """One entry per kind label in the listed components, keeping the selection."""
        groups = {}
        for comp in self.client.components:
            if self._matches_audience(comp):
                groups.setdefault(_kind_info(comp)[0], set()).add(_display_kind(comp))
        choices = [(label, tuple(sorted(kinds))) for label, kinds in sorted(groups.items())]
        if choices == self._kind_choices:
            return
        self._kind_choices = choices
        selected = self.active_kind
        self.kind_list.blockSignals(True)
        self.kind_list.clear()
        self.kind_list.addItem("All kinds")
        for label, kinds in choices:
            item = QListWidgetItem(label, self.kind_list)
            item.setToolTip(label)
            item.setData(Qt.ItemDataRole.UserRole, kinds)
        self.kind_list.setCurrentRow(0)
        if selected:
            self._select_kind(selected)
        kinds = self._selected_kinds()
        self.active_kind = kinds[0] if kinds else None
        self.kind_list.blockSignals(False)
        self.kind_list.setVisible(len(choices) > 1)

    def set_sort(self, mode: str):
        self.sort_mode = mode
        for action in self.sort_actions.actions():
            action.setChecked(action.data() == mode)
        self._apply_filters()

    def _apply_filters(self):
        kinds = self._selected_kinds()
        include_installed = self.audience == "plugins" or self.show_installed.isChecked()
        matched = [c for c in self.client.search(query=self.search_input.text(),
                                                 local_only=self.local_only.isChecked())
                   if self._matches_audience(c) and (kinds is None or _display_kind(c) in kinds)
                   and (include_installed or not c.is_installed)]
        if self.sort_mode == "uninstalled_first":
            matched.sort(key=lambda c: (c.is_installed, c.name.lower()))
        elif self.sort_mode == "installed_first":
            matched.sort(key=lambda c: (not c.is_installed, c.name.lower()))
        elif self.sort_mode == "name_asc":
            matched.sort(key=lambda c: c.name.lower())
        ordered = [c.id for c in matched if c.id in self.cards]
        self._relayout(ordered)

        noun = "plugins" if self.audience == "plugins" else "components"
        total = sum(1 for c in self.client.components if self._matches_audience(c))
        self.empty_label.setText(f"No {noun} match." if total else f"No {noun} are listed yet.")
        self.empty_label.setVisible(not ordered and self._kind_choices is not None)

    # ── Registry and operations ──────────────────────────────────────────────
    def _set_status(self, text: str):
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def _reload_registry(self):
        self._set_status("Loading the registry…")
        self.client.fetch_index_async(force=True)

    def _on_index_loaded(self, components: List[HubComponent]):
        self._populate_cards(components)
        self._set_status(self.client.registry_notice)

    def _on_fetch_failed(self, error: str):
        self._populate_cards(self.client.components)
        self._set_status(f"Registry error: {error}")

    def _populate_cards(self, components: List[HubComponent]):
        wanted = {c.id: c for c in components if self._matches_audience(c)}
        # Keep live cards and their bulk queues while operations finish.
        for comp_id in [cid for cid, card in self.cards.items()
                        if cid not in wanted or card.component.kind != wanted[cid].kind
                        or _display_kind(card.component) != _display_kind(wanted[cid])]:
            card = self.cards.pop(comp_id)
            self.grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        for comp in wanted.values():
            if comp.id in self.cards:
                card = self.cards[comp.id]
                card.component = comp
                if card.has_members:
                    card._sync_members()
                card.update_action_state()
            else:
                card = HubComponentCard(comp, self.client, self.card_container)
                card.hide()  # placed by the next relayout
                self.cards[comp.id] = card
        self._rebuild_kind_choices()
        self._apply_filters()

    def _on_install_progress(self, comp_id: str, percent: int):
        if comp_id in self.cards:
            self.cards[comp_id].set_progress(percent)

    def _on_install_finished(self, comp_id: str, success: bool, message: str):
        self._finish(comp_id, success, message, "Install")

    def _on_uninstall_finished(self, comp_id: str, success: bool, message: str):
        self._finish(comp_id, success, message, "Uninstall")

    def _finish(self, comp_id, success, message, verb):
        self._apply_filters()
        card = self.cards.get(comp_id)
        if card is not None:
            card.progress_bar.hide()
            card.update_action_state()
            if not success:
                card.show_error(message)
        if not success and (card is None or card.isHidden()):
            name = card.component.name if card is not None else comp_id
            self._set_status(f"{verb} of {name} failed: {message}")
        for other in self.cards.values():
            if other is not card:
                other.update_action_state()


class HubDialog(QDialog):
    """The plugin Hub: app plugins from the shared registry, opened from Settings."""

    def __init__(self, client: HubClient, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Theta plugins")
        self.resize(980, 680)
        self.setMinimumSize(560, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.hub_view = HubView(client, audience="plugins", show_close=True, parent=self)
        self.hub_view.close_requested.connect(self.accept)
        layout.addWidget(self.hub_view)
