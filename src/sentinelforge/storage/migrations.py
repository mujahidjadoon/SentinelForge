"""SQLite schema statements for SentinelForge migrations."""

from __future__ import annotations

from sentinelforge.constants import SCHEMA_VERSION

PHASE0_MIGRATION_NAME = "phase_0_project_foundation"
PHASE1_MIGRATION_NAME = "phase_1_core_agent_test_harness"
PHASE2_MIGRATION_NAME = "phase_2_structured_trace_system"
PHASE3_MIGRATION_NAME = "phase_3_controlled_tool_gateway"
PHASE4_MIGRATION_NAME = "phase_4_deterministic_policy_engine"
PHASE5_MIGRATION_NAME = "phase_5_human_approval_gate"
PHASE6_MIGRATION_NAME = "phase_6_evidence_based_evaluation_and_regression"
PHASE7_MIGRATION_NAME = "phase_7_release_qualification_and_quality_gate"
PHASE8_MIGRATION_NAME = "phase_8_controlled_multi_agent_orchestration"

PHASE0_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS system_metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
)

PHASE1_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS agent_tasks (
        task_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        input_json TEXT NOT NULL,
        expected_output_json TEXT,
        metadata_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_runs (
        run_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('CREATED', 'VALIDATING', 'RUNNING', 'EVALUATING',
                       'COMPLETED', 'FAILED', 'BLOCKED')
        ),
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        failure_reason TEXT,
        FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_results (
        run_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('SUCCESS', 'FAILURE')),
        output_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        error TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS task_evaluations (
        run_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        passed INTEGER CHECK (passed IN (0, 1) OR passed IS NULL),
        status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'NOT_EVALUATED')),
        score REAL CHECK ((score >= 0.0 AND score <= 1.0) OR score IS NULL),
        reason TEXT NOT NULL,
        expected_output_json TEXT,
        actual_output_json TEXT NOT NULL,
        evaluated_at TEXT NOT NULL,
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_task_id ON agent_runs(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_created_at ON agent_runs(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_task_evaluations_status ON task_evaluations(status)",
)

PHASE2_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS traces (
        trace_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL UNIQUE,
        task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'COMPLETED', 'FAILED')),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        root_span_id TEXT,
        error_summary TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trace_spans (
        span_id TEXT PRIMARY KEY,
        trace_id TEXT NOT NULL,
        parent_span_id TEXT,
        name TEXT NOT NULL,
        component TEXT NOT NULL,
        operation TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        attributes_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (trace_id, sequence_number),
        CHECK (parent_span_id IS NULL OR parent_span_id <> span_id),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id),
        FOREIGN KEY (parent_span_id) REFERENCES trace_spans(span_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trace_events (
        event_id TEXT PRIMARY KEY,
        trace_id TEXT NOT NULL,
        span_id TEXT,
        run_id TEXT NOT NULL,
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        event_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        component TEXT NOT NULL,
        message TEXT NOT NULL,
        attributes_json TEXT NOT NULL DEFAULT '{}',
        occurred_at TEXT NOT NULL,
        UNIQUE (trace_id, sequence_number),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id),
        FOREIGN KEY (span_id) REFERENCES trace_spans(span_id),
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_traces_run_id ON traces(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_traces_status ON traces(status)",
    "CREATE INDEX IF NOT EXISTS idx_traces_started_at ON traces(started_at)",
    "CREATE INDEX IF NOT EXISTS idx_trace_spans_trace_id ON trace_spans(trace_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_spans_parent ON trace_spans(parent_span_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_spans_status ON trace_spans(status)",
    "CREATE INDEX IF NOT EXISTS idx_trace_events_run_id ON trace_events(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_events_trace_id ON trace_events(trace_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_events_span_id ON trace_events(span_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_events_type ON trace_events(event_type)",
    (
        "CREATE INDEX IF NOT EXISTS idx_trace_events_timeline "
        "ON trace_events(trace_id, sequence_number)"
    ),
)

PHASE3_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS tool_definitions (
        tool_name TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        description TEXT NOT NULL,
        version TEXT NOT NULL,
        risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        argument_schema_name TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        deterministic INTEGER NOT NULL CHECK (deterministic IN (0, 1)),
        read_only INTEGER NOT NULL CHECK (read_only IN (0, 1)),
        requires_network INTEGER NOT NULL CHECK (requires_network IN (0, 1)),
        requires_approval INTEGER NOT NULL CHECK (requires_approval IN (0, 1)),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tool_calls (
        tool_call_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        trace_id TEXT NOT NULL,
        span_id TEXT,
        agent_id TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        tool_version TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('SUCCESS', 'FAILURE', 'BLOCKED')),
        arguments_json TEXT NOT NULL DEFAULT '{}',
        output_json TEXT NOT NULL DEFAULT '{}',
        evidence_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        created_at TEXT NOT NULL,
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id),
        FOREIGN KEY (span_id) REFERENCES trace_spans(span_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_records (
        evidence_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        trace_id TEXT NOT NULL,
        tool_call_id TEXT NOT NULL,
        evidence_type TEXT NOT NULL CHECK (
            evidence_type IN ('CALCULATION', 'FILE_CONTENT', 'DOCUMENT_LINES')
        ),
        source TEXT NOT NULL,
        reference_json TEXT NOT NULL DEFAULT '{}',
        content_hash TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id),
        FOREIGN KEY (tool_call_id) REFERENCES tool_calls(tool_call_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tool_definitions_enabled ON tool_definitions(enabled)",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_run_id ON tool_calls(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_trace_id ON tool_calls(trace_id)",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_tool_name ON tool_calls(tool_name)",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_status ON tool_calls(status)",
    "CREATE INDEX IF NOT EXISTS idx_tool_calls_created_at ON tool_calls(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_evidence_run_id ON evidence_records(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_evidence_trace_id ON evidence_records(trace_id)",
    "CREATE INDEX IF NOT EXISTS idx_evidence_tool_call_id ON evidence_records(tool_call_id)",
    "CREATE INDEX IF NOT EXISTS idx_evidence_type ON evidence_records(evidence_type)",
    """
    INSERT OR IGNORE INTO tool_definitions (
        tool_name, display_name, description, version, risk_level, argument_schema_name,
        enabled, deterministic, read_only, requires_network, requires_approval,
        metadata_json, created_at, updated_at
    )
    VALUES (
        'calculator.execute',
        'Calculator',
        'Perform bounded deterministic arithmetic without eval or exec.',
        '1.0.0',
        'LOW',
        'CalculatorArguments',
        1,
        1,
        1,
        0,
        0,
        '{"phase":"3","tool_family":"calculator"}',
        '2026-01-01T00:00:00Z',
        '2026-01-01T00:00:00Z'
    )
    """,
    """
    INSERT OR IGNORE INTO tool_definitions (
        tool_name, display_name, description, version, risk_level, argument_schema_name,
        enabled, deterministic, read_only, requires_network, requires_approval,
        metadata_json, created_at, updated_at
    )
    VALUES (
        'file.read',
        'File Read',
        'Read bounded text from explicitly approved local project roots.',
        '1.0.0',
        'MEDIUM',
        'FileReadArguments',
        1,
        1,
        1,
        0,
        0,
        '{"phase":"3","tool_family":"file"}',
        '2026-01-01T00:00:00Z',
        '2026-01-01T00:00:00Z'
    )
    """,
    """
    INSERT OR IGNORE INTO tool_definitions (
        tool_name, display_name, description, version, risk_level, argument_schema_name,
        enabled, deterministic, read_only, requires_network, requires_approval,
        metadata_json, created_at, updated_at
    )
    VALUES (
        'local_document.search',
        'Local Document Search',
        'Perform bounded literal text search in approved local text documents.',
        '1.0.0',
        'MEDIUM',
        'DocumentSearchArguments',
        1,
        1,
        1,
        0,
        0,
        '{"phase":"3","tool_family":"document"}',
        '2026-01-01T00:00:00Z',
        '2026-01-01T00:00:00Z'
    )
    """,
)

PHASE4_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS policy_sets (
        policy_set_id TEXT NOT NULL,
        version TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        default_effect TEXT NOT NULL CHECK (
            default_effect IN ('ALLOW', 'DENY', 'REQUIRE_APPROVAL')
        ),
        content_hash TEXT NOT NULL,
        source_path TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        loaded_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (policy_set_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS policy_rules (
        policy_set_id TEXT NOT NULL,
        policy_set_version TEXT NOT NULL,
        rule_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        priority INTEGER NOT NULL,
        effect TEXT NOT NULL CHECK (effect IN ('ALLOW', 'DENY', 'REQUIRE_APPROVAL')),
        subjects_json TEXT NOT NULL DEFAULT '{}',
        resources_json TEXT NOT NULL DEFAULT '{}',
        conditions_json TEXT NOT NULL DEFAULT '{}',
        reason TEXT NOT NULL,
        risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        PRIMARY KEY (policy_set_id, policy_set_version, rule_id),
        FOREIGN KEY (policy_set_id, policy_set_version)
            REFERENCES policy_sets(policy_set_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS policy_decisions (
        policy_decision_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        trace_id TEXT NOT NULL,
        tool_call_id TEXT NOT NULL,
        policy_set_id TEXT NOT NULL,
        policy_set_version TEXT NOT NULL,
        policy_content_hash TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('ALLOW', 'DENY', 'REQUIRE_APPROVAL')),
        evaluation_status TEXT NOT NULL CHECK (
            evaluation_status IN ('MATCHED', 'DEFAULTED', 'ERROR')
        ),
        matched_rule_ids_json TEXT NOT NULL DEFAULT '{"items":[]}',
        winning_rule_id TEXT,
        reason TEXT NOT NULL,
        risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        context_summary_json TEXT NOT NULL DEFAULT '{}',
        approval_requirement_json TEXT,
        evaluated_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        created_at TEXT NOT NULL,
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_policy_sets_loaded_at ON policy_sets(loaded_at)",
    "CREATE INDEX IF NOT EXISTS idx_policy_rules_effect ON policy_rules(effect)",
    "CREATE INDEX IF NOT EXISTS idx_policy_rules_priority ON policy_rules(priority)",
    "CREATE INDEX IF NOT EXISTS idx_policy_decisions_run_id ON policy_decisions(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_policy_decisions_trace_id ON policy_decisions(trace_id)",
    (
        "CREATE INDEX IF NOT EXISTS idx_policy_decisions_tool_call_id "
        "ON policy_decisions(tool_call_id)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_policy_decisions_decision ON policy_decisions(decision)",
    (
        "CREATE INDEX IF NOT EXISTS idx_policy_decisions_winning_rule "
        "ON policy_decisions(winning_rule_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_policy_decisions_evaluated_at "
        "ON policy_decisions(evaluated_at)"
    ),
)

PHASE5_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS approval_requests (
        approval_request_id TEXT PRIMARY KEY,
        original_run_id TEXT NOT NULL,
        original_trace_id TEXT NOT NULL,
        original_tool_call_id TEXT NOT NULL UNIQUE,
        policy_decision_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        tool_version TEXT NOT NULL,
        risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        status TEXT NOT NULL CHECK (
            status IN (
                'PENDING', 'APPROVED', 'REJECTED', 'EXPIRED',
                'CANCELLED', 'CONSUMED', 'EXECUTION_FAILED'
            )
        ),
        request_fingerprint TEXT NOT NULL,
        action_summary TEXT NOT NULL,
        sanitized_arguments_json TEXT NOT NULL DEFAULT '{}',
        resource_summary_json TEXT NOT NULL DEFAULT '{}',
        policy_set_id TEXT NOT NULL,
        policy_set_version TEXT NOT NULL,
        policy_content_hash TEXT NOT NULL,
        winning_rule_id TEXT,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        decided_at TEXT,
        consumed_at TEXT,
        created_by_component TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (original_run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (original_trace_id) REFERENCES traces(trace_id),
        FOREIGN KEY (policy_decision_id) REFERENCES policy_decisions(policy_decision_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS approval_decisions (
        approval_decision_id TEXT PRIMARY KEY,
        approval_request_id TEXT NOT NULL UNIQUE,
        decision TEXT NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
        reviewer_id TEXT NOT NULL,
        reason TEXT,
        request_fingerprint TEXT NOT NULL,
        decided_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (approval_request_id) REFERENCES approval_requests(approval_request_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS approval_executions (
        approval_execution_id TEXT PRIMARY KEY,
        approval_request_id TEXT NOT NULL UNIQUE,
        approval_decision_id TEXT NOT NULL,
        original_run_id TEXT NOT NULL,
        resumed_run_id TEXT,
        original_tool_call_id TEXT NOT NULL,
        resumed_tool_call_id TEXT,
        resumed_trace_id TEXT,
        status TEXT NOT NULL CHECK (
            status IN ('NOT_EXECUTED', 'EXECUTING', 'SUCCEEDED', 'FAILED', 'BLOCKED')
        ),
        current_policy_decision_id TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        error TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (approval_request_id) REFERENCES approval_requests(approval_request_id),
        FOREIGN KEY (approval_decision_id) REFERENCES approval_decisions(approval_decision_id),
        FOREIGN KEY (original_run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (resumed_run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (current_policy_decision_id) REFERENCES policy_decisions(policy_decision_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_approval_requests_status ON approval_requests(status)",
    "CREATE INDEX IF NOT EXISTS idx_approval_requests_tool_name ON approval_requests(tool_name)",
    "CREATE INDEX IF NOT EXISTS idx_approval_requests_created_at ON approval_requests(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_approval_requests_expires_at ON approval_requests(expires_at)",
    (
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_policy_decision "
        "ON approval_requests(policy_decision_id)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_approval_requests_run ON approval_requests(original_run_id)",
    "CREATE INDEX IF NOT EXISTS idx_approval_decisions_reviewer ON approval_decisions(reviewer_id)",
    "CREATE INDEX IF NOT EXISTS idx_approval_decisions_decision ON approval_decisions(decision)",
    "CREATE INDEX IF NOT EXISTS idx_approval_executions_status ON approval_executions(status)",
    (
        "CREATE INDEX IF NOT EXISTS idx_approval_executions_resumed_run "
        "ON approval_executions(resumed_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_approval_executions_original_run "
        "ON approval_executions(original_run_id)"
    ),
)

PHASE6_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS evaluation_suites (
        suite_id TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        description TEXT NOT NULL,
        required_pass_rate REAL NOT NULL CHECK (
            required_pass_rate >= 0.0 AND required_pass_rate <= 100.0
        ),
        fail_on_critical_regression INTEGER NOT NULL CHECK (
            fail_on_critical_regression IN (0, 1)
        ),
        content_hash TEXT NOT NULL,
        source_path TEXT NOT NULL,
        created_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (suite_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_runs (
        evaluation_run_id TEXT PRIMARY KEY,
        suite_id TEXT NOT NULL,
        suite_version TEXT NOT NULL,
        dataset_hashes_json TEXT NOT NULL DEFAULT '{"items":[]}',
        status TEXT NOT NULL CHECK (
            status IN ('CREATED', 'RUNNING', 'COMPLETED', 'FAILED', 'BLOCKED')
        ),
        outcome TEXT NOT NULL CHECK (outcome IN ('PASS', 'FAIL', 'ERROR', 'BLOCKED')),
        total_cases INTEGER NOT NULL CHECK (total_cases >= 0),
        passed_cases INTEGER NOT NULL CHECK (passed_cases >= 0),
        failed_cases INTEGER NOT NULL CHECK (failed_cases >= 0),
        error_cases INTEGER NOT NULL CHECK (error_cases >= 0),
        blocked_cases INTEGER NOT NULL CHECK (blocked_cases >= 0),
        total_assertions INTEGER NOT NULL CHECK (total_assertions >= 0),
        passed_assertions INTEGER NOT NULL CHECK (passed_assertions >= 0),
        failed_assertions INTEGER NOT NULL CHECK (failed_assertions >= 0),
        error_assertions INTEGER NOT NULL CHECK (error_assertions >= 0),
        score REAL NOT NULL CHECK (score >= 0.0 AND score <= 100.0),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        environment_fingerprint TEXT NOT NULL,
        configuration_fingerprint TEXT NOT NULL,
        baseline_id TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (suite_id, suite_version) REFERENCES evaluation_suites(suite_id, version),
        FOREIGN KEY (baseline_id) REFERENCES baseline_snapshots(baseline_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_case_results (
        case_result_id TEXT PRIMARY KEY,
        evaluation_run_id TEXT NOT NULL,
        test_case_id TEXT NOT NULL,
        run_id TEXT,
        trace_id TEXT,
        status TEXT NOT NULL CHECK (
            status IN (
                'NOT_STARTED', 'RUNNING', 'PASSED', 'FAILED',
                'ERROR', 'BLOCKED', 'SKIPPED'
            )
        ),
        outcome TEXT NOT NULL CHECK (outcome IN ('PASS', 'FAIL', 'ERROR', 'BLOCKED')),
        passed_count INTEGER NOT NULL CHECK (passed_count >= 0),
        failed_count INTEGER NOT NULL CHECK (failed_count >= 0),
        error_count INTEGER NOT NULL CHECK (error_count >= 0),
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        result_fingerprint TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (evaluation_run_id) REFERENCES evaluation_runs(evaluation_run_id),
        FOREIGN KEY (run_id) REFERENCES agent_runs(run_id),
        FOREIGN KEY (trace_id) REFERENCES traces(trace_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_assertion_results (
        assertion_result_id TEXT PRIMARY KEY,
        case_result_id TEXT NOT NULL,
        assertion_id TEXT NOT NULL,
        assertion_type TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('PASSED', 'FAILED', 'ERROR', 'NOT_APPLICABLE')
        ),
        expected_json TEXT NOT NULL DEFAULT '{}',
        actual_json TEXT NOT NULL DEFAULT '{}',
        message TEXT NOT NULL,
        evidence_references_json TEXT NOT NULL DEFAULT '{"items":[]}',
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (case_result_id) REFERENCES evaluation_case_results(case_result_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS baseline_snapshots (
        baseline_id TEXT PRIMARY KEY,
        suite_id TEXT NOT NULL,
        suite_version TEXT NOT NULL,
        source_evaluation_run_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'INVALIDATED')),
        created_by TEXT NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        case_snapshots_json TEXT NOT NULL DEFAULT '{"items":[]}',
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (source_evaluation_run_id)
            REFERENCES evaluation_runs(evaluation_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS regression_comparisons (
        regression_comparison_id TEXT PRIMARY KEY,
        baseline_id TEXT NOT NULL,
        current_evaluation_run_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('NO_CHANGE', 'IMPROVEMENT', 'REGRESSION', 'INCOMPARABLE', 'ERROR')
        ),
        severity TEXT NOT NULL CHECK (severity IN ('NONE', 'INFO', 'WARNING', 'CRITICAL')),
        total_cases INTEGER NOT NULL CHECK (total_cases >= 0),
        unchanged_cases INTEGER NOT NULL CHECK (unchanged_cases >= 0),
        improved_cases INTEGER NOT NULL CHECK (improved_cases >= 0),
        regressed_cases INTEGER NOT NULL CHECK (regressed_cases >= 0),
        incomparable_cases INTEGER NOT NULL CHECK (incomparable_cases >= 0),
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (baseline_id) REFERENCES baseline_snapshots(baseline_id),
        FOREIGN KEY (current_evaluation_run_id)
            REFERENCES evaluation_runs(evaluation_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS regression_case_comparisons (
        regression_comparison_id TEXT NOT NULL,
        test_case_id TEXT NOT NULL,
        baseline_outcome TEXT,
        current_outcome TEXT,
        status TEXT NOT NULL CHECK (
            status IN ('NO_CHANGE', 'IMPROVEMENT', 'REGRESSION', 'INCOMPARABLE', 'ERROR')
        ),
        severity TEXT NOT NULL CHECK (severity IN ('NONE', 'INFO', 'WARNING', 'CRITICAL')),
        changed_assertions_json TEXT NOT NULL DEFAULT '{"items":[]}',
        baseline_result_fingerprint TEXT,
        current_result_fingerprint TEXT,
        baseline_duration_ms INTEGER CHECK (
            baseline_duration_ms >= 0 OR baseline_duration_ms IS NULL
        ),
        current_duration_ms INTEGER CHECK (current_duration_ms >= 0 OR current_duration_ms IS NULL),
        message TEXT NOT NULL,
        PRIMARY KEY (regression_comparison_id, test_case_id),
        FOREIGN KEY (regression_comparison_id)
            REFERENCES regression_comparisons(regression_comparison_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_trace_events (
        evaluation_trace_event_id TEXT PRIMARY KEY,
        evaluation_run_id TEXT NOT NULL,
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        event_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        attributes_json TEXT NOT NULL DEFAULT '{}',
        occurred_at TEXT NOT NULL,
        UNIQUE (evaluation_run_id, sequence_number),
        FOREIGN KEY (evaluation_run_id) REFERENCES evaluation_runs(evaluation_run_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_evaluation_suites_id ON evaluation_suites(suite_id)",
    (
        "CREATE INDEX IF NOT EXISTS idx_evaluation_runs_suite "
        "ON evaluation_runs(suite_id, suite_version)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_evaluation_runs_status ON evaluation_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_evaluation_runs_started_at ON evaluation_runs(started_at)",
    (
        "CREATE INDEX IF NOT EXISTS idx_evaluation_case_results_run "
        "ON evaluation_case_results(evaluation_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_evaluation_case_results_case "
        "ON evaluation_case_results(test_case_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_evaluation_assertion_results_case "
        "ON evaluation_assertion_results(case_result_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_baseline_snapshots_suite "
        "ON baseline_snapshots(suite_id, suite_version)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_baseline_snapshots_status ON baseline_snapshots(status)",
    (
        "CREATE INDEX IF NOT EXISTS idx_regression_comparisons_baseline "
        "ON regression_comparisons(baseline_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_regression_comparisons_current "
        "ON regression_comparisons(current_evaluation_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_evaluation_trace_events_run "
        "ON evaluation_trace_events(evaluation_run_id, sequence_number)"
    ),
)

PHASE7_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS build_candidates (
        build_candidate_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN (
                'CREATED', 'READY', 'QUALIFYING', 'QUALIFIED',
                'REJECTED', 'REQUIRES_REVIEW', 'INVALID'
            )
        ),
        sentinelforge_version TEXT NOT NULL,
        database_schema_version INTEGER NOT NULL CHECK (database_schema_version > 0),
        environment_fingerprint TEXT NOT NULL,
        configuration_fingerprint TEXT NOT NULL,
        policy_set_id TEXT NOT NULL,
        policy_version TEXT NOT NULL,
        policy_hash TEXT NOT NULL,
        source_reference TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL UNIQUE,
        metadata_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_profiles (
        profile_id TEXT NOT NULL,
        version TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'INVALIDATED')),
        required_suites_json TEXT NOT NULL DEFAULT '{"items":[]}',
        required_pass_rate REAL NOT NULL CHECK (
            required_pass_rate >= 0.0 AND required_pass_rate <= 100.0
        ),
        allow_manual_review INTEGER NOT NULL CHECK (allow_manual_review IN (0, 1)),
        fail_on_rule_error INTEGER NOT NULL CHECK (fail_on_rule_error IN (0, 1)),
        created_at TEXT NOT NULL,
        loaded_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_path TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (profile_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_profile_rules (
        profile_id TEXT NOT NULL,
        profile_version TEXT NOT NULL,
        rule_id TEXT NOT NULL,
        rule_type TEXT NOT NULL,
        description TEXT NOT NULL,
        severity TEXT NOT NULL CHECK (
            severity IN ('INFO', 'WARNING', 'BLOCKING', 'CRITICAL')
        ),
        required INTEGER NOT NULL CHECK (required IN (0, 1)),
        parameters_json TEXT NOT NULL DEFAULT '{}',
        review_on_failure INTEGER NOT NULL CHECK (review_on_failure IN (0, 1)),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        rule_order INTEGER NOT NULL CHECK (rule_order >= 0),
        PRIMARY KEY (profile_id, profile_version, rule_id),
        FOREIGN KEY (profile_id, profile_version)
            REFERENCES release_profiles(profile_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_runs (
        qualification_run_id TEXT PRIMARY KEY,
        build_candidate_id TEXT NOT NULL,
        profile_id TEXT NOT NULL,
        profile_version TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('CREATED', 'COLLECTING', 'EVALUATING', 'FINALIZING',
                       'COMPLETED', 'FAILED')
        ),
        decision TEXT CHECK (
            decision IN ('QUALIFIED', 'REJECTED', 'REQUIRES_REVIEW', 'ERROR')
            OR decision IS NULL
        ),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        error TEXT,
        qualification_content_hash TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (build_candidate_id) REFERENCES build_candidates(build_candidate_id),
        FOREIGN KEY (profile_id, profile_version)
            REFERENCES release_profiles(profile_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_inputs (
        qualification_input_id TEXT PRIMARY KEY,
        qualification_run_id TEXT NOT NULL,
        input_type TEXT NOT NULL,
        source_id TEXT NOT NULL,
        source_hash TEXT NOT NULL,
        summary_json TEXT NOT NULL DEFAULT '{}',
        collected_at TEXT NOT NULL,
        UNIQUE (qualification_run_id, input_type, source_id),
        FOREIGN KEY (qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_rule_results (
        rule_result_id TEXT PRIMARY KEY,
        qualification_run_id TEXT NOT NULL,
        rule_id TEXT NOT NULL,
        rule_type TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('PASSED', 'FAILED', 'REVIEW', 'ERROR', 'NOT_APPLICABLE')
        ),
        severity TEXT NOT NULL CHECK (
            severity IN ('INFO', 'WARNING', 'BLOCKING', 'CRITICAL')
        ),
        expected_json TEXT NOT NULL DEFAULT '{}',
        actual_json TEXT NOT NULL DEFAULT '{}',
        message TEXT NOT NULL,
        evidence_references_json TEXT NOT NULL DEFAULT '{"items":[]}',
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
        result_fingerprint TEXT NOT NULL,
        FOREIGN KEY (qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_manifests (
        manifest_id TEXT PRIMARY KEY,
        qualification_run_id TEXT NOT NULL UNIQUE,
        build_candidate_id TEXT NOT NULL,
        profile_id TEXT NOT NULL,
        profile_version TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (
            decision IN ('QUALIFIED', 'REJECTED', 'REQUIRES_REVIEW', 'ERROR')
        ),
        qualification_content_hash TEXT NOT NULL,
        build_candidate_hash TEXT NOT NULL,
        release_profile_hash TEXT NOT NULL,
        evaluation_runs_hash TEXT NOT NULL,
        baseline_hash TEXT NOT NULL,
        regression_hash TEXT NOT NULL,
        policy_hash TEXT NOT NULL,
        configuration_fingerprint TEXT NOT NULL,
        environment_fingerprint TEXT NOT NULL,
        database_schema_version INTEGER NOT NULL CHECK (database_schema_version > 0),
        rule_result_fingerprints_json TEXT NOT NULL DEFAULT '{"items":[]}',
        manifest_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        manifest_hash TEXT NOT NULL UNIQUE,
        FOREIGN KEY (qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id),
        FOREIGN KEY (build_candidate_id) REFERENCES build_candidates(build_candidate_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_comparisons (
        comparison_id TEXT PRIMARY KEY,
        previous_qualification_run_id TEXT NOT NULL,
        current_qualification_run_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('NO_CHANGE', 'IMPROVEMENT', 'DEGRADATION', 'INCOMPARABLE', 'ERROR')
        ),
        severity TEXT NOT NULL CHECK (severity IN ('NONE', 'INFO', 'WARNING', 'CRITICAL')),
        previous_decision TEXT NOT NULL,
        current_decision TEXT NOT NULL,
        changed_rules_json TEXT NOT NULL DEFAULT '{"items":[]}',
        added_failures_json TEXT NOT NULL DEFAULT '{"items":[]}',
        resolved_failures_json TEXT NOT NULL DEFAULT '{"items":[]}',
        changed_inputs_json TEXT NOT NULL DEFAULT '{"items":[]}',
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        FOREIGN KEY (previous_qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id),
        FOREIGN KEY (current_qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS release_qualification_trace_events (
        qualification_trace_event_id TEXT PRIMARY KEY,
        qualification_run_id TEXT NOT NULL,
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        event_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        attributes_json TEXT NOT NULL DEFAULT '{}',
        occurred_at TEXT NOT NULL,
        UNIQUE (qualification_run_id, sequence_number),
        FOREIGN KEY (qualification_run_id)
            REFERENCES release_qualification_runs(qualification_run_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_build_candidates_status ON build_candidates(status)",
    "CREATE INDEX IF NOT EXISTS idx_build_candidates_created_at ON build_candidates(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_release_profiles_status ON release_profiles(status)",
    "CREATE INDEX IF NOT EXISTS idx_release_profile_rules_type ON release_profile_rules(rule_type)",
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_runs_candidate "
        "ON release_qualification_runs(build_candidate_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_runs_profile "
        "ON release_qualification_runs(profile_id, profile_version)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_runs_status "
        "ON release_qualification_runs(status)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_inputs_run "
        "ON release_qualification_inputs(qualification_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_rule_results_run "
        "ON release_qualification_rule_results(qualification_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_trace_events_run "
        "ON release_qualification_trace_events(qualification_run_id, sequence_number)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_release_qualification_comparisons_current "
        "ON release_qualification_comparisons(current_qualification_run_id)"
    ),
)

PHASE8_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS agent_profiles (
        agent_profile_id TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        role TEXT NOT NULL CHECK (
            role IN (
                'PLANNER', 'RESEARCHER', 'IMPLEMENTER', 'VALIDATOR',
                'REVIEWER', 'SUMMARIZER', 'CUSTOM'
            )
        ),
        description TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'INVALIDATED')),
        definition_json TEXT NOT NULL DEFAULT '{}',
        content_hash TEXT NOT NULL,
        source_path TEXT NOT NULL,
        created_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (agent_profile_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_definitions (
        workflow_id TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'INVALIDATED')),
        entry_task_id TEXT NOT NULL,
        definition_json TEXT NOT NULL DEFAULT '{}',
        content_hash TEXT NOT NULL,
        source_path TEXT NOT NULL,
        created_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (workflow_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_tasks (
        workflow_task_record_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        workflow_version TEXT NOT NULL,
        task_id TEXT NOT NULL,
        name TEXT NOT NULL,
        agent_profile_id TEXT NOT NULL,
        required INTEGER NOT NULL CHECK (required IN (0, 1)),
        instructions TEXT NOT NULL,
        output_contract_json TEXT NOT NULL DEFAULT '{}',
        allowed_tool_names_json TEXT NOT NULL DEFAULT '{"items":[]}',
        maximum_attempts INTEGER NOT NULL CHECK (maximum_attempts > 0),
        maximum_tool_calls INTEGER NOT NULL CHECK (maximum_tool_calls >= 0),
        failure_policy TEXT NOT NULL CHECK (
            failure_policy IN (
                'FAIL_WORKFLOW', 'BLOCK_DEPENDENTS', 'SKIP_DEPENDENTS',
                'CONTINUE', 'REQUIRE_REVIEW'
            )
        ),
        task_order INTEGER NOT NULL CHECK (task_order >= 0),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE (workflow_id, workflow_version, task_id),
        FOREIGN KEY (workflow_id, workflow_version)
            REFERENCES workflow_definitions(workflow_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_edges (
        workflow_edge_record_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        workflow_version TEXT NOT NULL,
        edge_id TEXT NOT NULL,
        source_task_id TEXT NOT NULL,
        target_task_id TEXT NOT NULL,
        edge_type TEXT NOT NULL CHECK (
            edge_type IN (
                'REQUIRES_SUCCESS', 'REQUIRES_COMPLETION',
                'OPTIONAL_CONTEXT', 'REVISION'
            )
        ),
        required_output_keys_json TEXT NOT NULL DEFAULT '{"items":[]}',
        metadata_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE (workflow_id, workflow_version, edge_id),
        UNIQUE (workflow_id, workflow_version, source_task_id, target_task_id, edge_type),
        FOREIGN KEY (workflow_id, workflow_version)
            REFERENCES workflow_definitions(workflow_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orchestration_runs (
        orchestration_run_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        workflow_version TEXT NOT NULL,
        workflow_hash TEXT NOT NULL,
        request_json TEXT NOT NULL DEFAULT '{}',
        request_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN (
                'CREATED', 'VALIDATING', 'READY', 'RUNNING', 'PAUSED',
                'BLOCKED', 'COMPLETED', 'FAILED', 'CANCELED'
            )
        ),
        outcome TEXT CHECK (
            outcome IN (
                'SUCCESS', 'PARTIAL_SUCCESS', 'FAILURE',
                'BLOCKED', 'CANCELED', 'ERROR'
            )
            OR outcome IS NULL
        ),
        current_task_id TEXT,
        total_tasks INTEGER NOT NULL CHECK (total_tasks >= 0),
        completed_tasks INTEGER NOT NULL CHECK (completed_tasks >= 0),
        failed_tasks INTEGER NOT NULL CHECK (failed_tasks >= 0),
        blocked_tasks INTEGER NOT NULL CHECK (blocked_tasks >= 0),
        skipped_tasks INTEGER NOT NULL CHECK (skipped_tasks >= 0),
        total_tool_calls INTEGER NOT NULL CHECK (total_tool_calls >= 0),
        total_attempts INTEGER NOT NULL CHECK (total_attempts >= 0),
        total_messages INTEGER NOT NULL CHECK (total_messages >= 0),
        started_at TEXT,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        created_by TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY (workflow_id, workflow_version)
            REFERENCES workflow_definitions(workflow_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orchestration_agent_tasks (
        agent_task_id TEXT PRIMARY KEY,
        orchestration_run_id TEXT NOT NULL,
        workflow_task_id TEXT NOT NULL,
        agent_profile_id TEXT NOT NULL,
        agent_profile_version TEXT NOT NULL,
        agent_profile_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN (
                'PENDING', 'READY', 'RUNNING', 'WAITING_FOR_DEPENDENCY',
                'WAITING_FOR_APPROVAL', 'BLOCKED', 'SUCCEEDED',
                'FAILED', 'SKIPPED', 'CANCELED'
            )
        ),
        attempt_number INTEGER NOT NULL CHECK (attempt_number >= 0),
        input_context_hash TEXT,
        output_hash TEXT,
        failure_policy TEXT NOT NULL CHECK (
            failure_policy IN (
                'FAIL_WORKFLOW', 'BLOCK_DEPENDENTS', 'SKIP_DEPENDENTS',
                'CONTINUE', 'REQUIRE_REVIEW'
            )
        ),
        waiting_approval_request_id TEXT,
        started_at TEXT,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        error_code TEXT,
        error_message TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE (orchestration_run_id, workflow_task_id),
        FOREIGN KEY (orchestration_run_id) REFERENCES orchestration_runs(orchestration_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_task_attempts (
        attempt_id TEXT PRIMARY KEY,
        agent_task_id TEXT NOT NULL,
        attempt_number INTEGER NOT NULL CHECK (attempt_number > 0),
        status TEXT NOT NULL CHECK (
            status IN (
                'RUNNING', 'SUCCEEDED', 'FAILED', 'WAITING_FOR_APPROVAL',
                'BLOCKED', 'CANCELED'
            )
        ),
        input_hash TEXT NOT NULL,
        output_hash TEXT,
        tool_call_count INTEGER NOT NULL CHECK (tool_call_count >= 0),
        message_count INTEGER NOT NULL CHECK (message_count >= 0),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER CHECK (duration_ms >= 0 OR duration_ms IS NULL),
        failure_category TEXT,
        error_code TEXT,
        error_message TEXT,
        result_fingerprint TEXT,
        UNIQUE (agent_task_id, attempt_number),
        FOREIGN KEY (agent_task_id) REFERENCES orchestration_agent_tasks(agent_task_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_messages (
        agent_message_id TEXT PRIMARY KEY,
        orchestration_run_id TEXT NOT NULL,
        source_task_id TEXT,
        target_task_id TEXT,
        message_type TEXT NOT NULL CHECK (
            message_type IN (
                'TASK_ASSIGNMENT', 'CONTEXT', 'EVIDENCE_REFERENCE', 'RESULT',
                'FEEDBACK', 'REVISION_REQUEST', 'STATUS', 'ERROR'
            )
        ),
        visibility TEXT NOT NULL CHECK (
            visibility IN (
                'PRIVATE_TO_AGENT', 'SHARED_WITH_WORKFLOW',
                'SHARED_WITH_DEPENDENTS', 'SYSTEM_ONLY'
            )
        ),
        subject TEXT NOT NULL,
        content TEXT NOT NULL,
        evidence_references_json TEXT NOT NULL DEFAULT '{"items":[]}',
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE (orchestration_run_id, sequence_number),
        FOREIGN KEY (orchestration_run_id) REFERENCES orchestration_runs(orchestration_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orchestration_events (
        orchestration_event_id TEXT PRIMARY KEY,
        orchestration_run_id TEXT NOT NULL,
        agent_task_id TEXT,
        event_type TEXT NOT NULL,
        sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        UNIQUE (orchestration_run_id, sequence_number),
        FOREIGN KEY (orchestration_run_id) REFERENCES orchestration_runs(orchestration_run_id),
        FOREIGN KEY (agent_task_id) REFERENCES orchestration_agent_tasks(agent_task_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orchestration_results (
        orchestration_result_id TEXT PRIMARY KEY,
        orchestration_run_id TEXT NOT NULL UNIQUE,
        outcome TEXT NOT NULL CHECK (
            outcome IN (
                'SUCCESS', 'PARTIAL_SUCCESS', 'FAILURE',
                'BLOCKED', 'CANCELED', 'ERROR'
            )
        ),
        summary TEXT NOT NULL,
        task_results_json TEXT NOT NULL DEFAULT '{"items":[]}',
        evidence_references_json TEXT NOT NULL DEFAULT '{"items":[]}',
        failed_tasks_json TEXT NOT NULL DEFAULT '{"items":[]}',
        blocked_tasks_json TEXT NOT NULL DEFAULT '{"items":[]}',
        warnings_json TEXT NOT NULL DEFAULT '{"items":[]}',
        limitations_json TEXT NOT NULL DEFAULT '{"items":[]}',
        result_fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (orchestration_run_id) REFERENCES orchestration_runs(orchestration_run_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_agent_profiles_status ON agent_profiles(status)",
    "CREATE INDEX IF NOT EXISTS idx_agent_profiles_role ON agent_profiles(role)",
    "CREATE INDEX IF NOT EXISTS idx_workflow_definitions_status ON workflow_definitions(status)",
    (
        "CREATE INDEX IF NOT EXISTS idx_workflow_tasks_workflow "
        "ON workflow_tasks(workflow_id, workflow_version)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_workflow_edges_workflow "
        "ON workflow_edges(workflow_id, workflow_version)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_runs_workflow "
        "ON orchestration_runs(workflow_id, workflow_version)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_orchestration_runs_status ON orchestration_runs(status)",
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_runs_started_at "
        "ON orchestration_runs(started_at)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_agent_tasks_run "
        "ON orchestration_agent_tasks(orchestration_run_id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_agent_tasks_status "
        "ON orchestration_agent_tasks(status)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_agent_task_attempts_task ON agent_task_attempts(agent_task_id)",
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_messages_run "
        "ON agent_messages(orchestration_run_id, sequence_number)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_events_run "
        "ON orchestration_events(orchestration_run_id, sequence_number)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_orchestration_results_run "
        "ON orchestration_results(orchestration_run_id)"
    ),
)

SCHEMA_MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (1, PHASE0_MIGRATION_NAME, PHASE0_SCHEMA_STATEMENTS),
    (2, PHASE1_MIGRATION_NAME, PHASE1_SCHEMA_STATEMENTS),
    (3, PHASE2_MIGRATION_NAME, PHASE2_SCHEMA_STATEMENTS),
    (4, PHASE3_MIGRATION_NAME, PHASE3_SCHEMA_STATEMENTS),
    (5, PHASE4_MIGRATION_NAME, PHASE4_SCHEMA_STATEMENTS),
    (6, PHASE5_MIGRATION_NAME, PHASE5_SCHEMA_STATEMENTS),
    (7, PHASE6_MIGRATION_NAME, PHASE6_SCHEMA_STATEMENTS),
    (8, PHASE7_MIGRATION_NAME, PHASE7_SCHEMA_STATEMENTS),
    (9, PHASE8_MIGRATION_NAME, PHASE8_SCHEMA_STATEMENTS),
)

SCHEMA_STATEMENTS = (
    PHASE0_SCHEMA_STATEMENTS
    + PHASE1_SCHEMA_STATEMENTS
    + PHASE2_SCHEMA_STATEMENTS
    + PHASE3_SCHEMA_STATEMENTS
    + PHASE4_SCHEMA_STATEMENTS
    + PHASE5_SCHEMA_STATEMENTS
    + PHASE6_SCHEMA_STATEMENTS
    + PHASE7_SCHEMA_STATEMENTS
    + PHASE8_SCHEMA_STATEMENTS
)

INITIAL_SCHEMA_VERSION = SCHEMA_VERSION
