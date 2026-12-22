# Share and apply settings presets

A settings preset is your Theta setup as one text file: theme and typography, sidebar layout, the plugins you use,
hotkeys, editor and panel preferences. Anyone can apply it to set Theta up the way you have it. Presets are listed on
Theta Hub in their own feed, apart from components and plugins.

Open **Settings → Workspaces**. Below the workspace data and the settings file are three boxes: **Share your
setup**, **Apply a preset** and **Theta Hub presets**.

## What a preset carries

A preset is a TOML file. Its `[preset]` table names it. Every other table is a `settings.toml` section, spelled
exactly as `settings.toml` spells it, so you can read a preset the way you read your settings file.

| Group | Sections | Notes |
|---|---|---|
| Appearance | `[appearance]` | When your theme is a custom one, its colors travel with the preset. |
| Sidebar layout | `[sidebar]` | Panel order, shown panels, bins, and the panels Theta opens on. |
| Plugins | `[plugins] enabled` | The plugins that are on. Applying the preset turns on exactly these: installed plugins it leaves out are turned off, and missing ones install from Theta Hub. |
| Hotkeys | `[hotkeys]`, `[shortcuts]` | |
| Editor | `[editor]`, `[components]` | |
| Terminal | `[terminal] activate_venv`, `show_frame` | |
| Panel preferences | `[results]`, `[filetree]`, `[notifications]` | |
| Training resources | `[training]` | Not exported unless you choose it: these limits suit one machine. |

Settings that belong to one machine or workspace never travel: `[backend]`, the terminal's `shell`, `cwd` and
`startup_command`, remembered file paths under `[config_viewer]`, and the workspace session. A preset that contains
them is refused, so applying a preset never runs someone else's startup command.

```toml
[preset]
format = 1
name = "Quiet dark"
description = "Nord, editorial type and tmux-style hotkeys"
author = "Your name"

[appearance]
theme = "Nord"
typography_theme = "editorial"

[hotkeys]
action_key = "ctrl+b"

[hotkeys.bindings]
terminal = "Action + Action"
```

## Export your setup

Choose **Export preset…**, give the preset a name, pick the groups to include and save the `.toml` file. From a
terminal:

```bash
theta preset export my-setup.toml --name "My setup" --description "What it is for"
theta preset export machine.toml --name "Lab machine" --group training --group terminal
```

## Apply a preset

Choose **Apply preset file…**, or **Apply** next to a preset in **Theta Hub presets**. Theta shows each group the
preset carries, and how many of your settings it changes, before it writes anything. Clear a group to keep your own
settings for it.

Applying a preset replaces the keys it carries and keeps every other setting. Theta first saves a copy of
`settings.toml` beside it, as `settings.before-preset-<time>.toml`, and keeps the last five copies.
**Restore previous settings** puts back the newest copy and turns your plugins back on or off to match it. Plugins that
the preset installed stay installed.

`theta preset check FILE` reports whether a file is a preset Theta can apply, and what it carries, as JSON.

## Publish on Theta Hub

Theta Hub lists presets in `dist/presets.json`, built from `registry/presets/`. To publish yours:

1. Export the preset and run `theta preset check` on it.
2. In the Hub repository, add the file as `presets/<id>-<version>.toml` and a listing as
   `registry/presets/<id>.json`:

   ```json
   {
     "id": "quiet-dark",
     "name": "Quiet dark",
     "kind": "preset",
     "version": "1.0.0",
     "description": "Nord, editorial type and tmux-style hotkeys.",
     "author": {"name": "Your name", "github": "your-username"},
     "releases": {
       "1.0.0": {
         "url": "https://raw.githubusercontent.com/ThetaIDE/ThetaHub/main/presets/quiet-dark-1.0.0.toml",
         "sha256": "<shasum -a 256 of the file>"
       }
     }
   }
   ```

3. Run `python scripts/validate_manifest.py --check-archives` and `python scripts/build_index.py`, then open a pull
   request. The Hub's checks run `theta preset check` on the file.

A preset file may be hosted anywhere over https. Its listing must name the file's SHA-256, and Theta refuses a
download that does not match it. **Publish on Theta Hub…** in Settings → Workspaces opens these instructions in the Hub
repository.
