# Launch input isolation incident, 2026-11-19

> Archived 2026-12-22. This copy leaves out the affected studies and their recovery. Current behavior: [launches](../reference/LAUNCHES.md).

Adding an unrelated ruleset to the workspace exposed a global snapshot check in an already running sweep. The old
worker bootstrap compared the entire live rules directory with its launch hash. New replicates rejected the added
files, even though the rules they used had not changed. The objective coordinator then scored the failed replicas
instead of propagating the failure, so trials were recorded as `COMPLETE` with invalid zero scores. This was a
launch-isolation and error-propagation defect.

## Implemented correction

New launches capture private copies of configs, provider code/profiles/assets,
declared workspace resources, framework config defaults, provider selections and
extension enablement. Late workers resolve those copies; live workspace changes
apply only to future launches. Symlinks are copied as content. Provider checks
still detect corruption of the captured inputs. Stable provider module names are
retained for checkpoints, and in-process module caches are cleared across launch
boundaries. Live component lifecycle operations are no longer blocked by workers
that already use private copies.

The objective coordinator rejects failed/incomplete replicates before scoring,
so tuning providers receive failure rather than an ordinary numeric objective.
Application code and the Python environment remain external runtime dependencies.
See [the launch contract](../reference/LAUNCHES.md).

Regression coverage includes a fresh worker after original provider deletion,
new component/ruleset additions, edits to rules/configs/provider selection and
enablement, config symlink changes, private-copy corruption, nested launches,
new-launch visibility, and failed-replicate objective rejection.

Verification: the focused 107-test regression batch passed, followed by the additional active-snapshot cleanup
test (all four launch tests passed).
