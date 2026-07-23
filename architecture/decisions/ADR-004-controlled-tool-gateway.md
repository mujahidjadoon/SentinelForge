# ADR-004: Controlled Tool Gateway

## Status

Accepted

## Context

Phase 3 introduces deterministic local tool execution, but agents must not gain direct access to arbitrary filesystem, shell, network, import, or service capabilities. The project needs a small gateway that can validate a requested tool, enforce non-negotiable local invariants, persist the result, and trace the lifecycle without pretending the future Policy Engine or Human Approval Gate already exists.

## Decision

All Phase 3 tool calls must pass through an injected `ToolGateway`. Agent adapters receive only a narrow run-bound gateway interface. They do not receive the tool registry, tool implementations, database connection, filesystem interface, environment variables, shell, network clients, or a service container.

Use a static injected in-memory `ToolRegistry` with exactly three built-in tools:

- `calculator.execute`
- `file.read`
- `local_document.search`

The registry is deterministic, rejects duplicates, rejects malformed names, rejects unknown tools, and does not support dynamic loading. Tool names in task JSON are data only; they are never import paths or callables.

Each tool has a strict Pydantic argument model with unknown fields forbidden. The schema layer catches missing required fields, wrong types, null bytes, and tool-specific shape errors. Gateway safety checks remain separate from schemas and enforce non-negotiable execution invariants such as deterministic/no-network metadata, approved read roots, symlink escape prevention, blocked sensitive names, file size limits, binary rejection, and bounded calculator complexity.

The calculator uses Python `ast` inspection and `Decimal` arithmetic. It does not use `eval`, `exec`, subprocesses, Python interpreter execution, imports from task content, or dynamic callable execution.

File reads are restricted to configured project-local read roots, currently `datasets/` and `sandbox/` by default. The gateway does not automatically approve the project root, `.env`, `.git`, `.idea`, the SQLite database file, or paths outside configured roots. Paths are resolved before reading so symbolic-link escapes are blocked.

Evidence records are compact references rather than complete copies of source files. Evidence can include relative paths, line numbers, hashes, and bounded metadata. Evidence is useful for auditability, but it is not proof of semantic correctness.

SQLite schema version 4 adds `tool_definitions`, `tool_calls`, and `evidence_records`. Built-in definitions are seeded by migration and upserted during initialization. Updating current tool metadata does not rewrite historical `tool_calls`; each call stores the tool version observed at execution time.

Tool metadata such as risk level and read-only flags is descriptive in Phase 3. It is not an authorization boundary by itself. The gateway enforces invariants now, and Phase 4 policy rules can later evaluate metadata, context, and requested actions before execution.

## Consequences

The deterministic tool agent demonstrates gateway-mediated calls without direct tool access. Successful tool calls create records, evidence references, and trace spans. Validation failures, blocked safety checks, unknown tools, runtime tool failures, and persistence failures remain distinguishable.

The CLI can inspect built-in tools, validate argument files, execute operator-initiated tool tests through the gateway, list/show tool calls, and inspect evidence. CLI execution still creates auditable run and trace context.

Phase 3 still does not implement a full Policy Engine, Human Approval Gate, prompt-injection engine, LLM/Ollama integration, dashboard, external APIs, web search, MCP, shell tools, file writes, file deletion, git tools, network requests, async jobs, or retries.

## Security Implications

The gateway reduces the blast radius of tool execution by making schemas, safety checks, persistence, and tracing mandatory for normal application flow. It is not a complete security sandbox. Future phases still need policy evaluation, approval workflows, stronger artifact provenance, red-team tests, and release-governance decisions.
