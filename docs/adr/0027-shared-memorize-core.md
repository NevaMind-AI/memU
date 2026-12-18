# ADR 0027: Share the Memorize core and separate read and write paths

Status: Proposed · [中文](0027-shared-memorize-core.zh.md)

## Context

Developer and Host prepared the same types of jobs but initialized and committed their workspaces separately. Developer jobs could send agents to one directory for both reading and writing while ordering them never to modify it ([#931][issue]).

## Decision

`memu.app.memorize` owns projection and window planning after input normalization, batch planning, mirror refresh, job rendering, and staged commit and cleanup. Developer supplies validated conversations; Host still owns raw session interpretation, cursor promotion, scheduling, budgets, and execution. Both use the same workspace operations without adding entry points to `MemoryService`.

Existing recall files populate a read-only mirror. Each run starts with empty output tracks, and later jobs prefer the staged file over the mirror. Developer uses a private mirror for every run. Hosts can share the existing mirror for the same configured store; a different or ephemeral store uses a run-local mirror. Scope-filtered retrieval can return bodies inline instead of publishing to a shared path.

A successful backend response precedes manifest advancement and cursor promotion. Runs with post-acknowledgement cleanup failures cannot resubmit their output. This does not make ambiguous backend failures transactional. Already prepared workspaces retain their original commit paths and manifests.

[issue]: https://github.com/NevaMind-AI/memU/issues/931
