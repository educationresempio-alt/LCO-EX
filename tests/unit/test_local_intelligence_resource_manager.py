from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.local_intelligence import (
    AcceptanceContract,
    ActiveResourceContext,
    AuthorizedComputeNode,
    AuthorizedNodeRegistry,
    BenchmarkCase,
    DeepLocalOrchestrator,
    DeepRunState,
    GPUProfile,
    GovernedParallelExecutor,
    HardwareProfile,
    IntelligenceTask,
    IntelligenceQueueRunner,
    LocalIntelligenceResourceManager,
    LocalModelBenchmark,
    LocalModelProfile,
    LocalModelRouter,
    LocalTaskKind,
    ModelRoutingDecision,
    ModelScore,
    OllamaRuntimeOptions,
    OperationalProfile,
    PersistentIntelligenceTaskQueue,
    QueueTaskState,
    ResourceManagerConfig,
    TaskResourceDemand,
    select_operational_profile,
)
from lco.runtime import CodeWorkspaceWorker


def hardware(*, models: tuple[LocalModelProfile, ...] | None = None) -> HardwareProfile:
    return HardwareProfile(
        "lco.hardware-profile.v1",
        "2026-07-30T00:00:00+00:00",
        "Windows",
        "CPU",
        4,
        8,
        10.0,
        24 * 1024**3,
        12 * 1024**3,
        50.0,
        500 * 1024**3,
        250 * 1024**3,
        gpus=(
            GPUProfile(
                "RTX",
                "1",
                True,
                8 * 1024**3,
                6 * 1024**3,
                2 * 1024**3,
                20.0,
                55.0,
                "test",
            ),
        ),
        ollama_version="1",
        ollama_available=True,
        models=models
        or (
            LocalModelProfile(
                "gemma3:12b",
                8 * 1024**3,
                "12B",
                "Q4",
                "gemma3",
                capabilities=("chat", "json", "vision"),
            ),
            LocalModelProfile(
                "qwen3-coder:30b",
                18 * 1024**3,
                "30B",
                "Q4",
                "qwen",
                capabilities=("chat", "json", "coding"),
            ),
        ),
        recommended_workers=2,
    )


def test_profile_phrases_select_maximum_quality() -> None:
    for phrase in (
        "Usa il massimo",
        "Lavora in profondità",
        "Continua fino al risultato.",
        "Non fermarti finché non funziona.",
        "Sfrutta tutto il computer",
    ):
        assert select_operational_profile(phrase) is OperationalProfile.MAXIMUM_QUALITY
    assert select_operational_profile("fammi un riassunto") is OperationalProfile.BALANCED


def test_dynamic_runtime_options_keep_stability_margin(tmp_path: Path) -> None:
    manager = LocalIntelligenceResourceManager(
        ResourceManagerConfig(state_path=tmp_path / "hardware.json")
    )
    options = manager.runtime_options(
        hardware(),
        TaskResourceDemand(
            LocalTaskKind.CODING,
            complexity=5,
            input_characters=30_000,
            file_count=30,
            expected_output_tokens=2_000,
        ),
        OperationalProfile.MAXIMUM_QUALITY,
        reproducible=True,
    )
    assert options.num_ctx >= 8_192
    assert 1 <= options.num_thread < 8
    assert options.num_batch <= 512
    assert options.parallel_workers <= 2
    assert options.seed == 7
    assert options.timeout_seconds > 60


def test_hardware_profile_round_trip(tmp_path: Path) -> None:
    class ObservedManager(LocalIntelligenceResourceManager):
        def _cpu(self) -> tuple[int, str]:
            return 4, "Observed CPU"

        def _gpus(self, warnings: list[str]) -> tuple[GPUProfile, ...]:
            return hardware().gpus

        def _ollama(self, warnings: list[str]):
            return "0.1", 2.0, hardware().models, True

        def _authorized_nodes(self, warnings: list[str]):
            return ()

    manager = ObservedManager(
        ResourceManagerConfig(state_path=tmp_path / "hardware.json")
    )
    observed = manager.refresh()
    loaded = manager.load()
    assert loaded is not None
    assert loaded.cpu_name == "Observed CPU"
    assert loaded.models[0].name == observed.models[0].name
    assert loaded.gpus[0].vram_total_bytes == 8 * 1024**3


def test_router_prefers_gemma_general_and_coding_capability_for_code(
    tmp_path: Path,
) -> None:
    manager = LocalIntelligenceResourceManager(
        ResourceManagerConfig(state_path=tmp_path / "hardware.json")
    )
    router = LocalModelRouter(
        manager, tmp_path / "benchmarks.json", preferred_model="gemma3:12b"
    )
    general = router.route(
        TaskResourceDemand(LocalTaskKind.GENERAL, complexity=3),
        OperationalProfile.BALANCED,
        hardware(),
    )
    coding = router.route(
        TaskResourceDemand(LocalTaskKind.CODING, complexity=4),
        OperationalProfile.MAXIMUM_QUALITY,
        hardware(),
    )
    assert general.selected_model == "gemma3:12b"
    assert coding.selected_model == "qwen3-coder:30b"
    assert general.as_dict()["model"] == "LCO AI"
    assert router.substitute(coding, coding.selected_model) == "gemma3:12b"


def test_router_uses_measured_latency_as_a_bounded_tiebreaker(
    tmp_path: Path,
) -> None:
    benchmark_path = tmp_path / "benchmarks.json"
    benchmark_path.write_text(
        json.dumps(
            {
                "scores": {
                    "model-fast": {"general": 1.0},
                    "model-slow": {"general": 1.0},
                },
                "latency_ms": {
                    "model-fast": 900.0,
                    "model-slow": 45_000.0,
                },
            }
        ),
        encoding="utf-8",
    )
    models = (
        LocalModelProfile(
            "model-slow",
            4 * 1024**3,
            "8B",
            "Q4",
            "generic",
            capabilities=("chat", "json"),
        ),
        LocalModelProfile(
            "model-fast",
            4 * 1024**3,
            "8B",
            "Q4",
            "generic",
            capabilities=("chat", "json"),
        ),
    )
    manager = LocalIntelligenceResourceManager(
        ResourceManagerConfig(state_path=tmp_path / "hardware.json")
    )
    decision = LocalModelRouter(
        manager,
        benchmark_path,
        preferred_model="not-installed",
    ).route(
        TaskResourceDemand(LocalTaskKind.GENERAL),
        OperationalProfile.BALANCED,
        hardware(models=models),
    )
    assert decision.selected_model == "model-fast"
    assert "low measured local latency" in decision.candidates[0].reasons


def test_benchmark_persists_measured_and_estimated_resource_evidence(
    tmp_path: Path,
) -> None:
    ledger = LocalModelBenchmark(tmp_path / "benchmarks.json")
    results = ledger.run(
        "gemma3:12b",
        lambda prompt: '{"ok":true}',
        (
            BenchmarkCase(
                "json",
                LocalTaskKind.TOOL_PLANNING,
                "JSON only",
                lambda output: json.loads(output)["ok"] is True,
            ),
        ),
        hardware(),
    )
    persisted = json.loads(
        (tmp_path / "benchmarks.json").read_text(encoding="utf-8")
    )
    assert results[0].measured and results[0].stable
    assert results[0].estimated_output_tokens > 0
    assert results[0].ram_available_bytes == 12 * 1024**3
    assert results[0].vram_free_bytes == 6 * 1024**3
    assert persisted["latency_ms"]["gemma3:12b"] >= 0


def test_context_index_selects_symbols_and_invalidates_cache(tmp_path: Path) -> None:
    source = tmp_path / "service.py"
    source.write_text(
        "def calculate_total(items):\n    return sum(items)\n", encoding="utf-8"
    )
    (tmp_path / "README.md").write_text(
        "# Totals\nThe calculator is verified.\n", encoding="utf-8"
    )
    context = ActiveResourceContext(tmp_path)
    first = context.select("calculate total")
    assert first.evidence
    assert first.evidence[0].original_verified
    assert "calculate_total" in context.recover_original(first.evidence[0])
    original_fingerprint = first.index_fingerprint
    source.write_text(
        "def calculate_total(items):\n    return sum(items) + 1\n", encoding="utf-8"
    )
    context.build()
    second = context.select("calculate total")
    assert second.index_fingerprint != original_fingerprint


def test_isolated_workspace_does_not_inherit_parent_git_diff(
    tmp_path: Path,
) -> None:
    parent = tmp_path / "repository"
    child = parent / "demo"
    (parent / ".git").mkdir(parents=True)
    child.mkdir()
    (child / "module.py").write_text("value = 1\n", encoding="utf-8")
    worker = CodeWorkspaceWorker(child, child / ".state")
    repo_map = worker.repo_map(objective="value")
    assert repo_map.git_status == ""
    assert repo_map.git_diff == ""


def test_persistent_task_queue_orders_dependencies_and_resumes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "queue.json"
    queue = PersistentIntelligenceTaskQueue(path)
    queue.add(IntelligenceTask("prepare", "Prepare", priority=10))
    queue.add(
        IntelligenceTask(
            "verify", "Verify", priority=100, dependencies=("prepare",)
        )
    )
    ready = queue.next_ready()
    assert ready is not None and ready.task_id == "prepare"
    queue.transition("prepare", QueueTaskState.RUNNING)
    queue.transition("prepare", QueueTaskState.COMPLETED, evidence="done")
    ready = queue.next_ready()
    assert ready is not None and ready.task_id == "verify"
    reopened = PersistentIntelligenceTaskQueue(path)
    ready = reopened.next_ready()
    assert ready is not None and ready.task_id == "verify"
    reopened.transition("verify", QueueTaskState.RUNNING)
    reopened.transition(
        "verify", QueueTaskState.PAUSED, checkpoint={"phase": "half"}
    )
    reopened.transition("verify", QueueTaskState.RUNNING)
    assert reopened.metrics()["current_task"] == "verify"


def test_task_queue_rejects_cycle_without_corruption(tmp_path: Path) -> None:
    queue = PersistentIntelligenceTaskQueue(tmp_path / "queue.json")
    queue.add(IntelligenceTask("a", "A", dependencies=("b",)))
    with pytest.raises(ValueError, match="cycle"):
        queue.add(IntelligenceTask("b", "B", dependencies=("a",)))
    assert [task.task_id for task in queue.tasks()] == ["a"]


def test_background_queue_runner_is_allowlisted_and_persistent(
    tmp_path: Path,
) -> None:
    queue = PersistentIntelligenceTaskQueue(tmp_path / "queue.json")
    queue.add(IntelligenceTask("work", "Work", handler="verified"))
    runner = IntelligenceQueueRunner(
        queue, {"verified": lambda task: {"completed": True, "evidence": task.task_id}}
    )
    runner.start()
    assert runner.join(2)
    reopened = PersistentIntelligenceTaskQueue(tmp_path / "queue.json")
    task = reopened.tasks()[0]
    assert task.state is QueueTaskState.COMPLETED
    assert task.resource_usage["elapsed_seconds"] >= 0


def test_resource_recovery_reduces_pressure_without_losing_checkpoint(
    tmp_path: Path,
) -> None:
    manager = LocalIntelligenceResourceManager(
        ResourceManagerConfig(state_path=tmp_path / "hardware.json")
    )
    original = OllamaRuntimeOptions(
        16_384, 2_048, 6, 256, -1, 0.05, 0.9, 30, 1.1, None, "30m", 300, 2, True
    )
    adjusted, actions = manager.recovery_adjustment(
        original, "CUDA out of memory in VRAM"
    )
    assert adjusted.num_batch == 128
    assert adjusted.parallel_workers == 1
    assert adjusted.num_gpu == 0
    assert actions[0] == "save_checkpoint"


def test_parallel_executor_preserves_input_order_and_reports_failure() -> None:
    results = GovernedParallelExecutor(3).map_independent(
        (3, 1, 0, 2), lambda value: 12 // value
    )
    assert [item.item for item in results] == [3, 1, 0, 2]
    assert [item.value for item in results] == [4, 12, None, 6]
    assert "ZeroDivisionError" in results[2].error


def test_authorized_nodes_require_consent_and_encrypted_remote_transport(
    tmp_path: Path,
) -> None:
    registry = AuthorizedNodeRegistry(tmp_path / "nodes.json")
    with pytest.raises(ValueError, match="HTTPS"):
        registry.register(
            AuthorizedComputeNode(
                "remote", "http://192.168.1.10:9000", "fingerprint", ("test",)
            ),
            explicit_consent=True,
        )
    node = AuthorizedComputeNode(
        "node", "https://node.example:9443", "fingerprint", ("build",)
    )
    with pytest.raises(PermissionError):
        registry.register(node, explicit_consent=False)
    registry.register(node, explicit_consent=True)
    registry.revoke("node")
    assert registry.health("node")["reason"] == "node is not authorized"


def test_deep_orchestrator_requires_independent_verifier_and_critic(
    tmp_path: Path,
) -> None:
    (tmp_path / "evidence.txt").write_text(
        "Acceptance evidence: test suite passes.", encoding="utf-8"
    )
    fixed_options = OllamaRuntimeOptions(
        4096, 512, 2, 64, 0, 0.0, 0.9, 20, 1.1, 7, "5m", 60, 1, True
    )

    class ResourceManager:
        def refresh(self, **kwargs):
            return hardware()

    class Router:
        def route(
            self,
            demand: TaskResourceDemand,
            profile: OperationalProfile,
            hardware: HardwareProfile | None = None,
        ) -> ModelRoutingDecision:
            return ModelRoutingDecision(
                "gemma3:12b",
                demand.task_kind,
                profile,
                fixed_options,
                (ModelScore("gemma3:12b", 1.0, ("test",)),),
                "test",
            )

    class Provider:
        calls: list[str] = []

        def generate_structured(self, prompt: str, runtime_options=None) -> str:
            role = json.loads(prompt)["role"]
            self.calls.append(role)
            if role == "PLANNER":
                return json.dumps(
                    {
                        "strategy": "robust",
                        "plan": ["execute", "test"],
                        "citations": ["evidence.txt"],
                    }
                )
            if role == "VERIFIER":
                return json.dumps(
                    {
                        "decision": "PASS",
                        "evidence_checked": ["tests"],
                        "reason": "verified",
                    }
                )
            return json.dumps({"decision": "PASS", "reason": "robust"})

    provider = Provider()
    orchestrator = DeepLocalOrchestrator(
        lambda model, options: provider,
        ResourceManager(),
        Router(),
        ActiveResourceContext(tmp_path),
        tmp_path / "runs",
    )
    result = orchestrator.run(
        "Usa qualità massima e verifica il risultato",
        AcceptanceContract(
            "complete task", ("tests pass",), ("test report",), max_attempts=2
        ),
        execute=lambda plan: {
            "status": "EXECUTED",
            "evidence": ["tests"],
            "tests": "pass",
        },
    )
    assert result.state is DeepRunState.VERIFIED_COMPLETE
    assert provider.calls == ["PLANNER", "VERIFIER", "CRITIC"]


def test_deep_orchestrator_persists_blocked_state_when_provider_fails(
    tmp_path: Path,
) -> None:
    (tmp_path / "evidence.txt").write_text("evidence", encoding="utf-8")
    options = OllamaRuntimeOptions(
        4096, 256, 2, 64, 0, 0.0, 0.9, 20, 1.1, 7, "5m", 10, 1, True
    )

    class ResourceManager:
        def refresh(self, **kwargs):
            return hardware()

    class Router:
        def route(self, demand, profile, hardware=None):
            return ModelRoutingDecision(
                "gemma3:12b",
                demand.task_kind,
                profile,
                options,
                (ModelScore("gemma3:12b", 1.0, ("test",)),),
                "test",
            )

    class FailingProvider:
        def generate_structured(self, prompt, runtime_options=None):
            raise TimeoutError("bounded timeout")

    state_dir = tmp_path / "runs"
    result = DeepLocalOrchestrator(
        lambda model, runtime_options: FailingProvider(),
        ResourceManager(),
        Router(),
        ActiveResourceContext(tmp_path),
        state_dir,
    ).run(
        "verify evidence",
        AcceptanceContract("verify", ("evidence exists",), ("evidence",)),
    )

    persisted = json.loads(
        (state_dir / f"{result.run_id}.json").read_text(encoding="utf-8")
    )
    assert result.state is DeepRunState.BLOCKED
    assert persisted["state"] == "BLOCKED"
    assert "failed on all compatible local models" in result.errors[-1]
    assert (tmp_path / "runs" / f"{result.run_id}.json").exists()


def test_verifier_rejection_prevents_superficial_completion(tmp_path: Path) -> None:
    (tmp_path / "evidence.txt").write_text("source", encoding="utf-8")
    options = OllamaRuntimeOptions(
        4096, 512, 2, 64, 0, 0.0, 0.9, 20, 1.1, 7, "5m", 60, 1, True
    )

    class Manager:
        def refresh(self, **kwargs):
            return hardware()

    class Router:
        def route(
            self,
            demand: TaskResourceDemand,
            profile: OperationalProfile,
            hardware: HardwareProfile | None = None,
        ) -> ModelRoutingDecision:
            return ModelRoutingDecision(
                "gemma3:12b",
                demand.task_kind,
                profile,
                options,
                (ModelScore("gemma3:12b", 1.0, ("test",)),),
                "test",
            )

    class Rejecting:
        def generate_structured(self, prompt: str, runtime_options=None) -> str:
            role = json.loads(prompt)["role"]
            if role == "PLANNER":
                return '{"plan":["minimal"]}'
            return '{"decision":"REJECT","evidence_checked":[],"reason":"tests missing"}'

    result = DeepLocalOrchestrator(
        lambda model, runtime: Rejecting(),
        Manager(),
        Router(),
        ActiveResourceContext(tmp_path),
        tmp_path / "runs",
    ).run(
        "task",
        AcceptanceContract("task", ("tests pass",), ("tests",), 1),
        execute=lambda plan: {"status": "EXECUTED", "evidence": []},
    )
    assert result.state is DeepRunState.BLOCKED
    assert "tests missing" in result.errors
