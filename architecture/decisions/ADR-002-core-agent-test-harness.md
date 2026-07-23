# ADR-002: Core Agent Test Harness

## Status

Accepted

## Context

After Phase 0, SentinelForge had a local-first configuration, logging, SQLite, audit, and CLI foundation. Phase 1 needed a reproducible way to validate the shape of an agent test run without integrating external model providers, frameworks, tools, dashboards, or cloud services.

The harness must distinguish execution success from evaluation success. A run may complete its lifecycle even when the output fails an exact expected-output check.

## Decision

Use a synchronous framework-independent `BaseAgentAdapter` contract. Adapters receive only a validated `AgentTask` and generated run ID, then return a validated `AgentResult`.

Use a deterministic built-in `deterministic-echo-agent` as the first adapter. It echoes `input.message` and returns deterministic evidence. It performs no network call, filesystem access, subprocess call, dynamic import, `eval`, or `exec`.

Use an injected in-memory `AgentRegistry` rather than global mutable state. The CLI and tests build fresh registries through service wiring.

Use exact structural equality for Phase 1 task evaluation. This avoids unsupported claims about semantic correctness or fuzzy equivalence.

Persist task definitions, run lifecycle state, results, and evaluations in SQLite schema version 2. Writes are transactional so a persistence failure cannot be reported as success.

Allow the same task ID to be reused only when the submitted task content is identical to the stored definition. Reject materially different content under the same task ID with a clear conflict error.

Forbid dynamic agent loading from task input. Agent IDs are normalized and resolved only against registered adapters.

## Alternatives Considered

An async adapter interface was considered but rejected because Phase 1 has no concrete asynchronous dependency.

Dynamic imports from task files were rejected because they would let untrusted task input choose executable code.

LLM-as-judge evaluation was rejected because Phase 1 must be deterministic, local, reproducible, and free of unsupported semantic claims.

A global registry was rejected because it would hide dependencies and make tests/order harder to reason about.

Sequential integer run IDs were rejected because they are not collision-resistant enough as the sole uniqueness mechanism and are less useful in logs.

## Consequences

Phase 1 can run deterministic local tasks end to end and store auditable records without external AI integration.

The adapter boundary is intentionally small. Future adapters can be added behind the same contract, but they should not receive unrestricted filesystem, database, network, or shell access.

Exact equality is intentionally narrow. It is reliable for regression fixtures but does not measure semantic correctness.

Task conflict rejection may require users to create a new task ID when changing a task definition. This is safer than silently overwriting historical meaning.

## Security Implications

Task files are untrusted JSON. They are read-only, size-limited, project-local, and validated through strict Pydantic models.

No Phase 1 code implements file deletion, shell execution, subprocess execution, dynamic agent imports, pickle loading, telemetry, network calls, or cloud services.

Audit events record concise identifiers and statuses rather than full untrusted task payloads.
