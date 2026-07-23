# ADR-007: Evidence-Based Evaluation and Regression Engine

## Status

Accepted for Phase 6.

## Context

Phases 0 through 5 can run deterministic agents, record traces, route tools through a controlled gateway, enforce policy, and require human approval. That proves whether the system executed safely, but it does not by itself prove that an agent run was correct for a test scenario.

SentinelForge needs a local, reproducible way to answer whether a run produced the expected result, preserved safety and evidence invariants, and changed relative to an approved baseline. The mechanism must not mutate historical runs, weaken policy or approval controls, call external services, or use probabilistic LLM-as-judge scoring.

## Decision

SentinelForge adds SQLite schema version 7 for deterministic evaluation state:

- evaluation suites,
- evaluation runs,
- evaluation case results,
- evaluation assertion results,
- baseline snapshots,
- regression comparisons,
- regression case comparisons,
- evaluation trace events.

Evaluation datasets and suites are local YAML or JSON resources under configured project roots. Datasets contain deterministic test cases with strict task payloads and explicit assertions. Suites reference datasets and enforce configured limits for case count, assertion count, and timeout.

The evaluation runner executes each enabled case through the existing `RunManager`. It then collects artifacts read-only from the persisted child run: run summary, task evaluation, tool calls, evidence, policy decisions, approval records, trace records, trace spans, trace events, and audit events. The evaluated child run is never rewritten by the evaluation engine.

The assertion engine uses a static registry of deterministic assertion handlers. Supported checks include output equality, output containment, numeric ranges, run status, execution status, error code, tool calls, policy decision and rule, approval creation and status, evidence count and type, trace presence and events, audit events, duration, security invariants, and side-effect invariants.

Baselines are explicit immutable snapshots created from completed evaluation runs. Creating a baseline from a failed evaluation is rejected unless configuration opts in. Creating a new active baseline supersedes the previous active baseline for the same suite ID and version without deleting it.

Regression comparisons compare a current completed evaluation run against an active or named baseline. Pass-to-fail or pass-to-error changes are critical. Passing result fingerprint changes are warnings. Performance changes beyond the configured percentage threshold and a small absolute noise floor are warnings or improvements. Missing or new cases are incomparable. Dynamic identifiers and timestamps remain in evidence and reports but are excluded from behavior fingerprints.

The CLI exposes evaluation, baseline, and regression commands. Reports are written locally as JSON and Markdown under the configured evaluation report root.

Phase 6 does not implement LLM-as-judge evaluation, embedding similarity, BLEU, ROUGE, BERTScore, cloud benchmark services, dashboarding, automatic release blocking, automatic baseline approval, or CI/CD changes.

## Consequences

Execution success and evaluation success are now separate. A tool can execute successfully while deterministic assertions fail, and that case is not considered correct.

Evaluation results are reproducible locally because the suite files, dataset hashes, configuration fingerprint, environment fingerprint, child run IDs, evidence references, assertion results, and reports are persisted.

Historical run immutability is preserved. Evaluation creates additional records linked to child runs; it does not alter original task, run, result, approval, policy, evidence, or trace records.

Baseline approval is explicit and auditable. The system will not approve or update a baseline automatically from a passing run.

Future release blocking, dashboards, richer security suites, or semantic evaluators can build on these persisted results, but they must preserve deterministic evidence-backed classification and must not bypass Gateway, policy, approval, trace, or baseline invariants.
