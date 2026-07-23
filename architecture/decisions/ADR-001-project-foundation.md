# ADR-001: Project Foundation

## Status

Accepted

## Context

SentinelForge needs a production-oriented foundation for a local-first AI agent reliability and governance platform. Phase 0 must avoid premature AI integrations while creating enough structure for future testing, tracing, policy enforcement, approval, evaluation, and release workflows.

The foundation must protect local data, avoid cloud dependencies, keep writes inside project-controlled directories, and provide auditable startup behavior.

## Decision

Use a Python `src/` layout with a package named `sentinelforge` and a Typer CLI exposed as `sentinelforge`.

Use YAML configuration loaded from `configs/application.yaml`, validated by Pydantic models, with environment-variable overrides through `pydantic-settings`.

Use `pathlib.Path` based validation for writable paths. Paths are resolved, checked against `..` traversal, constrained to the project root, and prevented from using the project root itself as a writable target.

Use SQLite through Python's standard `sqlite3` module instead of an ORM. Initialize schema idempotently and store migration, metadata, and audit-event foundation tables.

Use Python's standard logging package with console logging and rotating file logging. Keep logging setup idempotent and local.

Do not add AI model integrations, agent execution, external SDKs, Streamlit, FastAPI, SQLAlchemy, Alembic, LangChain, LangGraph, or Ollama clients in Phase 0.

## Alternatives Considered

An ORM such as SQLAlchemy was considered but rejected for Phase 0 to keep storage simple, transparent, and dependency-light.

Alembic was considered but rejected because the initial schema can be initialized idempotently with explicit SQL and a small migration table.

JSON-only configuration was considered but rejected because YAML is easier to read for policy-oriented local configuration. Typed Pydantic validation keeps YAML from becoming unchecked input.

FastAPI and Streamlit were considered but rejected because Phase 0 does not expose a web API or dashboard.

AI SDKs and local model clients were considered but rejected because Phase 0 should not execute or evaluate agents.

## Consequences

The project starts with clear module boundaries and a runnable CLI while avoiding premature abstractions. Future phases can add domain-specific engines without disturbing the configuration, logging, and storage foundations.

SQLite remains explicit and inspectable, but future migrations may need more tooling as schema complexity grows.

Environment-variable overrides support deployment flexibility while keeping private defaults local.

## Security Implications

The project root is enforced as the writable filesystem boundary. Path traversal and writable paths outside the project root are rejected. The application does not implement deletion, unrestricted shell execution, cloud calls, telemetry, or AI model access in Phase 0.

The initial audit table provides a foundation for future traceability, but it is not yet a complete security boundary or compliance system.
