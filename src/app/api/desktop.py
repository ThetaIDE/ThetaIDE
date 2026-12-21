"""Desktop SDK for app plugins and contributed settings/monitor widgets.

Importing an export loads Qt; headless code must not import this module.

Plugin lifecycle
    ``Plugin``, ``PluginManifest``, ``PluginContext`` (the host facade passed to
    ``Plugin.activate``; use its services instead of host window attributes)
Shared controls and appearance
    ``label``, ``ComboBox``, ``SpinBox``, ``DoubleSpinBox``, ``svg_icon``,
    ``theme_color``, ``current_theme``, ``typography_style``, ``style_tool_button``, ``refresh_tool_icons``
Document and run titles
    ``BreadcrumbTitle``, ``BreadcrumbChoice``
Document navigation
    ``DocumentTabs``, ``DocumentTree``
File trees and archives
    Activity timestamps and cache invalidation for workspace file trees, and
    ``copy_entry`` for staging a file or folder in the workspace archive.
Notifications
    ``Toast`` (an in-window notification card; add it to the host's toast stack)
Shared tree toolbars (persist through ``PluginContext.tree_toolbar_store()``)
    ``FileTreeWidget``, ``FileTreeItem``, ``TreeHeaderWidget``, ``DraggableToolButton``, ``TreeToolbarPersistence``
"""
from ._exports import lazy_exports

_EXPORTS = {
    "Plugin": "frontend.plugins.base:Plugin",
    "PluginManifest": "frontend.plugins.base:PluginManifest",
    "PluginContext": "frontend.plugins.context:PluginContext",
    "label": "frontend.widgets:label",
    "ComboBox": "frontend.widgets:ComboBox",
    "SpinBox": "frontend.widgets:SpinBox",
    "DoubleSpinBox": "frontend.widgets:DoubleSpinBox",
    "svg_icon": "frontend.sidetabs:svg_icon",
    "theme_color": "frontend.theme:theme_color",
    "current_theme": "frontend.theme:current_theme",
    "typography_style": "frontend.theme:typography_style",
    "style_tool_button": "frontend.tree_tools:style_tool_button",
    "refresh_tool_icons": "frontend.tree_tools:refresh_tool_icons",
    "NO_ACTIVITY": "src.app.services.file_activity:NO_ACTIVITY",
    "directory_activity": "src.app.services.file_activity:directory_activity",
    "invalidate_activity": "src.app.services.file_activity:invalidate_activity",
    "latest": "src.app.services.file_activity:latest",
    "path_activity": "src.app.services.file_activity:path_activity",
    "timestamp": "src.app.services.file_activity:timestamp",
    "copy_entry": "src.app.services.knowledge_archive:copy_entry",
    "TreeHeaderWidget": "frontend.tree_tools:TreeHeaderWidget",
    "FileTreeItem": "frontend.tree_tools:FileTreeItem",
    "BreadcrumbTitle": "frontend.breadcrumbs:BreadcrumbTitle",
    "BreadcrumbChoice": "frontend.breadcrumbs:BreadcrumbChoice",
    "DocumentTabs": "frontend.document_tabs:DocumentTabs",
    "DocumentTree": "frontend.document_tabs:DocumentTree",
    "FileTreeWidget": "frontend.tree_tools:FileTreeWidget",
    "DraggableToolButton": "frontend.tree_tools:DraggableToolButton",
    "TreeToolbarPersistence": "frontend.tree_tools:TreeToolbarPersistence",
    "Toast": "frontend.toast:Toast",
}
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
