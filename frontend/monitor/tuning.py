"""Lifecycle for the host-rendered, capability-driven tuning monitor slot."""
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import yaml

from src.app.core.contributions import ContributionRegistry, ContributionScope
from src.app.core.provider_catalog import get_catalog
from src.app.core.provider_discovery import provider_discovery_snapshot


@lru_cache(maxsize=16)
def _saved_config(path, stamp):
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def monitoring_config(run, lives, folder=None):
    """Use the monitored launch's configuration, never the open editor's recipe."""
    remote = (run.get('remote') or {}).get('config')
    if hasattr(remote, 'get') and remote:
        return remote
    for live in lives.values():
        config = getattr(live, 'config', None)
        if hasattr(config, 'get') and 'tuning' in config:
            return config
    config = run.get('config') or {}
    if hasattr(config, 'get') and 'tuning' in config:
        return config
    if folder is not None:
        path = Path(folder) / "config.yaml"
        try:
            info = path.stat()
        except OSError:
            pass
        else:
            saved = _saved_config(path, (info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size))
            if saved is not None:
                return saved
    return config if hasattr(config, 'get') else {}


class TuningMonitorSlot:
    def __init__(self, panel):
        self.panel = panel
        self.scope = ContributionScope(self._mount)
        self.mounted = set()
        self.workspace = None
        self._discovery = None

    def _mount(self, contribution):
        panel = self.panel
        if contribution.entry_point:
            raise ValueError('monitor.tuning is a host-rendered slot; omit its entry_point')
        if panel.sweep_view is None:
            from .sweep_view import SweepView
            view = SweepView()
            view.trial_selected.connect(panel._open_sweep_trial)
            panel.sweep_view = view
            panel._views['Sweep'] = view
            blocked = panel.views.blockSignals(True)
            try:
                panel.views.addWidget(view)
            finally:
                panel.views.blockSignals(blocked)
        self.mounted.add(contribution.key)

        def cleanup():
            self.mounted.discard(contribution.key)
            for button in (panel.method_button, panel.trial_button):
                button.menu().close()
                button.menu().clear()
                button.menu()._monitor_entries = None
            panel.trial_button.hide()
            if self.mounted:
                return
            view = panel.sweep_view
            if view is None:
                return
            panel.sweep_view = None
            panel._views.pop('Sweep', None)
            panel._focused_sweep = None
            blocked = panel.views.blockSignals(True)
            try:
                if panel.views.currentWidget() is view:
                    panel.views.setCurrentWidget(panel.charts_view)
                    for button in panel.view_buttons.values():
                        button.setChecked(False)
                panel.views.removeWidget(view)
            finally:
                panel.views.blockSignals(blocked)
            view.trial_selected.disconnect(panel._open_sweep_trial)
            view.set_studies([])
            view.set_lives({})
            view.close()
            view.setParent(None)
            view.deleteLater()
        return cleanup

    def reconcile(self, paths, config, studies):
        """Return supported studies and reasons for unavailable saved providers."""
        identity = (paths.root, paths.application, paths.data_dir)
        if self.workspace != identity:
            self.close()
            self.workspace = identity
        tuning = config.get('tuning') or {}
        selected = tuning.get('component') if hasattr(tuning, 'get') else None
        components = {study.get('component') or selected for _, study in studies}
        unidentified = None in components
        if selected:
            components.add(selected)
        components.discard(None)
        revision = getattr(self.panel.host, "_config_fingerprint", None)
        key = revision, selected, frozenset(components), unidentified, config
        if revision is not None and self._discovery is not None and self._discovery[0] == key:
            _, supported, reason = self._discovery
            return [(method, study) for method, study in studies
                    if (study.get('component') or selected) in supported], reason
        desired = []
        supported = set()
        reasons = []
        if unidentified:
            reasons.append('Saved tuning results do not identify their provider; restore tuning.component in the recipe')
        if components:
            with provider_discovery_snapshot():
                desired, supported, unavailable = self._resolve(paths, config, components)
                reasons.extend(unavailable)
        self.scope.reconcile(desired)
        reason = '; '.join(reasons)
        if revision is not None:
            self._discovery = deepcopy(key), supported, reason
        return [(method, study) for method, study in studies
                if (study.get('component') or selected) in supported], reason

    def _resolve(self, paths, config, components):
        desired, supported, reasons = [], set(), []
        registry = ContributionRegistry(paths)
        catalog = get_catalog(paths)
        contributions = registry.contributions('monitor.tuning', config=config)
        for name in sorted(components):
            owner = catalog.resolve('tuner', name)
            matches = [item for item in contributions if item.capability.kind == 'tuner'
                       and item.status.state == 'ready'
                       and owner == (item.package, item.capability)]
            if matches:
                desired.extend(item for item in matches if item.key not in {d.key for d in desired})
                supported.add(name)
            else:
                status = registry.status('tuner', name, config=config)
                reasons.append(status.reason or f'Tuner {name!r} does not contribute a tuning monitor')
        return desired, supported, reasons

    def close(self):
        self._discovery = None
        self.scope.close()
