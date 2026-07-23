# ADR-003: Structured Trace System

## Status

Accepted

## Context

Phase 1 stored durable run, result, evaluation, and audit records, but it did not reconstruct the detailed execution timeline for a run. Phase 2 needs local, deterministic tracing for debugging and evidence review without introducing distributed telemetry, async workers, model calls, tool execution, dashboards, or external services.

Trace status must describe system execution health. It must remain separate from deterministic evaluation status: an agent can execute successfully, produce the wrong expected output, and still have a completed trace.

## Decision

Use dedicated SQLite tables for `traces`, `trace_spans`, and append-only `trace_events` in schema version 3.

Each run gets one trace. The trace has one root `run` span and child spans for task validation, agent lookup, agent execution, evaluation, persistence, and run finalization. Future model, tool, retrieval, policy, approval, and security spans can be attached under the same root or under more specific parent spans later.

Store spans separately from events. Span records carry operation duration, parent relationship, status, safe attributes, and final error summary. Trace events carry immutable chronological facts.

Use per-trace sequence numbers for events. The first event in each trace is sequence `1`, and each later event is allocated transactionally by reading the current maximum committed sequence for that trace inside the active SQLite transaction. Timestamps are still stored, but they are not the source of ordering truth. Distributed concurrent writers are outside Phase 2 scope.

Insert the trace first with `root_span_id` temporarily unset, then insert the root span and update `root_span_id`. This avoids an impossible circular foreign-key insertion problem. Repository and timeline validation enforce that the root span belongs to the same trace and has no parent.

Keep trace events append-only. Completed span and trace status fields may be updated, but historical events are not mutated and no trace delete API is provided.

Keep tracing synchronous and inside the existing run transaction. This preserves local deterministic behavior and avoids background failure modes before there is a real async runtime requirement.

Do not use OpenTelemetry in Phase 2. SentinelForge is not yet doing distributed tracing, network tracing, service propagation, Jaeger, Zipkin, or hosted telemetry. The local model can be adapted later if those requirements become real.

Centralize trace sanitization. Trace metadata redacts secret-like keys, common secret assignments in strings, limits string length, nesting depth, collection size, and serialized JSON size, and converts unsupported Python objects into safe summaries. This reduces scattered ad hoc filtering, but it is not a complete secret-detection system.

## Audit And Trace Separation

Audit events remain durable operational/security records for important lifecycle actions such as initialization, run creation, run completion, and run failure.

Trace events are detailed execution-timeline records for debugging and run reconstruction. They are not automatically duplicated into audit storage. Only important lifecycle events remain represented in both systems.

## Consequences

Every completed or failed Phase 2 run now has a structured trace linked to the run and task. Unknown agents and adapter failures create failed traces. Evaluation mismatches create completed traces with an evaluation span that records `FAIL`.

The trace repository performs parent validation, trace/run/span relationship validation, strict JSON deserialization, and terminal-state guards. Corrupt stored trace JSON raises a focused internal serialization error.

Because trace writes are part of the same local transaction, a transaction rollback prevents partial traces from being committed. If trace persistence itself fails, SentinelForge does not claim a completed trace exists.

## Security Implications

Trace attributes intentionally avoid raw task payloads, environment dumps, configuration dumps, stack traces, database connections, file handles, callables, classes, and arbitrary object serialization.

Trace export is restricted to approved project writable directories, currently `reports/` or `sandbox/`, rejects overwrite by default, and writes JSON atomically.

Phase 2 does not implement a Tool Gateway, Policy Engine, Approval Gate, Security Lab, Ollama integration, dashboard, regression engine, release gate, or USMOS integration.
