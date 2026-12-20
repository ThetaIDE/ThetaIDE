"""In-IDE wizard dialog for scaffolding new component plugins."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.app.services.plugin_scaffolder import PACKAGE_KINDS, PluginScaffolder, ScaffoldOptions, ScaffoldResult
from src.app.workspace import workspace_layout
from .theme import theme_color
from .widgets import label


class ScaffoldPluginDialog(QDialog):
    """Wizard dialog for generating a new component plugin scaffold."""

    def __init__(self, workspace_root: Path, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.workspace_root = Path(workspace_root)
        self.scaffolder = PluginScaffolder(workspace_root=self.workspace_root)
        self.scaffold_result: Optional[ScaffoldResult] = None
        self.paradigm_boxes: dict[str, QCheckBox] = {}

        self.setWindowTitle("Scaffold New Component Plugin")
        self.setMinimumWidth(500)
        self.setModal(True)
        self._init_ui()

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        # Header
        header = QVBoxLayout()
        header.setSpacing(4)
        title = QLabel("Scaffold New Component Plugin")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        header.addWidget(title)

        sub = QLabel("Generate boilerplate code, runtime protocols, default configs, and manifests.")
        sub.setStyleSheet(f"color: {theme_color('muted')}; font-size: 12px;")
        header.addWidget(sub)
        root.addLayout(header)

        # Configuration Card
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setSpacing(10)

        # Kind Selector
        layout.addWidget(label("COMPONENT ARCHETYPE", "eyebrow"))
        self.combo_kind = QComboBox()
        self.combo_kind.addItem(f"Execution Site ({workspace_layout('site')}/)", "site")
        self.combo_kind.addItem(f"Model Architecture ({workspace_layout('model')}/)", "model")
        self.combo_kind.addItem(f"RL Algorithm / Agent ({workspace_layout('algorithm')}/)", "algorithm")
        self.combo_kind.addItem(f"Environment & Grounding ({workspace_layout('env')}/)", "env")
        self.combo_kind.addItem(f"DataModule & Sampler ({workspace_layout('datamodule')}/)", "datamodule")
        self.combo_kind.addItem(f"Evaluator & Verification Hook ({workspace_layout('evaluator')}/)", "evaluator")
        self.combo_kind.addItem(f"Experiment Monitor ({workspace_layout('monitor')}/)", "monitor")
        self.combo_kind.addItem("Plotter & Visualization (plot/)", "plotter")
        self.combo_kind.addItem(f"Telemetry Sink ({workspace_layout('package')}/)", "telemetry_sink")
        self.combo_kind.addItem(f"Desktop Panel ({workspace_layout('package')}/)", "plugin")
        self.combo_kind.currentIndexChanged.connect(self._on_kind_changed)
        layout.addWidget(self.combo_kind)

        # Name Input
        layout.addWidget(label("COMPONENT IDENTIFIER", "eyebrow"))
        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("e.g. mamba_policy, soft_actor_critic, drone_sim")
        self.edit_name.textChanged.connect(self._update_preview)
        layout.addWidget(self.edit_name)

        # Paradigms Checkboxes (sinks and panels serve every paradigm)
        self.paradigm_label = label("COMPATIBLE PARADIGMS", "eyebrow")
        layout.addWidget(self.paradigm_label)
        paradigm_row = QHBoxLayout()
        paradigm_row.setSpacing(16)
        for p_id, p_label in [
            ("online_rl", "Online RL"),
            ("offline_rl", "Offline RL"),
            ("supervised", "Supervised"),
        ]:
            cb = QCheckBox(p_label)
            self.paradigm_boxes[p_id] = cb
            paradigm_row.addWidget(cb)
        paradigm_row.addStretch()
        layout.addLayout(paradigm_row)

        # Author and Version
        meta_row = QHBoxLayout()
        meta_row.setSpacing(10)

        ver_col = QVBoxLayout()
        ver_col.setSpacing(4)
        ver_col.addWidget(label("VERSION", "eyebrow"))
        self.edit_version = QLineEdit("0.1.0")
        ver_col.addWidget(self.edit_version)
        meta_row.addLayout(ver_col)

        author_col = QVBoxLayout()
        author_col.setSpacing(4)
        author_col.addWidget(label("AUTHOR", "eyebrow"))
        self.edit_author = QLineEdit()
        self.edit_author.setPlaceholderText("Optional")
        author_col.addWidget(self.edit_author)
        meta_row.addLayout(author_col)
        layout.addLayout(meta_row)

        root.addWidget(card)

        # Preview Card
        self.preview_card = QFrame()
        self.preview_card.setObjectName("card")
        prev_layout = QVBoxLayout(self.preview_card)
        prev_layout.setSpacing(6)
        prev_layout.addWidget(label("GENERATED FILES PREVIEW", "eyebrow"))

        self.lbl_preview = QLabel()
        self.lbl_preview.setStyleSheet(f"font-family: monospace; font-size: 11px; color: {theme_color('muted')};")
        self.lbl_preview.setWordWrap(True)
        prev_layout.addWidget(self.lbl_preview)
        root.addWidget(self.preview_card)

        # Action Buttons
        button_row = QHBoxLayout()
        button_row.setSpacing(10)
        button_row.addStretch()

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        button_row.addWidget(self.btn_cancel)

        self.btn_scaffold = QPushButton("Scaffold Component")
        self.btn_scaffold.setDefault(True)
        self.btn_scaffold.setStyleSheet(
            f"background-color: {theme_color('accent')}; color: #ffffff; font-weight: 700; padding: 6px 16px;"
        )
        self.btn_scaffold.clicked.connect(self._on_scaffold_clicked)
        button_row.addWidget(self.btn_scaffold)

        root.addLayout(button_row)
        self._set_default_paradigms("model")
        self._update_preview()

    def _set_default_paradigms(self, kind: str):
        defaults = {
            "model": ["online_rl", "offline_rl", "supervised"],
            "agent": ["online_rl"],
            "env": ["online_rl"],
            "datamodule": ["offline_rl", "supervised"],
            "evaluator": ["online_rl", "offline_rl", "supervised"],
            "plotter": ["online_rl", "offline_rl", "supervised"],
        }.get(kind, ["online_rl"])

        for p_id, cb in self.paradigm_boxes.items():
            cb.setChecked(p_id in defaults)

    def _on_kind_changed(self):
        kind = self.combo_kind.currentData()
        self._set_default_paradigms(kind)
        packaged = kind in PACKAGE_KINDS
        self.paradigm_label.setVisible(not packaged)
        for box in self.paradigm_boxes.values():
            box.setVisible(not packaged)
        self._update_preview()

    def _update_preview(self):
        name = self.edit_name.text().strip().lower().replace(" ", "_") or "<name>"
        kind = self.combo_kind.currentData()

        if kind == "model":
            lines = [
                f"• {workspace_layout('model', f'{name}/{name}_model.py')}",
                f"• {workspace_layout('model', f'{name}/__init__.py')}",
                f"• {workspace_layout('model', f'{name}/.theta_component.json')}",
                f"• {workspace_layout('model', f'{name}/pyproject.toml')}",
                f"• {workspace_layout('config', f'model/{name}.yaml')}",
            ]
        elif kind in ("agent", "algorithm"):
            lines = [
                f"• {workspace_layout('algorithm', f'{name}/{name}_agent.py')}",
                f"• {workspace_layout('algorithm', f'{name}/__init__.py')}",
                f"• {workspace_layout('algorithm', f'{name}/.theta_component.json')}",
                f"• {workspace_layout('algorithm', f'{name}/pyproject.toml')}",
                f"• {workspace_layout('config', f'agent/{name}.yaml')}",
            ]
        elif kind == "env":
            lines = [
                f"• {workspace_layout('env', f'{name}/env.py')}",
                f"• {workspace_layout('env', f'{name}/__init__.py')}",
                f"• {workspace_layout('env', f'{name}/.theta_component.json')}",
                f"• {workspace_layout('config', f'env/{name}.yaml')}",
                f"• {workspace_layout('rules', f'{name}/default.rules')}",
            ]
        elif kind == "datamodule":
            lines = [
                f"• {workspace_layout('datamodule', f'{name}/{name}_data_module.py')}",
                f"• {workspace_layout('datamodule', f'{name}/__init__.py')}",
                f"• {workspace_layout('datamodule', f'{name}/.theta_component.json')}",
            ]
        elif kind == "evaluator":
            lines = [
                f"• {workspace_layout('evaluator', f'{name}/{name}_evaluator.py')}",
                f"• {workspace_layout('evaluator', f'{name}/__init__.py')}",
                f"• {workspace_layout('evaluator', f'{name}/.theta_component.json')}",
            ]
        elif kind == "monitor":
            lines = [f"• {workspace_layout('monitor', f'{name}/monitor.py')}", f"• {workspace_layout('monitor', f'{name}/catalog.py')}",
                     f"• {workspace_layout('monitor', f'{name}/.theta_component.json')}", f"• {workspace_layout('config', f'monitor/{name}.yaml')}"]
        elif kind in PACKAGE_KINDS:
            source = "sink.py" if kind == "telemetry_sink" else "panel.py"
            extra = [] if kind == "telemetry_sink" else [f"• {workspace_layout('package', f'{name}/plugin.json')}"]
            lines = [
                f"• {workspace_layout('package', f'{name}/{source}')}",
                f"• {workspace_layout('package', f'{name}/__init__.py')}",
                f"• {workspace_layout('package', f'{name}/.theta_component.json')}",
                *extra,
                "To author it in a repository of its own, run `theta component new` with --path there "
                "and `theta component link` that folder.",
            ]
        elif kind in ("plotter", "plot"):
            lines = [
                f"• {workspace_layout('plotter', f'{name}/{name}_plotter.py')}",
                f"• {workspace_layout('plotter', f'{name}/__init__.py')}",
                f"• {workspace_layout('plotter', f'{name}/.theta_component.json')}",
                f"• {workspace_layout('config', f'plot/{name}.yaml')}",
            ]
        else:
            lines = []

        self.lbl_preview.setText("\n".join(lines))

    def _on_scaffold_clicked(self):
        name = self.edit_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Invalid Name", "Please enter a valid component name.")
            return

        selected_paradigms = [p for p, cb in self.paradigm_boxes.items() if cb.isChecked()]
        if self.combo_kind.currentData() in PACKAGE_KINDS:
            selected_paradigms = []
        elif not selected_paradigms:
            QMessageBox.warning(self, "Invalid Selection", "Please select at least one compatible learning paradigm.")
            return

        opts = ScaffoldOptions(
            name=name,
            kind=self.combo_kind.currentData(),
            author=self.edit_author.text().strip(),
            version=self.edit_version.text().strip() or "0.1.0",
            paradigms=selected_paradigms,
        )

        res = self.scaffolder.scaffold(opts)
        self.scaffold_result = res

        if res.success:
            from .config_panel.catalogs import invalidate_config_tree
            invalidate_config_tree()
            self.accept()
        else:
            QMessageBox.warning(self, "Scaffolding Failed", res.error or "Unknown scaffolding error.")
