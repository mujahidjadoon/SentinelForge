# ADR-008: Release Qualification and Quality Gate

## Status

Accepted for Phase 7.

## Context

Phase 6 can execute deterministic evaluation suites, preserve evidence, approve immutable baselines, and compare current behavior against those baselines. That proves whether particular evaluations passed, but it does not produce a release-level decision tied to a build candidate, release profile, local policy state, configuration, environment, auditability, and manifest integrity.

SentinelForge needs a local release gate that can say whether a candidate is qualified, rejected, requires manual review, or errored. The gate must be deterministic, auditable, manifest-backed, and conservative. It must not execute tools, resume approvals, create baselines, run deployments, mutate Git, contact cloud services, or rely on LLM judgment.

## Decision

SentinelForge adds SQLite schema version 8 for release qualification state:

- build candidates,
- release profiles,
- release profile rules,
- release qualification runs,
- release qualification inputs,
- release qualification rule results,
- release qualification manifests,
- release qualification comparisons,
- release qualification trace events.

Build candidates are explicit immutable records. Candidate creation fingerprints the SentinelForge version, schema version, active policy ID/version/hash, release-relevant configuration, environment summary, source reference, creator, and metadata. Candidate lifecycle status is mutable, but it is excluded from the candidate content hash.

Release profiles are local YAML or JSON files loaded only from the configured profile root. Profiles are versioned and persisted with content hashes. Same profile ID/version content drift is rejected. Active newer versions supersede older active persisted versions without deleting historical profile records.

Qualification requires explicit completed evaluation run IDs by default. The input collector reads existing Phase 6 evaluation runs and case results, active and referenced baselines, regression comparisons, evaluation trace events, persisted policy sets and decisions, pending approvals, unresolved approval executions, evidence records, child traces, trace events, audit events, and compact configuration/environment summaries. Missing candidate, profile, or evaluation resources surface as qualification resource errors.

The rule engine uses typed deterministic rules. Supported checks cover required suites, pass status, scores, failed/error/blocked case counts, baselines, regression severity and counts, assertion types, specific cases, evidence, trace integrity, audit integrity, policy/configuration/environment allowlists, schema/version matches, approval state, security invariants, side effects, input age, and manual review.

Decision aggregation is conservative. Input errors and rule errors fail closed when configured. Blocking and critical failures reject. Review outcomes produce `REQUIRES_REVIEW` only when the profile allows manual review. A profile cannot use manual review fallback for blocking or critical rules. Only all required evidence passing without terminal review yields `QUALIFIED`.

Every completed qualification writes a deterministic local report and a manifest. The manifest stores content hashes for the candidate, profile, evaluation inputs, baselines, regressions, policy, configuration, environment, rule results, and qualification. Manifest verification recomputes both stored and file payload hashes. Qualification comparison classifies completed runs as no change, improvement, degradation, incomparable, or error.

Phase 7 exposes CLI commands under `candidates`, `release-profiles`, and `releases`, with dedicated exit codes for candidate/profile validation, rejected/review/error decisions, manifest integrity failures, and qualification degradations.

## Consequences

Release decisions now have a durable local chain of evidence. A user can inspect the candidate, profile, input hashes, rule outcomes, report, manifest, audit events, and qualification trace events that produced the decision.

The quality gate remains deterministic and local. It can block or qualify based on already persisted evidence, but it cannot deploy, publish, push, create cloud resources, execute tools, resume approvals, or approve baselines.

Profiles can evolve independently from code. Persisted profile snapshots and content hashes make historical qualification decisions explainable even when local YAML files change later.

Manual review is explicit and terminal. It is useful for preview gates and warning-level uncertainty, but it is not a bypass for blocking or critical safety failures.

Future CI/CD, dashboards, red-team suites, local model adapters, or deployment integrations can consume these qualification records, but they must preserve the local evidence chain and must not bypass gateway, policy, approval, trace, evaluation, baseline, or manifest invariants.
