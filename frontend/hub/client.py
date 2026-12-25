"""Theta Hub client for fetching community registries, searching, and managing installations."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional

from PyQt6.QtCore import QObject, QThread, Qt, pyqtSignal, pyqtSlot

from src.app.components.installer import HubInstaller
from src.app.components.models import AuthorInfo, HubComponent, ReleaseInfo

DEFAULT_REGISTRY_URL = "https://raw.githubusercontent.com/ThetaIDE/ThetaHub/main/dist/index.json"

class HubClient(QObject):
    """Client for browsing, searching, and installing community hub items."""

    indexLoaded = pyqtSignal(list)
    fetchFailed = pyqtSignal(str)
    installProgress = pyqtSignal(str, int)  # (component_id, percentage)
    installFinished = pyqtSignal(str, bool, str)  # (component_id, success, message)
    uninstallFinished = pyqtSignal(str, bool, str)  # (component_id, success, message)
    componentChanged = pyqtSignal(str, str)  # (component_id, action: "install" | "uninstall")
    _cachedIndexLoaded = pyqtSignal(list)
    _indexFetched = pyqtSignal(object, str)
    _operationDone = pyqtSignal(str, str, bool, str, object)
    _installerChanged = pyqtSignal(str, str)

    def __init__(
        self,
        workspace_dir: Path,
        data_dir: Path,
        registry_url: str = DEFAULT_REGISTRY_URL,
        on_change_callback=None,
        settings_manager=None,
    ):
        super().__init__()
        # Called with a component ID before its files change; a returned message refuses the change.
        self.before_change: Callable[[str], Optional[str]] | None = None
        self._operation_lock = threading.RLock()
        self._worker_state = threading.local()
        self._busy = set()
        self._fetching = False
        self._refresh_pending = False
        self._index_loaded = False
        self.registry_notice = ""  # set when the last fetch fell back to the cached registry
        self._cachedIndexLoaded.connect(self._publish_index, Qt.ConnectionType.QueuedConnection)
        self._indexFetched.connect(self._accept_index, Qt.ConnectionType.QueuedConnection)
        self._operationDone.connect(self._finish_operation, Qt.ConnectionType.QueuedConnection)
        self._installerChanged.connect(self._handle_installer_change, Qt.ConnectionType.QueuedConnection)
        self.workspace_dir = Path(workspace_dir)
        self.data_dir = Path(data_dir)
        self.registry_url = registry_url
        self.settings_manager = settings_manager

        self.installer = HubInstaller(
            workspace_dir=self.workspace_dir,
            data_dir=self.data_dir,
            on_change_callback=self._record_installer_change,
            settings_manager=self.settings_manager,
            lookup_component_fn=self.get_component,
        )
        self.cache_dir = self.installer.paths.state("cache", "hub")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = self.cache_dir / "index.json"
        self.meta_file = self.cache_dir / "meta.json"
        self.installer.protect_installed_components()
        if on_change_callback:
            self.componentChanged.connect(on_change_callback)

        from src.app.services.local_components import LocalComponents
        self.local_components = LocalComponents(self.installer.paths)
        for component_id, record in list(self.local_components.state()["records"].items()):
            if record["source"] != "local":
                self.local_components.discard_hub_snapshot(component_id)
        self.components: List[HubComponent] = self.local_components.entries()
        self.refresh_installed_status()

    @property
    def index_loaded(self) -> bool:
        """Whether a registry listing (cached or fetched) has been published."""
        return self._index_loaded

    @property
    def fetching(self) -> bool:
        return self._fetching

    def package_for_plugin(self, plugin_id: str) -> Optional[HubComponent]:
        """The listed package that adds the app plugin ``plugin_id``."""
        for comp in self.components:
            if (comp.kind == "plugin" and comp.id == plugin_id) or any(
                    isinstance(cap, dict) and cap.get("kind") == "plugin" and cap.get("id") == plugin_id
                    for cap in comp.capabilities):
                return comp
        return None

    def _record_installer_change(self, component_id, action):
        events = getattr(self._worker_state, "events", None)
        if events is not None:
            events.append((component_id, action))
        elif QThread.currentThread() == self.thread():
            self._handle_installer_change(component_id, action)
        else:
            self._safe_emit(self._installerChanged, component_id, action)

    @staticmethod
    def _safe_emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # The owning window/client was destroyed while work finished.

    @pyqtSlot(str, str)
    def _handle_installer_change(self, component_id: str, action: str):
        try:
            self.refresh_local_components()
        except Exception as exc:
            self.fetchFailed.emit(str(exc))
            return
        self.componentChanged.emit(component_id, action)
        self.indexLoaded.emit(self.components)

    @pyqtSlot(object, str)
    def _accept_index(self, components, error):
        self._fetching = False
        if error:
            self.fetchFailed.emit(error)
        else:
            self._publish_index(components)
        if self._refresh_pending:
            self._refresh_pending = False
            self.fetch_index_async(force=True)

    @pyqtSlot(list)
    def _publish_index(self, components):
        try:
            self._replace_index(components)
        except Exception as exc:
            self.fetchFailed.emit(str(exc))
        else:
            self.indexLoaded.emit(self.components)

    def _replace_index(self, components):
        self.components = components
        self.refresh_local_components()
        self._index_loaded = True

    @pyqtSlot(str, str, bool, str, object)
    def _finish_operation(self, component_id, action, success, message, events):
        self._busy.discard(component_id)
        try:
            self.refresh_local_components()
        except Exception as exc:
            success, message = False, f"Could not refresh installed status: {exc}"
        for changed_id, changed_action in dict.fromkeys(events):
            self.componentChanged.emit(changed_id, changed_action)
        # Rebuild only once, after the complete dependency transaction finishes.
        self.indexLoaded.emit(self.components)
        signal = self.installFinished if action == "install" else self.uninstallFinished
        signal.emit(component_id, success, message)

    def refresh_installed_status(self) -> None:
        """Update each loaded component with its local installation state."""
        from src.app.core.provider_discovery import provider_discovery_snapshot
        with provider_discovery_snapshot():  # one manifest scan for the whole list
            for comp in self.components:
                is_installed, ver = self.installer.check_installed(comp)
                comp.is_installed = is_installed
                comp.installed_version = ver

    def refresh_local_components(self):
        """Merge private and retained records without replacing remote listings."""
        records = self.local_components.state()["records"]
        by_id = {comp.id: comp for comp in self.components
                 if comp.extra.get("local_source") != "local" or comp.id in records}
        for local in self.local_components.entries():
            if local.id not in by_id:
                by_id[local.id] = local
            elif local.extra.get("local_source") == "local":
                current = by_id[local.id]
                current.extra.update(local.extra)
                current.name, current.version, current.target_path = local.name, local.version, local.target_path
        for component in by_id.values():
            if component.extra.get("local_source") != "local":
                component.extra.pop("retained_source", None)
        self.components = list(by_id.values())
        self.refresh_installed_status()

    def fetch_index_sync(self, force: bool = False, *, _publish=True) -> List[HubComponent]:
        """Fetch the registry, revalidating the cached copy by ETag unless forced.

        When the registry cannot be reached the cached copy is used, and
        ``registry_notice`` says so. A forced refresh never discards the cache first.
        """
        headers = {"User-Agent": "ThetaIDE-HubClient/1.0"}
        if force:
            headers["Cache-Control"] = "no-cache"
        elif self.meta_file.exists() and self.cache_file.exists():
            try:
                etag = json.loads(self.meta_file.read_text(encoding="utf-8")).get("etag")
            except (OSError, ValueError):
                etag = None
            if etag:
                headers["If-None-Match"] = etag

        data, error = None, ""
        try:
            if self.registry_url.startswith("file://"):
                raw_body = Path(self.registry_url[7:]).read_text(encoding="utf-8")
                data = json.loads(raw_body)
                self.cache_file.write_text(raw_body, encoding="utf-8")
            else:
                request = urllib.request.Request(self.registry_url, headers=headers)
                with urllib.request.urlopen(request, timeout=8) as response:
                    raw_body = response.read().decode("utf-8")
                    data = json.loads(raw_body)
                    self.cache_file.write_text(raw_body, encoding="utf-8")
                    new_etag = response.headers.get("ETag")
                    if new_etag:
                        self.meta_file.write_text(json.dumps({"etag": new_etag}, indent=2) + "\n", encoding="utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code != 304:  # 304: the cached copy is current
                error = f"HTTP {exc.code}"
        except Exception as exc:
            error = str(getattr(exc, "reason", None) or exc)

        if data is None and self.cache_file.exists():
            try:
                data = json.loads(self.cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
        if error:
            self.registry_notice = (f"Offline ({error}): showing the cached registry" if data is not None
                                    else f"Could not load the registry ({error})")
        else:
            self.registry_notice = ""
        if data is None:
            data = {"components": []}

        components = self._parse_index(data)
        if _publish:
            self._replace_index(components)
            return self.components
        return components

    @staticmethod
    def _parse_index(data):
        raw_list = data if isinstance(data, list) else data.get("components", [])
        return [HubComponent.from_dict(item) for item in raw_list]

    def fetch_index_async(self, force: bool = False) -> None:
        """Show an available cached index on first open while revalidating it in the background."""
        if self._fetching:
            self._refresh_pending |= force
            return
        self._fetching = True
        show_cache = not force and not self._index_loaded

        def worker():
            if show_cache:
                try:
                    cached = self._parse_index(json.loads(self.cache_file.read_text(encoding="utf-8")))
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    pass  # A missing or invalid cache must not prevent the remote fetch.
                else:
                    self._safe_emit(self._cachedIndexLoaded, cached)
            try:
                comps = self.fetch_index_sync(force=force, _publish=False)
                self._safe_emit(self._indexFetched, comps, "")
            except Exception as exc:
                self._safe_emit(self._indexFetched, None, str(exc))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def get_component(self, component_id: str) -> Optional[HubComponent]:
        """Find a component by exact ID, then by an ID its package provides or aliases.

        Matching ignores case and treats ``-`` and ``_`` alike. There is no prefix
        matching: an unknown ID is missing, never a similarly named package.
        """
        def norm(value):
            return value.lower().replace("-", "_")
        wanted = norm(component_id)
        for comp in self.components:
            if norm(comp.id) == wanted:
                return comp
        for comp in self.components:
            if any(norm(name) == wanted for name in (*comp.provides, *comp.aliases)):
                return comp
        return None

    def search(
        self,
        query: str = "",
        kind: Optional[str] = None,
        tag: Optional[str] = None,
        include_internal: bool = False,
        local_only: bool = False,
    ) -> List[HubComponent]:
        """Filter components by search query, component kind, or tag."""
        q = query.strip().lower()
        results = []

        for comp in self.components:
            if local_only and comp.extra.get("local_source") != "local":
                continue
            # Skip hidden and package-internal subcomponents from browser search.
            if not include_internal and (comp.is_grouped_component or comp.hidden):
                continue

            if kind and kind.lower() != "all" and comp.kind.lower() != kind.lower():
                continue

            # Tag filter
            if tag and tag.lower() not in [t.lower() for t in comp.tags]:
                continue

            # Query filter (matches name, description, tags, author, or id)
            if q:
                match_id = q in comp.id.lower()
                match_name = q in comp.name.lower()
                match_desc = q in comp.description.lower()
                match_author = q in comp.author.name.lower()
                match_tags = any(q in t.lower() for t in comp.tags)
                if not (match_id or match_name or match_desc or match_author or match_tags):
                    continue

            results.append(comp)

        return results

    def install_async(self, component: HubComponent, version: Optional[str] = None) -> None:
        self._start_operation(component, "install", version)

    def uninstall_async(self, component: HubComponent) -> None:
        self._start_operation(component, "uninstall")

    def _start_operation(self, component, action, version=None):
        if component.id in self._busy:
            return
        self._busy.add(component.id)
        if self.before_change is not None and (refusal := self.before_change(component.id)):
            self._safe_emit(self._operationDone, component.id, action, False, refusal, [])
            return

        def progress_cb(downloaded, total):
            if total > 0:
                self._safe_emit(self.installProgress, component.id, min(95, int(downloaded / total * 95)))

        def worker():
            success, message = False, ""
            events = []
            with self._operation_lock:
                self._worker_state.events = events
                try:
                    if action == "install":
                        record = self.local_components.state()["records"].get(component.id)
                        if record and record['source'] == 'local' and not component.is_installed:
                            result = self.local_components.install(component, self.installer)
                        else:
                            result = self.installer.install(component=component, version=version, progress_callback=progress_cb)
                            if result is not False:
                                self.local_components.discard_hub_snapshot(component.id)
                    else:
                        result = self.installer.uninstall(component)
                    if result is False:
                        raise RuntimeError(f"The installer could not {action} this component.")
                    success = True
                    message = "Installation complete." if action == "install" else "Uninstalled."
                except Exception as exc:
                    message = str(exc)
                finally:
                    del self._worker_state.events
            self._safe_emit(self._operationDone, component.id, action, success, message, events)

        threading.Thread(target=worker, daemon=True).start()
