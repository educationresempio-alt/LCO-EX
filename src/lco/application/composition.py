"""Explicit composition root for the local LCO runtime."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from lco.orchestrator.persistence import JsonPersistence
from lco.orchestrator.core_engine import CoreEngine
from lco.orchestrator.executor import CallableExecutor
from lco.orchestrator.planning import PlanningEngine
from lco.orchestrator.scheduler_engine import SchedulerEngine
from lco.orchestrator.state_store import PersistentStateStore
from lco.orchestrator.outcome_pipeline import OutcomePipeline
from lco.ai.provider import OllamaProviderConfig
from lco.providers import ModelRouter, ProviderCatalog, ProductTaskType, RoutingDecision, RoutingMode
from lco.monitoring import HealthCenter
from lco.runtime.run_store import RunStore
from lco.workflows import (
    GovernedCodingWorkflowTools,
    UserTaskIntake,
    WorkflowEngine,
    workflow_templates,
)
from lco.coding import QwenCodeProvider
from lco.agents import (
    AdaptiveAgentFactory,
    create_demo_agents,
    ensure_ifep_external_agent,
    ensure_research_agents,
)
from lco.agents.registry import AgentRecord, AgentRegistry
from lco.office import OfficeOperations, OfficeTaskRouter, ensure_office_agent
from lco.real_actions import RealActionManager
from lco.autonomy import AutonomousTaskEngine
from lco.supervision import DevelopmentSupervisor
from lco.selfrepair import SelfRepairEngine

from .config import ApplicationConfig
from .product_config import ProductSettings
from .handlers import HandlerRegistry
from .local_actions import LocalFilesystemExecutor, LocalFilesystemPolicy
from .logging_setup import configure_logging


@dataclass
class Application:
    config: ApplicationConfig
    engine: CoreEngine
    handlers: HandlerRegistry
    persistence: JsonPersistence
    plugin_manager: object | None = None
    product_settings: ProductSettings | None = None
    providers: ProviderCatalog | None = None
    model_router: ModelRouter | None = None
    run_store: RunStore | None = None
    health_center: HealthCenter | None = None
    workflow_engine: WorkflowEngine | None = None
    task_intake: UserTaskIntake | None = None
    agent_registry: AgentRegistry | None = None
    office_agent: AgentRecord | None = None
    office_operations: OfficeOperations | None = None
    office_router: OfficeTaskRouter | None = None
    real_actions: RealActionManager | None = None
    autonomous: AutonomousTaskEngine | None = None
    development_supervisor: DevelopmentSupervisor | None = None
    adaptive_agent_factory: AdaptiveAgentFactory | None = None
    self_repair: SelfRepairEngine | None = None

    def provider_snapshot(self, *, technical: bool = True) -> list[dict[str, object]]:
        return self.providers.as_dict(technical=technical) if self.providers is not None else []

    def route_model(self, task_type: ProductTaskType | str, *, tools: bool = False, mode: RoutingMode | str | None = None, provider_id: str | None = None, model: str | None = None) -> RoutingDecision:
        if self.model_router is None:
            raise RuntimeError("model router is not configured")
        return self.model_router.route(task_type, tools=tools, mode=mode, provider_id=provider_id, model=model)

    def health_snapshot(self, *, run_inference: bool = False) -> dict[str, object]:
        if self.health_center is None:
            return {"status": "ERROR", "checks": []}
        return self.health_center.snapshot(run_inference=run_inference)


def build_application(config: ApplicationConfig | None = None) -> Application:
    cfg = (config or ApplicationConfig()).validate()
    configure_logging(cfg.log_dir, cfg.logging_level)
    persistence = JsonPersistence(cfg.persistence_dir)
    handlers = HandlerRegistry()
    handlers.register(
        "echo", lambda request: {"title": request.title, "task_id": request.task_id}
    )
    filesystem_policy = LocalFilesystemPolicy(cfg.workspace, cfg.action_roots)
    handlers.register(
        "local_filesystem",
        LocalFilesystemExecutor(filesystem_policy).execute,
    )
    # A reviewed LCO-native implementation of low-risk concepts found in
    # OpenClaw documentation.  No third-party skill executable is imported.
    from lco.openclaw.capabilities import OpenClawCapabilityRouter, OpenClawCapabilityRegistry, PublicWebClient
    from lco.plugins import PluginManager

    native_registry = OpenClawCapabilityRegistry()
    plugin_manager = PluginManager(
        cfg.persistence_dir / "plugins", native_definitions=native_registry.all()
    )

    handlers.register(
        "openclaw_capability_router",
        OpenClawCapabilityRouter(
            filesystem_policy,
            registry=native_registry,
            web_client=PublicWebClient(allowed_domains=cfg.openclaw_web_domains),
            dynamic_registry=plugin_manager.capabilities,
            plugin_manager=plugin_manager,
        ).execute,
    )
    executor = CallableExecutor(handlers.execute)
    scheduler = SchedulerEngine(executor=executor)
    engine = CoreEngine(
        scheduler=scheduler,
        executor=executor,
        planner=PlanningEngine(),
        state_store=PersistentStateStore(persistence),
        persistence=persistence,
        outcome_pipeline=OutcomePipeline(),
    )
    settings = ProductSettings.from_application(cfg)
    providers = ProviderCatalog.from_settings(
        OllamaProviderConfig.from_env(),
        qwen_model="",
    )
    router = ModelRouter(providers, mode=RoutingMode(settings.routing_mode), fallback_models=settings.fallback_models)
    run_store = RunStore(cfg.persistence_dir)
    health_center = HealthCenter(settings, providers)
    run_store.recover()
    workflow_engine = WorkflowEngine(cfg.workspace, state_dir=cfg.persistence_dir / "workflows", run_store=run_store)
    coding_tools = GovernedCodingWorkflowTools(
        cfg.workspace,
        lambda: QwenCodeProvider(endpoint=settings.ollama_endpoint),
    )
    workflow_engine.register_handler("structured_edit", coding_tools.structured_edit)
    workflow_engine.register_handler("test", coding_tools.test)
    agent_registry = AgentRegistry(cfg.persistence_dir / "agents" / "registry.json", (cfg.persistence_dir / "agents", cfg.workspace / "agents"))
    create_demo_agents(
        cfg.persistence_dir / "agents" / "demos",
        cfg.workspace / "agents" / "demo-workspaces",
        agent_registry,
    )
    ensure_research_agents(
        cfg.persistence_dir / "agents" / "catalog",
        cfg.workspace / "agents" / "catalog-workspaces",
        agent_registry,
    )
    external = os.environ.get("LCO_IFEP_ROOT", "").strip()
    if external and Path(external).is_absolute():
        ensure_ifep_external_agent(agent_registry, Path(external))
    adaptive_agent_factory = AdaptiveAgentFactory(
        cfg.persistence_dir / "agents" / "adaptive",
        agent_registry,
        workspace=cfg.workspace / "agents" / "adaptive-workspaces",
    )
    office_agent = ensure_office_agent(cfg.persistence_dir / "agents", cfg.workspace, agent_registry, preferred_model=settings.primary_model, fallback_models=settings.fallback_models)
    office_operations = OfficeOperations(cfg.workspace, cfg.persistence_dir / "office")
    workflow_engine.register_handler("spreadsheet_read", office_operations.spreadsheet_read)
    workflow_engine.register_handler("office_reconcile", office_operations.reconcile)
    workflow_engine.register_handler("office_report", office_operations.report)
    workflow_engine.register_handler("document_generate", office_operations.document_generate)
    workflow_engine.register_handler("document_compare", office_operations.document_compare)
    workflow_engine.register_handler("office_browser_compare", office_operations.browser_compare)
    workflow_engine.register_handler("office_action_prepare", office_operations.action_preview)
    workflow_engine.register_handler("office_audit", office_operations.audit)
    for definition in workflow_templates():
        workflow_engine.register(definition)
    office_router = OfficeTaskRouter(router)
    task_intake = UserTaskIntake(workflow_engine, router, office_router)
    real_actions = RealActionManager(cfg.persistence_dir / "real_actions", cfg.workspace)
    autonomous = AutonomousTaskEngine(
        cfg.workspace,
        state_dir=cfg.persistence_dir,
        workflow_engine=workflow_engine,
        task_intake=task_intake,
        model_router=router,
        agent_registry=agent_registry,
        run_store=run_store,
    )
    autonomous.recover()
    development_supervisor = DevelopmentSupervisor(cfg.workspace, state_dir=cfg.persistence_dir / "codex-supervisor")
    self_repair = SelfRepairEngine(
        cfg.workspace,
        cfg.persistence_dir / "selfrepair" / "experiences.json",
    )
    return Application(
        cfg,
        engine,
        handlers,
        persistence,
        plugin_manager,
        settings,
        providers,
        router,
        run_store,
        health_center,
        workflow_engine,
        task_intake,
        agent_registry,
        office_agent,
        office_operations,
        office_router,
        real_actions,
        autonomous,
        development_supervisor,
        adaptive_agent_factory,
        self_repair,
    )
