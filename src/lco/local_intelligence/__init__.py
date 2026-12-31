"""Local Intelligence Resource Manager public API."""

from .benchmark import (
    BenchmarkCase,
    BenchmarkResult,
    LocalModelBenchmark,
    default_benchmark_cases,
)
from .context_manager import ActiveResourceContext, ContextChunk, ContextEvidence, WorkingSet
from .model_router import LocalModelRouter
from .models import (
    AcceptanceContract,
    AuthorizedNodeProfile,
    DeepRunRecord,
    DeepRunState,
    GPUProfile,
    HardwareProfile,
    LocalModelProfile,
    LocalTaskKind,
    ModelRoutingDecision,
    ModelScore,
    OllamaRuntimeOptions,
    OperationalProfile,
    QueueTaskState,
    ResourceReading,
    ResourceValueKind,
    TaskResourceDemand,
)
from .network import AuthorizedComputeNode, AuthorizedNodeRegistry
from .orchestrator import DeepLocalOrchestrator
from .parallel import GovernedParallelExecutor, ParallelResult
from .resource_manager import (
    LocalIntelligenceResourceManager,
    ResourceManagerConfig,
    select_operational_profile,
)
from .task_queue import (
    IntelligenceQueueRunner,
    IntelligenceTask,
    PersistentIntelligenceTaskQueue,
)

__all__ = [
    "AcceptanceContract",
    "ActiveResourceContext",
    "AuthorizedComputeNode",
    "AuthorizedNodeProfile",
    "AuthorizedNodeRegistry",
    "BenchmarkCase",
    "BenchmarkResult",
    "ContextChunk",
    "ContextEvidence",
    "DeepLocalOrchestrator",
    "DeepRunRecord",
    "DeepRunState",
    "GPUProfile",
    "GovernedParallelExecutor",
    "HardwareProfile",
    "IntelligenceTask",
    "IntelligenceQueueRunner",
    "LocalIntelligenceResourceManager",
    "LocalModelBenchmark",
    "LocalModelProfile",
    "LocalModelRouter",
    "LocalTaskKind",
    "ModelRoutingDecision",
    "ModelScore",
    "OllamaRuntimeOptions",
    "OperationalProfile",
    "ParallelResult",
    "PersistentIntelligenceTaskQueue",
    "QueueTaskState",
    "ResourceManagerConfig",
    "ResourceReading",
    "ResourceValueKind",
    "TaskResourceDemand",
    "WorkingSet",
    "select_operational_profile",
    "default_benchmark_cases",
]
