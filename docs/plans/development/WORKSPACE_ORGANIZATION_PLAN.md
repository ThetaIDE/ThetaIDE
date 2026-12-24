# Workspace organization proposal

## What the current layout conflates

`config/experiment/` contains runnable recipes and group defaults. The neighboring
config groups can contain workspace overrides or reusable profiles. Component
source is spread across top-level directories by kind, and an authored package
can have profiles outside its source folder. The current meaning of
`experiments/`, when present, is a component authoring destination.

Workspace resources introduce another distinction. For example, the NSFR
manifest declares the rules resource. Theta searches both package assets and
the workspace's root-level `rules/` for entries. The declaration identifies a
consumer and a discovery contract. It does not establish ownership of every
ruleset in the workspace. Moving that folder wholesale would make the same
ownership mistake in the opposite direction.

## Proposed layout

```text
workspace/
  experiments/
    cartpole/
      _base.yaml
      baseline.yaml
  components/
    cartpole-environment/
      .theta_component.json
      configs/
      <package source and assets>
    symbolic-agent/
      .theta_component.json
      configs/
      rules/
  shared/
    profiles/
    resources/
      rules/
  datasets/
  results/
  docs/
  .thetaide/
```

- **Experiments** contains runnable YAML and group defaults. Keep the selector
  `cartpole/baseline` when changing the recipe's physical location. Start with
  the existing group hierarchy so recipes can move without inventing a new
  directory or config format for each experiment.
- **Components** contains one directory per authored package. Its manifest
  declares its kind and identifies its entry points and assets. Component
  profiles and rules used as part of that package travel with the source.
  A component that supplies experiment recipes can ship them as package
  profiles. It still lives under `components/`.
- **Shared** holds deliberately reusable workspace resources and profile
  overrides. A recipe pins or overrides settings specific to that run. A
  package ships the profiles and assets it maintains. A workspace author puts
  a profile or resource under `shared/` when they maintain it independently
  of any package. A manifest can declare a resource name without picking its
  workspace location.
- **Datasets, results, and docs** hold project inputs, run outputs, and project
  documentation. Keep these paths stable in this redesign. Inventory existing
  discussion content and its links before deciding whether to move it.
- **Theta state** stays under `.thetaide/`. The application store continues to
  own installed packages. Create optional workspace directories when first
  used.

## Editor behavior

The workspace browser starts with Experiments and Components as peer
sections. Experiments opens at recipe groups, with actions to create a recipe
or group defaults. Components lists authored packages by manifest name.
Expand one package to see its source, profiles, and assets together. Use kind
as a filter since one package can declare several capabilities.

Show shared files, datasets, results, and project notes when present. Give
unclassified files a place in the filesystem view so they remain visible
during cleanup. Keep installed packages in the Components catalog and offer
read-only inspection from there. A workspace can contain either or both types
of authoring work. An empty section offers its corresponding creation action.

## Work sequence

1. **Inventory and review a real example.** Produce a read-only inventory of
   Data Workspace. Classify each populated directory as recipes, authored
   packages, shared assets, inputs, outputs, notes, or unresolved. Cross-check
   manifests, selectors, and references. For the rules, list which entries are
   shipped by a package, which are authored for a package, and which are
   shared or still ambiguous. Review what the proposed tree would look like
   for the actual workspace before implementing it.
2. **Define the storage contract.** Put the new paths behind `WorkspacePaths`
   and version the workspace layout. Resolve recipes through the existing
   config resolver while preserving selectors, defaults inheritance, and
   package and workspace profile precedence. Discover authored packages by
   manifest under the single component root. Update the verifier, scaffolding,
   provider discovery, and resource services together. Keep the manifest
   contract generic.
3. **Prove the move on fixtures.** Build a dry-run relocation report showing
   each source, destination, proposed reference update, and ownership question.
   Test it against a disposable copy before touching a research workspace.
   Account for run snapshots, site bundles, and saved links. Require review
   for ambiguous paths and collisions. Keep relocation out of runtime path
   resolution and leave historical run records as written.
4. **Build the authoring flows.** Drive the editor tree, New Experiment, and New
   Component from the agreed layout. Update CLI guidance, in-app help, and tests
   together. The earlier editor dropdown is a prototype and the proposed tree
   supersedes it.

## Acceptance checks

- Create an experiment in a new workspace and find its YAML and group
  defaults together. Validate and launch it by the same selector in the
  editor and CLI.
- Scaffold an authored component and find its source, profiles, and assets in
  one package directory. Edit, validate, and export it from there.
- Resolve both a package-owned resource and an explicitly shared resource by
  their existing IDs, and preserve duplicate detection.
- Compose and replay representative experiments before and after the fixture
  move. Compare effective config, provider and asset selection, and access to
  earlier run records.
- Review the proposed Data Workspace tree in the dry run and account for
  every populated folder before applying any move.
