# ZCode kernel replacement implementation contract

Authorized scope (2026-12-11): replace and remove the DSH execution kernel and
the Python agent Harness, retain the DSH WebUI, restore all UI actions and
scheduling using the ZCode kernel, test on WSL, remove native Windows deployment,
provide simple WSL deployment, and update maintained documentation. Submit a PR
after verification; do not merge main.

## Architecture

- Use the real upstream `@zcode/bootstrap` `createZCodeApp` API, pinned to
  `82a618d43999f50b22115cfba5d602ec2c6b9e8b`. No ZCode client, per-turn CLI,
  LLM-provider wrapper, or fallback to a DSH/Python execution loop.
- ZCode and its integration own session state, messages, event history,
  context, model execution, tools, approvals, cancellation and persistence.
- Retain DSH UI components and the compatibility contracts necessary to drive
  them. UI projections are rebuildable views of kernel state, not an independent
  agent execution or persistence authority.
- Preserve Python scientific computation, workflow execution, MCP and artifacts.
  Remove Python conversation orchestration after extracting its deterministic
  utility functions and replacing API dependencies.
- Linux/WSL is the deployment target. Windows hosts the browser. WSL networking
  uses mirrored mode; no manual IP or port-forward configuration.
- Existing main checkout, data, sessions, environments and backups remain intact.

## Work and verification

1. Pin and build the actual upstream kernel; validate real app creation and
   session recovery without model calls, then a real configured-provider turn.
2. Implement session lifecycle and structured events: text and available reasoning,
   tool execution, approval decisions, queued input, interruption, errors and
   exactly one terminal state per started turn.
3. Restore DSH WebUI actions, attachments, workspaces, models, history, exports,
   scheduling and canvas; test via the real browser and the kernel, not just mocks.
4. Extract deterministic material services; delete legacy Python/DSH execution
   entry points, dependencies and fallback paths, retaining scientific regressions.
5. Provision a pinned Linux runtime with external persistent state, exact health
   checks, owned-process shutdown, useful diagnostics and a reproducible installer.
6. Execute the UI inventory, persistence/concurrency/cancellation suite and real
   materials workflows on WSL. Report workflow construction, method correctness,
   numerical reproducibility and latency separately.
7. Update README, deployment, configuration, architecture, use and test documents;
   label historical records. Review the final diff and CI before submitting PR.

Every claim of completion must link to fresh verification evidence. Runtime
availability, mock checks and real kernel/UI checks are reported separately.
