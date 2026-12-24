# Dynamic DAG-Based Multi-Agent Code Generation System

A Python platform that converts natural-language website requests into validated project specifications, dynamic Directed Acyclic Graphs (DAGs), and dynamically instantiated task-specific agents — with **no predefined sub-agent roles** and **no hardcoded project DAGs**.

> Status: **Phase 6 (Workspace and Artifact Integration)** implemented on the phase-6 branch. See `docs/planning-engine.md`, `docs/dynamic-agent-factory.md`, `docs/execution-engine.md`, and `docs/workspace-and-artifacts.md` for architecture and usage.

## Current capabilities

- Dynamic specification and DAG planning.
- Runtime-generated task-specific agent configurations.
- Bounded dependency-aware asynchronous task execution.
- Isolated per-project workspaces with path traversal and symlink escape checks.
- Ownership-aware artifact commits, SHA-256 content snapshots, and version metadata.
- Optional artifact persistence directly from the execution engine through an injected artifact sink.

Phase 6 does not yet execute real filesystem tools from inside the LLM agent, assemble a complete Next.js application automatically, or run build/browser validation. Those are subsequent integration and validation steps.
