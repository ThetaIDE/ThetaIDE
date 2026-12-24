# Launch collisions plan

> Completed and archived 2026-12-23. Current behavior: [bundle uploads](../../reference/CLUSTER_STORAGE.md#bundle-uploads).

Status: done 2026-12-23. On a real Slurm cluster, a recipe was pushed twice with different settings; the first push's command submitted the first version, and the job completed and synced.

Two pushes to the same cluster must never change what either one submits. Before this plan they could, sometimes without an error. It makes two changes, both in the core:

1. The run command from `site push` submits the bundle that push uploaded.
2. A launch refuses to submit once the active bundle has changed.

## Before this plan

Every site profile with the same `connection.remote_root` shares one remote project folder, which holds one active bundle. `site launch` and detached launches activate their own upload and submit it while holding `.thetaide/site-launch.lock`, so they take turns.

`site push` does neither. It activates at once without the lock, and the run command it returns submits whichever bundle is active when it runs.

These cases were reproduced locally with the real Slurm component and a stand-in `sbatch`. The two "during" cases use `one_job_per_method: true`, which submits several jobs per launch.

| Case | Before | After |
|---|---|---|
| Push A, push B, run A's command | Refused: A's recipe is not found | Submits A |
| Push a recipe, push a changed version, run the first command | **Submits the second version, no error** | Submits the first version |
| Another recipe is pushed while a launch is submitting | Stops partway, with some jobs submitted | The push waits, and the launch completes |
| The same recipe is pushed while a launch is submitting | **One launch mixes two versions, no error** | The push waits, and the launch completes |
| The active bundle changes during a run command typed by hand, which holds no lock | Same as the two rows above | Stops with an error that names the jobs already submitted |

Jobs that are already queued keep their own recipe: scratch execution pins the bundle archive at submission.

## Change 1: a push's command runs that push

In `src/app/sites/transfer.py`:

- **Command.** `push` returns a `command` that takes the launch lock, activates its own upload by digest, and submits it. `site launch` already does this with `compute_command`:

  ```bash
  cd ROOT && flock .thetaide/site-launch.lock bash -c \
    'PYTHON UPLOAD/run_pipeline.py site _activate --root ROOT --source UPLOAD --bundle-sha256 SHA --keep-upload && exec PYTHON run_pipeline.py EXPERIMENT OVERRIDES'
  ```

- **Activation.** `push` still activates, because first-run setup installs from the active bundle's requirements file. It now takes the launch lock first, waiting up to 10 minutes. If the lock is still busy, it fails with "Another launch is still submitting. Push again when it has finished." `ssh()` stops every command after 180 seconds, so it needs a `timeout` argument for this call.
- **Upload lifetime.** Activation currently expires the upload, and the next sync deletes it, which would break the returned command. Add `--keep-upload` to `_activate` to leave the lease alone, and give every push the 7-day lease that deferred pushes already have. After that, the command reports "This upload has expired. Push again."
- **Lock path.** Define `.thetaide/site-launch.lock` once in the core and use it in `transfer.py` and `detached.py`.

The result keeps its field names, so scripts that run `command` need no change, unless they take the launch lock themselves: they would then wait on their own lock.

`push(defer_activation=True)` and its `compute_command` stay as they are. The installed Slurm component calls them.

## Change 2: one launch, one bundle

- **Read the digest first.** `run_pipeline.py` reads the active bundle's digest before it freezes the configuration, and passes it to `execution.submit` as `bundle_sha256`.
- **Check it for every job.** The SDK's `current_bundle` moves from `bundle.current` to a new `execution.current_bundle`. During a submission it raises if the active digest is no longer the one the launch started with:

  > Another push replaced the uploaded bundle during this launch. Launch again.

- **Shared-workspace runs.** These build a bundle per job and never call `current_bundle`, so `execution.submit` also makes the check before each method.

Slurm already calls `current_bundle` for each job while holding the transfer lock, which activation holds too. It therefore can't read a half-activated bundle, and it needs no change or Hub release.

A prototype of the digest check gave the expected errors in both "during" cases with the installed Slurm component. A command of the form in change 1 submitted the first version after a second push. `test_scheduler_components.py` and `test_site_incremental_push.py` passed with the prototype.

## Tests

- `tests/test_site_incremental_push.py`
  - The returned command activates its own upload under the lock.
  - Two pushes of one recipe with different settings: each command submits its own version.
  - A push waits for a held lock, and fails with the message above when the wait runs out.
  - The upload survives activation and a sync's cleanup until its lease ends. An expired upload gives the message above.
- `tests/test_scheduler_components.py`, with the fixture scheduler
  - The active bundle changes between two methods: the second is refused, and the error names the first job.
  - The active bundle changes between reading the digest and the first job: nothing is submitted.
- `tests/test_sites.py`: `execution.submit` still works for a scheduler that builds its own bundles.
- macOS has no `flock` command, so these tests need a small stand-in on `PATH`.

Before merging, rerun the five cases above against the installed Slurm component. Then push and run one short smoke recipe on a real cluster.

## Steps

1. Change 2 and its tests. It is the smaller change and works alone.
2. Change 1 and its tests.
3. Documentation: [cluster storage](../../reference/CLUSTER_STORAGE.md#bundle-uploads), [the scheduler contract](../../reference/SCHEDULER_CONTRACT.md#bundles), [cluster jobs](../../guides/CLUSTER_JOBS.md) and the in-app help.
4. The checks above, then merge when no launch or push is running.

Jobs already queued or running are not resubmitted or changed.

## Not included

- **App version of queued jobs.** A queued scratch job loads its training code from its pinned bundle, but the supervisor that starts it imports Theta from the shared folder. A later push can therefore change the supervisor's version. This comes from reading the code and has not been reproduced. A fix would be in the Slurm component and need a Hub release.
- **A separate remote folder per launch.** This would remove the shared state altogether, but environments, datasets, receipts and sync all assume one project folder. The two changes above fix the reproduced cases without that.
