# Text editor

Enable **Text Editor** in **Settings → Core Plugins** to add the **Editor** panel and select it as
Theta's default text editor. **Settings → Text Editor** lets you switch back to the system editor
or change line wrapping. This preference controls files opened inside Theta, including `settings.toml`.

The editor has document tabs, New/Open/Save/Save As, undo/redo, find/replace, folding, and syntax
highlighting for Python, YAML, JSON, TOML, and Markdown. File-menu shortcuts act on the Editor panel
while it is selected. Closing a modified tab, disabling the plugin, or quitting prompts to save;
external changes are flagged before overwriting. CodeMirror 6 is bundled locally and works offline.

The editor accepts UTF-8 files (with or without a BOM) up to 10 MiB and preserves consistent
LF, CRLF, or CR line endings. It reports binary files, other encodings, and mixed line endings instead
of silently converting them.
