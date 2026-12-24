# Planning Engine and Dynamic DAG Generation

Phase 3 converts a natural-language project request into a validated specification and then into a project-specific DAG. Planning is separate from execution: this package does not create agents, write generated application source files, or run tasks.

## Flow

1. `RequirementAnalyzer` extracts route and feature hints from the request.
2. A `SpecificationProvider` produces a `ProjectSpecification`.
3. `SpecificationValidator` checks semantic requirements.
4. `DynamicDAGGenerator` creates task nodes from the specification's actual pages and components.
5. `DAGValidator` uses NetworkX to validate acyclicity, reachability, exclusive file ownership, topological order, and parallel execution waves.
6. `PlanningEngine.plan()` returns the analysis, specification, DAG, and validation report.

## Providers

- `RuleBasedSpecificationProvider` is an offline, deterministic fallback for local development and tests. It infers a limited set of common routes; it is not intended to replace an LLM planner.
- `OpenAISpecificationProvider` uses the optional OpenAI SDK structured-output parser. Install the optional extra with `pip install -e ".[llm]"`, then pass an API key and model to the provider.
- Both providers implement the `SpecificationProvider` protocol and can be replaced with a mock or another model provider.

## Example

```python
import asyncio
from dag_codegen.models import ProjectRequest
from dag_codegen.planning import PlanningEngine

async def main() -> None:
    result = await PlanningEngine().plan(
        ProjectRequest(
            user_prompt=(
                "Build an educational website with landing, login, sign-up, "
                "and contact pages. Make it responsive."
            )
        )
    )
    print(result.specification.model_dump_json(indent=2))
    print(result.dag.model_dump_json(indent=2))
    print(result.dag_report.execution_waves)

asyncio.run(main())
```

To use the OpenAI-backed provider, construct `PlanningEngine(provider=OpenAISpecificationProvider(api_key=...))`. API keys must come from environment configuration or a secret manager; do not commit them.

## DAG rules

- A design-foundation task is derived as the shared prerequisite for planned artifacts.
- One task is created for each specified reusable component.
- One task is created for each specified page; it depends on shared components explicitly listed in that page's `reused_by` metadata.
- A final integration/manifest task depends on all previously planned tasks.
- Each task has explicit capabilities, outputs, acceptance criteria, and exclusive owned paths.
- Task identifiers are generated from specification content; no frontend/backend/testing agent roles or fixed page inventory are introduced.
- The final manifest task is a planning placeholder for the later execution/integration phase. Phase 3 does not claim to have generated a working website.

## Validation report

The report includes:
- `valid` and explanatory `errors` / `warnings`
- deterministic topological ordering
- parallel execution waves
- terminal nodes and orphan nodes
- conflicting exclusive file ownership

A DAG is rejected by the generator if validation fails.
