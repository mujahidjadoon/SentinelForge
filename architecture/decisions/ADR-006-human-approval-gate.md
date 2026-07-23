# ADR-006: Human Approval Gate

## Status

Accepted for Phase 5.

## Context

Phase 4 introduced deterministic policy decisions. `REQUIRE_APPROVAL` blocked execution but only produced a pending approval snapshot. SentinelForge now needs a local, durable, explicit human decision point without weakening the Tool Gateway, policy engine, trace system, or local-first constraints.

## Decision

SentinelForge stores approval requests, reviewer decisions, and resumed execution linkage in SQLite schema version 6. A policy `REQUIRE_APPROVAL` decision creates one durable approval request for the original tool-call attempt, then the original run remains `RunStatus.BLOCKED`.

Approval and execution are separate commands. `approvals approve` records local human authorization and never invokes the tool. `approvals resume` creates a new linked run, trace, and tool-call attempt and executes only through the Tool Gateway approved pathway.

Approval requests are bound to a canonical `sha256:` fingerprint over:

- agent ID,
- tool name,
- tool version,
- normalized arguments,
- original tool-call ID,
- original policy-decision ID,
- risk level,
- resolved project-relative path when applicable.

Runtime timestamps and approval IDs are excluded. This makes approval reusable only for the exact reviewed action scope.

Resume revalidates expiration, replay state, decision fingerprint, tool registration, tool version, argument schema, Gateway safety, and current active policy. Current `ALLOW` may proceed. Current compatible `REQUIRE_APPROVAL` may proceed when the approved action scope still matches. Current `DENY` or policy evaluation errors block execution.

Approvals are single-use. Successful execution marks the request `CONSUMED`. A failed or blocked execution attempt marks it `EXECUTION_FAILED`; retry requires a new approval request.

Reviewer and operator identities are local asserted strings. They are audit metadata, not cryptographic signatures, SSO claims, OAuth identities, LDAP identities, hardware-backed attestations, or enterprise non-repudiation.

No dashboard, notification system, remote approval channel, multi-reviewer quorum, delegation workflow, LLM reviewer, or autonomous approval is included in Phase 5.

## Consequences

The original blocked run remains historically accurate and is never rewritten as completed. The resumed run has separate trace and tool-call evidence while `approval_executions` links it back to the original request and decision.

Approval cannot override Gateway safety. If a path becomes unsafe, a tool is disabled, a tool version changes, arguments no longer validate, or policy later denies the action, resume fails closed.

Lazy expiration avoids background workers and keeps the system synchronous and local-only. Expiration is persisted when the request is shown, decided, or resumed after its TTL.

The CLI workflow is explicit:

```bash
sentinelforge approvals show <approval-request-id>
sentinelforge approvals approve <approval-request-id> --reviewer mujahid
sentinelforge approvals resume <approval-request-id> --operator mujahid
```

Future phases may add a local UI, enterprise identity integration, notifications, or multi-reviewer rules by creating decision records through the same service boundary. They must not bypass fingerprint validation, replay protection, Gateway safety, or current policy re-evaluation.
