"""Plugin discovery, lifecycle management, and persistence for ThetaIDE."""
from __future__ import annotations
import json
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional
from PyQt6.QtCore import QObject, pyqtSignal

from .base import Plugin, PluginManifest
from .context import PluginContext
from src.app.components.dependencies import check_missing_dependencies, load_requirements_from_file

if TYPE_CHECKING:
    from ..app import Window
    from ..settings import SettingsManager


class _Unmet(ValueError):
    """A plugin's declared requirements are not met; none of its code ran."""


class UnreadablePlugin(NamedTuple):
    """A plugin package that is here but cannot be used."""
    root: Optional[Path]  # None when its package is readable and only this plugin is not
    reason: str


class PluginManager(QObject):
    """Manages discovery, activation, deactivation, and settings for plugins."""

    pluginStateChanged = pyqtSignal(str, bool)  # (plugin_id, enabled)

    def __init__(self, window: Window, plugin_dirs: Optional[List[Path]] = None, *,
                 settings_manager: "SettingsManager", paths=None):
        super().__init__()
        self.window = window
        from src.app.workspace import WorkspacePaths
        self.paths = paths or WorkspacePaths.for_process()
        self.plugin_dirs = plugin_dirs or list(self.paths.app_roots)
        self._provider_packages = {}
        self._leases = {}
        self._leased_packages: Dict[str, tuple] = {}
        self._paused: Dict[str, List[str]] = {}  # package id -> plugins stopped while it changes
        self._settings = settings_manager

        self.manifests: Dict[str, PluginManifest] = {}
        self.instances: Dict[str, Plugin] = {}
        self.contexts: Dict[str, PluginContext] = {}
        self.enabled_states: Dict[str, bool] = {}
        self.errors: Dict[str, str] = {}  # why a plugin last failed to start or stop
        self.unreadable: Dict[str, UnreadablePlugin] = {}
        self._states_loaded: bool = False

    # ── Discovery ────────────────────────────────────────────────────────────

    def discover(self) -> None:
        """Scan configured plugin directories for plugin.json manifests.

        Installed plugins are defined by their filesystem presence. One that is there but cannot be
        read goes in ``unreadable``. Saved on/off choices outlive a plugin that is missing or
        unreadable now, or that only another workspace has; uninstalling it drops them.
        """
        if not self._states_loaded:
            self._load_states()
            self._states_loaded = True

        self.manifests.clear()
        from src.app.core.provider_catalog import get_catalog
        catalog = get_catalog(self.paths, app_roots=self.plugin_dirs)
        self._provider_packages.clear()
        unreadable: Dict[str, UnreadablePlugin] = {}
        for package in catalog.packages:
            for cap in package.capabilities:
                if cap.kind != "plugin":
                    continue
                try:
                    catalog.resolve("plugin", cap.id)
                    data = cap.metadata
                    pid = cap.id
                    commands = data.get("commands", [])
                    if not isinstance(commands, list) or any(
                        not isinstance(command, str) or not command.strip() for command in commands
                    ) or len(set(commands)) != len(commands):
                        raise ValueError("commands must be a list of unique command IDs")
                    self.manifests[pid] = PluginManifest(
                        id=pid, name=data.get("name", pid), version=package.version,
                        description=data.get("description", ""), author=data.get("author", "ThetaIDE Team"),
                        default_enabled=data.get("default_enabled", False), icon=data.get("icon"),
                        entry_point=data.get("entry_point", "Plugin"), plugin_dir=package.root,
                        is_core=package.origin == "bundled", commands=tuple(commands),
                        extra={**data, "package_id":package.id, "origin": package.origin, "writable": package.writable})
                    self._provider_packages[pid] = (package, cap)
                except Exception as exc:
                    unreadable[cap.id] = UnreadablePlugin(None, str(exc))
        for root, reason in catalog.unreadable.items():
            if pid := self._unreadable_id(root):
                unreadable[pid] = UnreadablePlugin(root, reason)
        for pid, problem in unreadable.items():
            if self.unreadable.get(pid) != problem:
                self.window.log(f"Cannot discover app plugin {pid}: {problem.reason}")
        self.unreadable = unreadable

        # Plugins discovered for the first time default to their manifest setting
        for pid, manifest in self.manifests.items():
            if pid not in self.enabled_states:
                self.enabled_states[pid] = bool(manifest.default_enabled)

    def _unreadable_id(self, root: Path) -> Optional[str]:
        """The ID to list an unreadable package under, or None when nothing says it holds a plugin."""
        try:
            package_id = json.loads((root / ".theta_component.json").read_text())["id"]
        except (OSError, ValueError, TypeError, KeyError):
            package_id = root.name
        in_app_root = any(root.parent == path.resolve() for path in self.plugin_dirs)
        return package_id if in_app_root or (root / "plugin.json").is_file() else None

    # ── State persistence ────────────────────────────────────────────────────

    def _load_states(self) -> None:
        """Load enabled plugin state from settings.toml."""
        self.enabled_states = {pid: True for pid in self._settings.plugins_enabled}
        for pid in self._settings.get("plugins", "disabled", default=[]):
            self.enabled_states[pid] = False

    def save_states(self) -> None:
        """Persist enabled plugin state to settings.toml."""
        enabled_list = sorted(pid for pid, on in self.enabled_states.items() if on)
        disabled_list = sorted(pid for pid, on in self.enabled_states.items() if not on)
        try:
            self._settings.set_many({("plugins", "enabled"): enabled_list,
                                     ("plugins", "disabled"): disabled_list})
        except Exception as exc:
            self.window.log(f"Failed to save plugin states to settings.toml: {exc}")

    # ── Install / Uninstall ──────────────────────────────────────────────────

    def _packages_plugins(self, package_id: str) -> List[str]:
        return [pid for pid, (package, _) in self._provider_packages.items() if package.id == package_id]

    def is_linked(self, plugin_id: str) -> bool:
        """Whether the plugin is read live from a folder outside the workspace (``theta component link``)."""
        root = self._provider_packages[plugin_id][0].root
        return root in {path.resolve() for path in self.paths.linked_packages}

    def can_uninstall(self, plugin_id: str) -> bool:
        """Whether Theta put the plugin here: installed or linked, not bundled or written in the workspace."""
        if plugin_id in self.unreadable:
            root = self.unreadable[plugin_id].root
            return root is not None and any(root.parent == path.resolve() for path in self.paths.managed_roots)
        return self._provider_packages[plugin_id][0].managed or self.is_linked(plugin_id)

    def uninstall_plugin(self, plugin_id: str) -> bool:
        """Remove a plugin's package, or only the link to a linked one, whose folder is left as it is.

        Returns False when a plugin keeps running for its unsaved work. When the package cannot be removed
        this raises, and what was running runs again.
        """
        if not self.can_uninstall(plugin_id):
            raise ValueError("Theta did not install this plugin, so it cannot uninstall it.")
        from src.app.components.installer import HubInstaller
        installer = HubInstaller(self.paths.root, self.paths.data_dir)
        if plugin_id in self.unreadable:
            installer.uninstall_by_metadata(installer.installed_record(self.unreadable.pop(plugin_id).root))
            self.forget(plugin_id)
            return True

        package = self._provider_packages[plugin_id][0]
        if not self.pause_package(package.id):
            return False
        try:
            if self.is_linked(plugin_id):
                from src.app.components.development import ComponentDevelopment
                ComponentDevelopment(self.paths).unlink(package.root)
            else:
                installer.uninstall_by_metadata({**package.manifest, "target_dir": str(package.root)})
        except Exception:
            self.resume_package(package.id)
            raise
        self._paused.pop(package.id, None)
        self.forget(*self._packages_plugins(package.id))
        return True

    def forget(self, *plugin_ids: str) -> None:
        """Drop uninstalled plugins and what was saved about them."""
        for pid in plugin_ids:
            self.manifests.pop(pid, None)
            self.enabled_states.pop(pid, None)
            self.errors.pop(pid, None)
            self._release_default_editor(pid)
        self.save_states()

    def pause_package(self, package_id: str) -> bool:
        """Stop the plugins that run code from a package, so its files can change. They stay switched on.

        Returns False, with every plugin still running, when one of them has unsaved work.
        """
        users = [pid for pid in self.instances if package_id in self._leased_packages.get(pid, ())]
        if not all(self.instances[pid].can_deactivate() for pid in users):
            return False
        if users:
            self._paused.setdefault(package_id, []).extend(users)
        for pid in users:
            self._stop(pid)
        return True

    def resume_package(self, package_id: str) -> List[str]:
        """Start what ``pause_package`` stopped, except plugins since removed or switched off, or still
        paused for another package. Returns the plugins it was asked about."""
        paused = self._paused.pop(package_id, [])
        for pid in paused:
            if pid in self.manifests and self.is_plugin_enabled(pid) and not self.is_paused(pid):
                self.enable_plugin(pid)
        return paused

    @property
    def paused(self) -> bool:
        return bool(self._paused)

    def is_paused(self, plugin_id: str) -> bool:
        return any(plugin_id in paused for paused in self._paused.values())

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def initialize_plugins(self) -> None:
        """Activate plugins that are currently enabled in the saved state."""
        for pid in list(self.manifests):
            if self.is_plugin_enabled(pid):
                self.enable_plugin(pid)

    def is_plugin_enabled(self, plugin_id: str) -> bool:
        """Check if a plugin is currently enabled."""
        return self.enabled_states.get(plugin_id, False)

    def is_plugin_active(self, plugin_id: str) -> bool:
        """Check if a plugin successfully activated and contributed its runtime features."""
        return plugin_id in self.instances

    def command_owner(self, command_id: str) -> str | None:
        """Find who declares a command without activating any plugins."""
        owners = sorted(manifest.id for manifest in self.manifests.values() if command_id in manifest.commands)
        if len(owners) > 1:
            raise ValueError(f"Multiple plugins declare {command_id!r}: {', '.join(owners)}")
        return owners[0] if owners else None

    @staticmethod
    def _check_requirements(manifest: PluginManifest) -> None:
        """Verify the declared SDK range and Python packages before importing any plugin code."""
        from src.app.api import sdk_requirement_error
        if sdk_error := sdk_requirement_error(manifest.extra.get("sdk")):
            raise _Unmet(f"it {sdk_error}.")
        declared_deps = list(manifest.extra.get("dependencies", {}).get("pip", []))
        if manifest.plugin_dir and (req_file := manifest.plugin_dir / "requirements.txt").exists():
            declared_deps.extend(load_requirements_from_file(req_file))
        if missing := check_missing_dependencies(declared_deps):
            raise _Unmet(f"Missing Python dependencies: {', '.join(missing)}. "
                         "Please install them via pip or the Theta Hub.")

    def _hold_packages(self, plugin_id: str, packages, purpose: str) -> None:
        """Keep the packages a plugin runs from being replaced, instead of any earlier hold of its own."""
        from src.app.components.transactions import provider_lease
        lease = provider_lease(self.paths, packages, purpose=purpose)
        lease.__enter__()
        self._release_packages(plugin_id)
        self._leases[plugin_id], self._leased_packages[plugin_id] = lease, tuple(packages)

    def _release_packages(self, plugin_id: str) -> None:
        self._leased_packages.pop(plugin_id, None)
        if lease := self._leases.pop(plugin_id, None):
            lease.__exit__(None, None, None)

    def enable_plugin(self, plugin_id: str) -> bool:
        """Dynamically activate and mount a plugin. When it cannot start, ``errors`` says why."""
        if plugin_id not in self.manifests:
            self.window.log(f"Cannot enable unknown plugin: {plugin_id}")
            return False

        if plugin_id in self.instances:
            return True  # Already active

        manifest = self.manifests[plugin_id]
        context = None
        try:
            self._check_requirements(manifest)
            from src.app.components.lifecycle import validate_dependencies, dependency_ids
            from src.app.core.provider_catalog import get_catalog
            from src.app.core.provider_loader import load_capability
            package, capability = self._provider_packages[plugin_id]
            validate_dependencies(get_catalog(self.paths, app_roots=self.plugin_dirs), package.manifest)
            self._hold_packages(plugin_id, [package.id, *dependency_ids(get_catalog(self.paths), package.manifest)],
                                f"loaded app plugin {plugin_id}; disable it before replacement")
            plugin_cls = load_capability(package, capability, paths=self.paths)
            instance: Plugin = plugin_cls(manifest)

            storage_file = self.paths.state("plugins", f"{plugin_id}.json")
            context = PluginContext(plugin_id, self.window, storage_file,
                                    activated_explicitly=not self.enabled_states.get(plugin_id, False))

            instance.activate(context)

        except Exception as exc:
            if context is not None:
                try:
                    context.cleanup()  # what it added before it failed
                except Exception as cleanup_exc:
                    self.window.log(f"Plugin {plugin_id} cleanup failed: {cleanup_exc}")
            self._release_packages(plugin_id)
            self.errors[plugin_id] = str(exc) or type(exc).__name__
            if isinstance(exc, _Unmet):
                self.window.log(f"Cannot activate plugin '{manifest.name}' ({plugin_id}): {exc}")
            else:
                self.window.log(f"Failed to activate plugin {plugin_id}: {exc}")
                import traceback
                traceback.print_exc()
            return False

        self.instances[plugin_id] = instance
        self.contexts[plugin_id] = context
        self.errors.pop(plugin_id, None)
        self.enabled_states[plugin_id] = True
        self.save_states()
        self.pluginStateChanged.emit(plugin_id, True)
        self.window.log(f"Plugin activated: {manifest.name} ({plugin_id})")
        return True

    def _stop(self, plugin_id: str) -> bool:
        """Deactivate a running plugin and withdraw everything it added, even when its own code fails.

        Returns whether it stopped cleanly. If not, some of its code may still be running, so its packages
        stay held until Theta exits or the plugin next stops cleanly.
        """
        instance, context = self.instances.pop(plugin_id, None), self.contexts.pop(plugin_id, None)
        problems = []
        for step in (getattr(instance, "deactivate", None), getattr(context, "cleanup", None)):
            if step is None:
                continue
            try:
                step()
            except Exception as exc:
                problems.append(str(exc) or type(exc).__name__)
        if not problems:
            self._release_packages(plugin_id)
            self.errors.pop(plugin_id, None)
            return True
        reason = "; ".join(problems)
        self.errors[plugin_id] = f"It did not stop cleanly; restart Theta before replacing it: {reason}"
        self.window.log(f"Plugin {plugin_id} did not stop cleanly; restart Theta before replacing it: {reason}")
        self._hold_packages(plugin_id, self._leased_packages.get(plugin_id, ()),
                            f"app plugin {plugin_id}, which did not stop cleanly; restart Theta before replacement")
        return False

    def _release_default_editor(self, plugin_id: str) -> None:
        if self._settings.default_text_editor == plugin_id:
            self._settings.default_text_editor = "system"

    def disable_plugin(self, plugin_id: str) -> bool:
        """Dynamically deactivate and unmount a plugin. Returns False when it keeps running for unsaved work."""
        if plugin_id not in self.manifests:
            return False

        instance = self.instances.get(plugin_id)
        if instance and not instance.can_deactivate():
            return False
        if instance:
            self._stop(plugin_id)
        else:
            self.errors.pop(plugin_id, None)
        self.enabled_states[plugin_id] = False
        self._release_default_editor(plugin_id)
        self.save_states()
        self.pluginStateChanged.emit(plugin_id, False)
        self.window.log(f"Plugin deactivated: {self.manifests[plugin_id].name} ({plugin_id})")
        return True

    def can_shutdown(self) -> bool:
        """Resolve unsaved work before the host starts tearing down any resources."""
        return all(instance.can_deactivate() for instance in list(self.instances.values()))

    def shutdown(self, *, check: bool = True) -> bool:
        """Safely deactivate all running plugins on application exit without changing saved enabled states."""
        if check and not self.can_shutdown():
            return False
        return all([self._stop(pid) for pid in list(self.instances)])

    # ── Events ───────────────────────────────────────────────────────────────

    def notify_experiment_changed(
        self, exp_name: Optional[str], file_path: Optional[str]
    ) -> None:
        """Dispatch experiment changes to all active plugin contexts."""
        for context in self.contexts.values():
            context.notify_experiment_changed(exp_name, file_path)
