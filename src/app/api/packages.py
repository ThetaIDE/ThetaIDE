"""Cross-package exports.

    ``provider_export(package_id, name)``  load an object another package declares in its
                                           manifest ``exports``. The calling package must list
                                           ``package_id`` in ``dependencies.components``, and a
                                           declared version range must match the installed version.
    ``configured_export(reference)``       load the export a configuration value names as
                                           ``export://<package>/<name>`` (for hooks that users
                                           select in profiles); no dependency declaration is needed.
    ``environment_resource(environment, relative)``
                                           a file under the ``resource_root`` an environment
                                           capability declares, for packages that pair with it.
    ``load_selected(kind, selection)``     load the component a component-reference parameter
                                           (``x-theta-domain``) selects and call its entry point
                                           with the selection's parameters.
    ``resource_entries(name)``             entry ID -> directory of a workspace resource packages
                                           declare in ``workspace_resources`` (the workspace's ``<name>/`` and
                                           the declaring packages' own entries).
    ``resource_entry(name, entry)``        the directory of one such entry.
    ``selected_capability(kind, selector)``
                                           the provider capability a configured selector names
                                           (``.id``, ``.kind``, ``.metadata``, ``.load()``, and its
                                           package's ``.package_id``, ``.package_version`` and
                                           ``.package_sha256``), or None, for runners that accept
                                           an independently selected component.
    ``component_references(kind, selector)``
                                           the papers an installed component declares in its
                                           manifest ``references``.
    ``experiment_references(cfg)``         the papers behind a composed experiment, each with the
                                           capability IDs it covers in ``used_by``.
    ``bibtex(reference)``                  a BibTeX entry for one of them.

See docs/reference/REFERENCES.md and docs/reference/PLUGIN_STORAGE.md#cross-package-exports.
"""
from ._exports import lazy_exports

_EXPORTS = {name: f"src.app.core.provider_loader:{name}" for name in ("provider_export", "configured_export", "environment_resource", "selected_capability", "resource_entries", "resource_entry")}
_EXPORTS["load_selected"] = "src.app.core.requirements:load_selected"
_EXPORTS.update({name: f"src.app.core.references:{name}" for name in ("component_references", "experiment_references", "bibtex")})
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
