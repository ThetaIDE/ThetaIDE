# Filetree actions

Use **Sort files** in the tree toolbar to choose **Default**, **Alphabetical**, **Last created**, or **Last updated**. Default restores the pane’s usual order. The other options sort each level independently, with folders above files. The date options put the newest entries first. Each folder inherits the newest applicable date from its descendants, including collapsed branches.

Date sorting uses filesystem creation and modification times or the dates supplied by the source, such as Results or Zotero. When the filesystem or source provides no creation timestamp, file listings use the modification time. Reload the tree to pick up external changes. In the Text Editor, you can reselect the date option to rescan the current folder.

The Discussion sidebar shows **File types** above the tree. Use the **LaTeX** and **Figure** switches alongside text search. Closing text search keeps the file types you selected.

Opening a folder automatically opens its sole visible subfolder and follows the chain until there are zero or multiple subfolders. Project Docs can also preview a document when it is the only choice along the branch.

The Experiment, Components, Results, Results Files, Discussion, Project Docs and Text Editor filetrees use the same trash icon and right-click **Delete…** action. Delete and Backspace invoke the same action while the tree has keyboard focus. Right-click a selected row to act on the existing selection, or right-click another row to act on that row. Each tree confirms the deletion using the names and scope of its targets.

Results Files deletes individual local artifacts. Its folders organize the results listing. Use the main Results tree to delete runs or groups. In Discussion, delete a figure or select a folder to delete all its figures and their associated text, including figures hidden by the filter. The Text Editor moves selected files and folders to the system Trash and protects installed component files and their containing folders. Project Docs (Knowledge Base) moves selected files and folders under `docs/` to the system Trash; the `docs/` folder itself cannot be deleted.

**Add to Archive** moves editable files and folders out of their source trees and into **Knowledge Base → Archive**. A Discussion figure and its text are archived together. In Archive, **Restore** returns a moved item to its original location and refuses to overwrite an existing file or folder. **Delete…** moves the archive entry to the system Trash. Generated exports, protected files and external references use **Save a copy to Archive**. For these items and copies saved by older versions, use **Restore to…** to choose a destination folder.

New filetrees inherit `FileTreeWidget` from `src.app.api.desktop`. Register each Qt tree with `_connect_file_tree`, use `_init_tree_toolbar` to build its shared toolbar, and return any other toolbar buttons from `_toolbar_groups`. Use `FileTreeItem` for rows, identifying folders and supplying a file path or activity dates. Call `_sort_file_items` after changing the rows. Implement `deletion_targets(items)` to validate and resolve the selection, `_prompt_delete_targets(targets)` to confirm and perform the operation, and `_add_context_actions(menu, item, items)` for any additional actions. Use a stable `mode` and the host's toolbar settings store to persist button positions.
