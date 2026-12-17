# Open artifacts with Theta links

On macOS, launch the checkout normally with `theta-ide` or `python -m frontend` to register its local app bundle. A `thetaide://` link can then open Theta and show the referenced file. If a chat client displays the link as text, paste it into **File → Open Theta Link…** in Theta.

Right-click a text document in **Knowledge Base → Project Docs**, a figure or LaTeX report in **Discussion**, or a run artifact in **Results → Files**, then choose **Copy Theta Link**. The Plot Viewer can also copy a link to its current workspace CSV or image.

## Generate a link for a chat response

Run `theta link` in the workspace. From a source checkout, use `python -m run_pipeline link` with the same arguments. Add `--label` to emit a Markdown link ready for a chat message.

```sh
theta link doc docs/README.md --label 'Open project documentation'
theta link plot plots/learning-curves.png --label 'Open learning curves'
theta link artifact plots/cartpole/run-1/reward.png --run cartpole/run-1 --label 'Open run reward plot'
```

Use `figure` for a Discussion figure's YAML and `report` for its LaTeX source. These and `doc` and `plot` take paths relative to the workspace root. An `artifact` path comes from its run manifest and is relative to the results directory. Use `--workspace /path/to/workspace` when generating a link from another directory.

Links refer to files in a Theta workspace and open locally. For a workspace outside the app bundle's default checkout, have that workspace open when clicking the link. You can also launch it directly with `theta-ide --workspace /path/to/workspace --open-link 'thetaide://…'`.
