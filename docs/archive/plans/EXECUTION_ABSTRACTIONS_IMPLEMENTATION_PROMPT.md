# Implementation prompt: execution contracts

> Completed with the execution abstractions plan. Archived 2026-12-04 from `docs/plans/`. Current behavior: [execution contract](../../reference/EXECUTION_CONTRACT.md).

Implement [the plan](EXECUTION_ABSTRACTIONS_PLAN.md) in this repository. Read the complete revised plan, applicable AGENTS.md guidance, and relevant runtime/provider contracts before changing code. Treat this as implementation work, not another planning-only task.

Fix Theta's execution abstractions (phases A–D). General workflows are explicitly deferred: do not build a graph engine, workflow editor, generalized artifact routing, or meta-pipeline framework.

Execution requirements:

- Route every supported normal method/trial/replicate through one Theta-owned worker bootstrap that actually resolves and invokes the registered paradigm runner exactly once.
- Give the runner one resolved method execution. Keep experiment preparation, method expansion, site/queue/resource scheduling and plotting in the coordinator. Do not recurse into experiment dispatch from a runner.
- Define small versioned runner/context/result contracts; integrate Lightning and editable first-party SB3/d3rlpy adapters. Preserve supported learning behavior, backend-native checkpoints, alternate Python environments, telemetry, cancellation and isolated output ownership.
- Remove old execution-selector aliases and implicit fallback. Reject execution-selection `entrypoint`, method `runner`, `script`, and legacy `engine` at their relevant effective-config locations. No generic script adapter, old-precedence normalization or compatibility-only wrappers. Preserve provider manifest `entry_point`, which is implementation import metadata.
- Fail clearly on unresolved runners, incompatible selected providers, conflicting old selectors, and unsupported resume. Prove actual launcher dispatch, not just direct class construction. Identify evaluator invocation sites and test that each declared metric is computed once.

Local development policy:

- Start with the existing editable `sb3-dev` component. Inspect active source/profiles/manifests before editing; preserve unrelated work. Use or create an explicit editable d3rlpy dev component with correct identities, schemas, capabilities and provenance.
- Update active integration recipes to select dev IDs explicitly. Never shadow production IDs or silently redirect production selectors. Do not assume algorithm copying is supported by the model deep-copy tool.
- Do not edit protected installed Hub payloads or retained package snapshots. Do not build, upload, publish or redeploy production Hub packages during this implementation. Maintain a separate production-source migration/release handoff listing changed files and outstanding release steps.
- Breaking old Hub component execution contracts is explicitly accepted. Add minimal execution-compatibility validation; reject incompatible selected packages with ID/version and concrete migration guidance, while allowing unrelated runs/catalog browsing. Do not keep bad runtime behavior to make old Hub packages pass.
- Provide a preview/apply migration tool for explicitly selected editable first-party configs. Unknown external scripts and ambiguous declarations require manual resolution. Historical configs remain inspectable without a promise of execution compatibility.

Inspect the current tree and preserve unrelated changes. Implement changes in phase order, run targeted and launcher-level checks at each gate, and continue through the authorized local implementation without requesting routine design confirmation. Request permission only for actual sandbox restrictions or genuinely destructive actions. Do not publish or run broad production migrations.

Maintain an implementation status document with completed gates, exact validation evidence, remaining work and the production package migration matrix. Include real local smoke results and clearly distinguish locally checked Slurm composition from remote execution. Finish by reporting changed behavior, tests, limitations and the deferred release and workflow work. Do not stop at updating documents when implementation remains possible.

Keep progress updates and the final report concise and outcome-focused: changes made, validation results, blockers and remaining work. Do not include internal deliberation or step-by-step reasoning.
