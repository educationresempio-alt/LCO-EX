# LCO Dependency Map

```text
Workflow graph/planning
  -> Scheduler/ReadyQueue
  -> Execution Core/Executor
  -> Verification
  -> Readiness/Finalization
  -> Persistence/Recovery
  -> Memory closure and handoff boundary
```

Repository Intelligence (AST/dependency/query/context) is an adjacent
subsystem. Memory 9.9 consumes its own contracts and exposes an explicit,
currently denied transition boundary to a future Learning Engine. No Chapter
10 implementation dependency is present or authoritative.
