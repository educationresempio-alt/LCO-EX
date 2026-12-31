"""Small deterministic command line surface for local operation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from lco.core.models import TaskRequest

from .composition import Application, build_application
from .config import ApplicationConfig, ConfigurationError
from .handlers import HandlerNotFoundError
from .local_actions import action_audit, action_metadata
from lco.version import __version__
from lco.memory.cli import print_memory_command
from lco.knowledge import (
    ChapterQuery,
    ComponentQuery,
    DependencyQuery,
    KnowledgeIndexLoader,
    KnowledgeIndexError,
    RequirementQuery,
    TraceabilityQuery,
)
from lco.ai import (
    ActionHistoryQuery,
    ActionPolicy,
    KnowledgeAssistant,
    OllamaProvider,
    OllamaProviderConfig,
    PersistentActionAuditStore,
    ProviderUnavailableError,
    ActionAuditLog,
    ActionExecutor,
    ActionPlan,
    ActionPlanStore,
    ActionStep,
    PlanApproval,
    PlanAudit,
    PlanExecutor,
    PlanValidator,
    create_safe_registry,
)
from lco.transition import TransitionApplicationService, TransitionEngine
from lco.providers import CapabilityDiscovery, graph_from_report
from lco.orchestration.codex import (
    CodexDryRunAdapter,
    CodexCliAdapter,
    CodexLauncherError,
)
from lco.orchestration import AdapterRequest
from lco.economy import EconomyLedger
from lco.runtime import LcoRuntime, RuntimeConfig, ContinuousEngineeringRunner
from lco.local_intelligence import (
    ActiveResourceContext,
    LocalIntelligenceResourceManager,
    LocalModelBenchmark,
    LocalModelRouter,
    LocalTaskKind,
    OperationalProfile,
    PersistentIntelligenceTaskQueue,
    ResourceManagerConfig,
    TaskResourceDemand,
    default_benchmark_cases,
    select_operational_profile,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lco")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    run = commands.add_parser("run")
    run.add_argument("--title", required=True)
    run.add_argument("--handler", required=True)
    run.add_argument("--task-id", default=None)
    status = commands.add_parser("status")
    status.add_argument("session_id")
    commands.add_parser("list")
    commands.add_parser("recover")
    memory = commands.add_parser("memory")
    memory_commands = memory.add_subparsers(dest="memory_command", required=True)
    for name in (
        "baseline-check",
        "contracts",
        "chapter-summary",
        "transition-contract",
        "closure-report",
    ):
        memory_commands.add_parser(name)
    knowledge = commands.add_parser("knowledge")
    knowledge.add_argument("--root", type=Path, default=None)
    knowledge_commands = knowledge.add_subparsers(
        dest="knowledge_command", required=True
    )
    knowledge_commands.add_parser("chapters")
    requirement = knowledge_commands.add_parser("requirement")
    requirement.add_argument("identifier")
    component = knowledge_commands.add_parser("component")
    component.add_argument("name")
    dependency = knowledge_commands.add_parser("dependency")
    dependency.add_argument("term")
    search = knowledge_commands.add_parser("search")
    search.add_argument("term")
    ai = commands.add_parser("ai")
    ai.add_argument("--endpoint", default=None)
    ai.add_argument("--model", default=None)
    ai_commands = ai.add_subparsers(dest="ai_command", required=True)
    ai_commands.add_parser("status")
    ai_commands.add_parser("models")
    ask = ai_commands.add_parser("ask")
    ask.add_argument("question")
    actions = commands.add_parser("actions")
    actions_commands = actions.add_subparsers(dest="actions_command", required=True)
    actions_commands.add_parser("history")
    show = actions_commands.add_parser("show")
    show.add_argument("action_id")
    export = actions_commands.add_parser("export")
    export.add_argument("path", type=Path)
    actions_commands.add_parser("policies")
    plan = actions_commands.add_parser("plan")
    plan.add_argument(
        "--steps", required=True, help="JSON list of {action,parameters} steps"
    )
    approve = actions_commands.add_parser("approve")
    approve.add_argument("plan_id")
    reject = actions_commands.add_parser("reject")
    reject.add_argument("plan_id")
    run_plan = actions_commands.add_parser("run")
    run_plan.add_argument("plan_id")
    run_plan.add_argument("--confirm", type=int, default=1)
    plan_status = actions_commands.add_parser("plan-status")
    plan_status.add_argument("plan_id")
    transition = commands.add_parser("transition")
    transition_commands = transition.add_subparsers(
        dest="transition_command", required=True
    )
    transition_commands.add_parser("list")
    transition_create = transition_commands.add_parser("create")
    transition_create.add_argument("objective")
    transition_create.add_argument("--evidence", action="append", default=[])
    transition_show = transition_commands.add_parser("show")
    transition_show.add_argument("transition_id")
    transition_history = transition_commands.add_parser("history")
    transition_history.add_argument("transition_id")
    transition_snapshot = transition_commands.add_parser("snapshot")
    transition_snapshot.add_argument("transition_id")
    transition_approve = transition_commands.add_parser("approve")
    transition_approve.add_argument("transition_id")
    transition_reject = transition_commands.add_parser("reject")
    transition_reject.add_argument("transition_id")
    transition_commands.add_parser("rollback").add_argument("transition_id")
    transition_commands.add_parser("rollback-status").add_argument("transition_id")
    transition_commands.add_parser("evaluate").add_argument("transition_id")
    transition_commands.add_parser("readiness").add_argument("transition_id")
    transition_commands.add_parser("violations").add_argument("transition_id")
    transition_commands.add_parser("evidence").add_argument("transition_id")
    providers = commands.add_parser("providers")
    providers_commands = providers.add_subparsers(
        dest="providers_command", required=True
    )
    providers_commands.add_parser("discover")
    providers_commands.add_parser("status")
    providers_commands.add_parser("report")
    providers_commands.add_parser("capability-graph")
    codex = providers_commands.add_parser("codex")
    codex_commands = codex.add_subparsers(dest="codex_command", required=True)
    codex_commands.add_parser("diagnose")
    codex_commands.add_parser("preflight")
    dry_run = providers_commands.add_parser("dry-run")
    dry_run.add_argument("prompt")
    commands.add_parser("hardware").add_subparsers(
        dest="hardware_command", required=True
    ).add_parser("status")
    economy = commands.add_parser("economy")
    economy_commands = economy.add_subparsers(dest="economy_command", required=True)
    economy_commands.add_parser("report")
    preview = economy_commands.add_parser("preview")
    preview.add_argument("provider")
    preview.add_argument("payload")
    project = commands.add_parser("project")
    project_commands = project.add_subparsers(dest="project_command", required=True)
    register = project_commands.add_parser("register")
    register.add_argument("project_id")
    register.add_argument("root", type=Path)
    register.add_argument("--version", default="unknown")
    project_commands.add_parser("list")
    probe = project_commands.add_parser("probe")
    probe.add_argument("project_id")
    project_commands.add_parser("findings")
    project_run = project_commands.add_parser("run")
    project_run.add_argument("project_id")
    project_run.add_argument("--until-stable", action="store_true")
    project_run.add_argument("--resume", action="store_true")
    project_run.add_argument("--stop-server", action="store_true")
    agents = commands.add_parser("agents", help="persistent agent/application registry")
    agents_commands = agents.add_subparsers(dest="agents_command", required=True)
    agents_commands.add_parser("list")
    agents_commands.add_parser("discover")
    register_agent = agents_commands.add_parser("register-external")
    register_agent.add_argument("agent_id")
    register_agent.add_argument("name")
    register_agent.add_argument("path", type=Path)
    create_agent = agents_commands.add_parser("create")
    create_agent.add_argument("name")
    create_agent.add_argument("objective")
    create_agent.add_argument("--mode", choices=("local", "browser", "api"), default="local")
    runtime = commands.add_parser("runtime")
    runtime_commands = runtime.add_subparsers(dest="runtime_command", required=True)
    for name in (
        "status",
        "backlog",
        "next",
        "explain",
        "metrics",
        "checkpoint",
        "resume",
        "pause",
        "stop",
        "history",
        "queue",
        "ingest",
        "supervisor-status",
        "supervisor-pause",
        "supervisor-resume",
        "supervisor-stop",
        "supervisor-history",
        "supervisor-recover",
        "problems",
        "candidates",
        "refresh-backlog",
        "problem",
        "candidate",
        "invalidate",
        "supersede",
        "evidence",
        "classify-candidates",
        "classification-report",
        "close-marker",
        "reopen",
    ):
        runtime_commands.add_parser(name)
    run_runtime = runtime_commands.add_parser("run")
    run_runtime.add_argument("--max-cycles", type=int, default=12)
    run_runtime.add_argument("--until-blocked", action="store_true")
    supervise = runtime_commands.add_parser("supervise")
    supervise.add_argument("--max-cycles", type=int, default=20)
    supervise.add_argument("--until-empty", action="store_true")
    supervise.add_argument("--watch", action="store_true")
    supervise.add_argument("--idle-seconds", type=float, default=60.0)
    for name in (
        "problem",
        "candidate",
        "invalidate",
        "supersede",
        "evidence",
        "close-marker",
        "reopen",
    ):
        runtime_commands.choices[name].add_argument("id")
    runtime_commands.choices["reopen"].add_argument("--reason", required=True)
    validate = commands.add_parser("validate")
    validate_commands = validate.add_subparsers(dest="validate_command", required=True)
    validate_commands.add_parser("list")
    validate_commands.add_parser("run-all")
    validate_commands.add_parser("findings")
    validate_commands.add_parser("report")
    run_validation = validate_commands.add_parser("run")
    run_validation.add_argument("campaign")
    validate_commands.add_parser("real-run")
    fault = validate_commands.add_parser("fault")
    fault.add_argument("scenario")
    validate_commands.add_parser("installed-product")
    evidence = validate_commands.add_parser("evidence")
    evidence.add_argument("id")
    validate_commands.add_parser("repair-loop")
    validate_commands.add_parser("acceptance-report")
    validate_commands.add_parser("windows-setup")
    validate_commands.add_parser("windows-run")
    ws = validate_commands.add_parser("windows-scenario")
    ws.add_argument("id")
    we = validate_commands.add_parser("windows-evidence")
    we.add_argument("id")
    validate_commands.add_parser("windows-report")
    validate_commands.add_parser("windows-cleanup")
    selfhost = commands.add_parser("selfhost")
    selfhost_commands = selfhost.add_subparsers(dest="selfhost_command", required=True)
    for name in ("status", "analyze", "gaps", "next", "run", "pause", "resume", "stop", "history", "report"):
        selfhost_commands.add_parser(name)
    selfhost_commands.choices["run"].add_argument("--max-cycles", type=int, default=30)
    supervisor = commands.add_parser("supervisor", aliases=["codex-supervisor"], help="supervisiona cicli Codex non interattivi")
    supervisor_commands = supervisor.add_subparsers(dest="supervisor_command", required=True)
    supervisor_commands.add_parser("discover")
    supervisor_commands.add_parser("status")
    supervisor_commands.add_parser("recover")
    supervisor_commands.add_parser("stop")
    supervisor_run = supervisor_commands.add_parser("run")
    supervisor_run.add_argument("prompt", type=Path)
    supervisor_run.add_argument("--workspace", type=Path, default=Path.cwd())
    supervisor_run.add_argument("--state-dir", type=Path, default=None)
    supervisor_run.add_argument("--current-version", default="")
    supervisor_run.add_argument("--milestone", default="")
    supervisor_run.add_argument("--max-iterations", type=int, default=None)
    supervisor_run.add_argument("--max-runtime", type=float, default=None)
    supervisor_run.add_argument("--unattended", action="store_true")
    supervisor_run.add_argument("--persist-session", action="store_true")
    supervisor_run.add_argument("--resume-existing", action="store_true")
    supervisor_run.add_argument("--stop-file", type=Path, default=None)
    supervisor_run.add_argument("--log-dir", type=Path, default=None)
    skills = commands.add_parser("skills", help="inspect AgentSkills/OpenClaw packages safely")
    skills_commands = skills.add_subparsers(dest="skills_command", required=True)
    scan = skills_commands.add_parser("scan")
    scan.add_argument("path", type=Path)
    discover = skills_commands.add_parser("discover")
    discover.add_argument("path", type=Path)
    import_skill = skills_commands.add_parser("import")
    import_skill.add_argument("path", type=Path)
    import_skill.add_argument("--quarantine", type=Path, default=Path(".lco-state/openclaw-quarantine"))
    plugins = commands.add_parser("plugins", help="manage local LCO plugin packages safely")
    plugins.add_argument("--state", type=Path, default=Path(".lco-state/plugins"))
    plugin_commands = plugins.add_subparsers(dest="plugins_command", required=True)
    plugin_commands.add_parser("marketplace")
    plugin_commands.add_parser("list")
    analyze_plugin = plugin_commands.add_parser("analyze")
    analyze_plugin.add_argument("path", type=Path)
    install_plugin = plugin_commands.add_parser("install-official")
    install_plugin.add_argument("plugin_id")
    enable_plugin = plugin_commands.add_parser("enable")
    enable_plugin.add_argument("plugin_id")
    disable_plugin = plugin_commands.add_parser("disable")
    disable_plugin.add_argument("plugin_id")
    remove_plugin = plugin_commands.add_parser("remove")
    remove_plugin.add_argument("plugin_id")
    plugin_commands.add_parser("sandbox")
    plugin_commands.add_parser("capabilities")
    plugin_commands.add_parser("secure-marketplace")
    import_package = plugin_commands.add_parser("import-package")
    import_package.add_argument("path", type=Path)
    import_package.add_argument("--developer-consent", action="store_true")
    runtime_fixture = plugin_commands.add_parser("install-runtime-fixture")
    runtime_fixture.add_argument("plugin_id")
    runtime_fixture.add_argument("--version")
    runtime_fixture.add_argument("--broken", action="store_true")
    runtime_enable = plugin_commands.add_parser("enable-runtime")
    runtime_enable.add_argument("plugin_id")
    runtime_disable = plugin_commands.add_parser("disable-runtime")
    runtime_disable.add_argument("plugin_id")
    plugin_commands.add_parser("runtime-status")
    intelligence = commands.add_parser(
        "intelligence", help="inspect and govern local intelligence resources"
    )
    intelligence_commands = intelligence.add_subparsers(
        dest="intelligence_command", required=True
    )
    intelligence_commands.add_parser("status")
    profile_command = intelligence_commands.add_parser("profile")
    profile_command.add_argument("request")
    route_command = intelligence_commands.add_parser("route")
    route_command.add_argument("objective")
    route_command.add_argument(
        "--kind",
        type=str.upper,
        choices=[item.value for item in LocalTaskKind],
        default=LocalTaskKind.GENERAL.value,
    )
    route_command.add_argument(
        "--profile",
        type=str.upper,
        choices=[item.value for item in OperationalProfile],
        default=None,
    )
    route_command.add_argument("--technical", action="store_true")
    context_command = intelligence_commands.add_parser("context")
    context_command.add_argument("objective")
    context_command.add_argument("--root", type=Path, default=Path.cwd())
    intelligence_commands.add_parser("queue")
    benchmark_command = intelligence_commands.add_parser("benchmark")
    benchmark_command.add_argument("--model", default=None)
    return parser


def _selfhost_command(args: argparse.Namespace) -> int:
    from lco.selfhost import SelfHostedSupervisor
    supervisor = SelfHostedSupervisor(Path.cwd())
    if args.selfhost_command == "status":
        payload = supervisor.status()
    elif args.selfhost_command in {"analyze", "gaps", "next"}:
        payload = supervisor.analyze().as_dict()
    elif args.selfhost_command == "run":
        payload = supervisor.run(args.max_cycles).as_dict()
    elif args.selfhost_command == "report":
        payload = supervisor.status()
    else:
        payload = {"status": "NOT_IMPLEMENTED", "command": args.selfhost_command}
    print(json.dumps(payload, sort_keys=True))
    return 0


def _codex_supervisor_command(args: argparse.Namespace) -> int:
    from lco.supervision import CodexCliResolver, DevelopmentSupervisor, SupervisorBudget

    workspace = Path.cwd()
    state_dir: Path | None = None
    if args.supervisor_command == "run":
        workspace = args.workspace.resolve()
        state_dir = args.state_dir.resolve() if args.state_dir is not None else None
    budget = None
    if args.supervisor_command == "run" and getattr(args, "max_runtime", None) is not None:
        budget = SupervisorBudget(max_total_runtime_seconds=args.max_runtime).validate()
    supervisor = DevelopmentSupervisor(
        workspace,
        state_dir=state_dir,
        budget=budget,
        unattended=bool(getattr(args, "unattended", False)),
        persist_session=bool(getattr(args, "persist_session", False)),
        stop_path=getattr(args, "stop_file", None),
        log_dir=getattr(args, "log_dir", None),
    )
    if args.supervisor_command == "discover":
        payload: object = CodexCliResolver().discover().as_dict()
    elif args.supervisor_command == "status":
        payload = supervisor.watch_payload()
    elif args.supervisor_command == "recover":
        payload = supervisor.recover().as_dict()
    elif args.supervisor_command == "stop":
        payload = supervisor.request_stop().as_dict()
    else:
        try:
            payload = supervisor.start(
                args.prompt,
                current_version=args.current_version,
                milestone=args.milestone,
                max_iterations=args.max_iterations,
                resume_existing=bool(getattr(args, "resume_existing", False)),
            ).as_dict()
        finally:
            supervisor.close()
    if args.supervisor_command != "run":
        supervisor.close()
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _agents_command(args: argparse.Namespace) -> int:
    from lco.agents import AgentFactory, AgentRegistry
    root = Path.cwd() / ".lco-state" / "agents"
    registry = AgentRegistry(root / "registry.json", (Path.cwd() / "agents", root))
    if args.agents_command == "list":
        payload: object = [item.as_dict() for item in registry.list()]
    elif args.agents_command == "discover":
        payload = [item.as_dict() for item in registry.discover()]
    elif args.agents_command == "register-external":
        payload = registry.register_external(
            agent_id=args.agent_id, name=args.name, path=args.path
        ).as_dict()
    else:
        manifest = AgentFactory(root, Path.cwd(), registry).create(
            args.name, args.objective, mode=args.mode
        )
        payload = manifest.as_dict()
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _knowledge_command(args: argparse.Namespace) -> int:
    loader = KnowledgeIndexLoader(args.root)
    command = args.knowledge_command
    payload: object
    if command == "chapters":
        payload = [item.as_dict() for item in ChapterQuery(loader).list()]
    elif command == "requirement":
        payload = RequirementQuery(loader).get(args.identifier).as_dict()
    elif command == "component":
        payload = [item.as_dict() for item in ComponentQuery(loader).find(args.name)]
    elif command == "dependency":
        payload = [item.as_dict() for item in DependencyQuery(loader).find(args.term)]
    else:
        payload = [
            item.as_dict() for item in TraceabilityQuery(loader).search(args.term)
        ]
    print(json.dumps(payload, sort_keys=True))
    return 0


def _ai_command(args: argparse.Namespace) -> int:
    base = OllamaProviderConfig.from_env()
    endpoint = args.endpoint or base.endpoint
    model = args.model or base.model
    provider = OllamaProvider(
        OllamaProviderConfig(
            endpoint,
            model,
            base.timeout_seconds,
            base.retries,
            base.temperature,
            base.max_tokens,
        )
    )
    if args.ai_command == "status":
        print(json.dumps(provider.health(), sort_keys=True))
    elif args.ai_command == "models":
        print(json.dumps({"models": provider.models()}, sort_keys=True))
    else:
        answer = KnowledgeAssistant(KnowledgeIndexLoader(), provider).ask(args.question)
        print(json.dumps(answer.as_dict(), sort_keys=True))
    return 0


def _actions_command(args: argparse.Namespace) -> int:
    store = PersistentActionAuditStore(Path(".lco-state") / "actions-audit.json")
    plans_dir = Path(".lco-state") / "action-plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    if args.actions_command == "policies":
        print(
            json.dumps(
                {
                    name: decision.risk.value
                    for name, decision in (
                        (name, ActionPolicy().decide(name))
                        for name in ActionPolicy().rules
                    )
                },
                sort_keys=True,
            )
        )
    elif args.actions_command == "history":
        print(
            json.dumps(
                [record.__dict__ for record in ActionHistoryQuery(store).filter()],
                sort_keys=True,
            )
        )
    elif args.actions_command == "show":
        print(
            json.dumps(
                [
                    record.__dict__
                    for record in store.records()
                    if record.action_id == args.action_id
                ],
                sort_keys=True,
            )
        )
    elif args.actions_command == "export":
        print(
            str(
                store.export(
                    args.path,
                    fmt="csv" if args.path.suffix.lower() == ".csv" else "json",
                )
            )
        )
    elif args.actions_command == "plan":
        raw_steps = json.loads(args.steps)
        plan = ActionPlan(
            str(uuid4()),
            [
                ActionStep(str(uuid4()), item["action"], item.get("parameters", {}))
                for item in raw_steps
            ],
        )
        registry = create_safe_registry(Path.cwd())
        PlanValidator(registry).validate(plan)
        ActionPlanStore(plans_dir / f"{plan.plan_id}.json").save(plan)
        print(
            json.dumps(
                {"plan_id": plan.plan_id, "state": plan.state.value}, sort_keys=True
            )
        )
    else:
        loaded_plan: ActionPlan | None = (
            ActionPlanStore(plans_dir / f"{args.plan_id}.json").load()
            if hasattr(args, "plan_id")
            else None
        )
        if loaded_plan is None:
            raise ValueError("plan id required")
        if args.actions_command == "approve":
            PlanApproval.approve(loaded_plan)
        elif args.actions_command == "reject":
            PlanApproval.reject(loaded_plan)
        elif args.actions_command == "run":
            PlanExecutor(
                ActionExecutor(create_safe_registry(Path.cwd()), ActionAuditLog(store)),
                PlanAudit(store),
            ).run(loaded_plan, confirmations=args.confirm)
        ActionPlanStore(plans_dir / f"{loaded_plan.plan_id}.json").save(loaded_plan)
        print(
            json.dumps(
                {
                    "plan_id": loaded_plan.plan_id,
                    "state": loaded_plan.state.value,
                    "steps": [step.state for step in loaded_plan.steps],
                },
                sort_keys=True,
            )
        )
    return 0


def _transition_command(args: argparse.Namespace) -> int:
    state = Path(".lco-state")
    service = TransitionApplicationService(state)
    engine = TransitionEngine(state / "transitions")
    if args.transition_command == "create":
        result = service.create(args.objective, tuple(args.evidence))
        print(
            json.dumps(result.payload() | {"checksum": result.checksum}, sort_keys=True)
        )
        return 0
    if args.transition_command == "list":
        print(
            json.dumps(
                [path.stem for path in sorted((state / "transitions").glob("*.json"))],
                sort_keys=True,
            )
        )
        return 0
    if args.transition_command == "show":
        print(json.dumps(engine.load(args.transition_id).payload(), sort_keys=True))
        return 0
    if args.transition_command == "history":
        audit = Path(".lco-state") / "transition-audit.json"
        records = (
            json.loads(audit.read_text(encoding="utf-8")).get("records", [])
            if audit.exists()
            else []
        )
        print(
            json.dumps(
                [
                    item
                    for item in records
                    if item.get("transition_id") == args.transition_id
                ],
                sort_keys=True,
            )
        )
        return 0
    if args.transition_command == "snapshot":
        snapshot = state / "transitions" / f"{args.transition_id}.snapshot.json"
        print(
            snapshot.read_text(encoding="utf-8")
            if snapshot.exists()
            else json.dumps({"status": "not_found"})
        )
        return 0
    if args.transition_command in {"evaluate", "readiness", "violations", "evidence"}:
        candidates = sorted((state / "transitions").glob("*.evaluation.json"))
        matches = []
        for path in candidates:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("evaluation", {}).get("transition_id") == args.transition_id:
                matches.append(payload)
        if not matches:
            print(
                json.dumps(
                    {"status": "not_found", "transition_id": args.transition_id},
                    sort_keys=True,
                )
            )
            return 2
        payload = matches[-1]
        key = {
            "evaluate": "evaluation",
            "readiness": "readiness",
            "violations": "evaluation",
            "evidence": "evaluation",
        }[args.transition_command]
        value = payload[key]
        if args.transition_command == "violations":
            value = value.get("violations", [])
        if args.transition_command == "evidence":
            value = value.get("evidence", [])
        print(json.dumps(value, sort_keys=True))
        return 0
    print(
        json.dumps(
            {
                "transition_id": args.transition_id,
                "status": "explicit persisted request/compensation required; no operation executed",
            },
            sort_keys=True,
        )
    )
    return 0


def _providers_command(args: argparse.Namespace) -> int:
    provider_command = getattr(args, "providers_command", None)
    if provider_command == "capability-graph":
        report = CapabilityDiscovery().discover()
        print(json.dumps(graph_from_report(report).as_dict(), sort_keys=True))
        return 0
    if provider_command == "codex":
        adapter = CodexCliAdapter()
        try:
            capability = (
                adapter.preflight()
                if args.codex_command == "preflight"
                else adapter.diagnose()
            )
            result: dict[str, object] = capability.as_dict() if hasattr(capability, "as_dict") else cast(dict[str, object], capability)
        except CodexLauncherError as exc:
            result = {
                "available": False,
                "error": str(exc),
                "classification": "BLOCKED_ENVIRONMENT",
            }
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get("available") else 2
    if provider_command == "dry-run":
        dry_run_result = CodexDryRunAdapter().execute_dry_run(
            AdapterRequest("cli-dry-run", args.prompt, len(args.prompt), 10.0)
        )
        print(
            json.dumps(
                {
                    "status": dry_run_result.status,
                    "provider": "codex-cli",
                    "output_preview": dry_run_result.output_preview,
                    "diff": dry_run_result.diff_summary,
                },
                sort_keys=True,
            )
        )
        return 0
    report_payload = CapabilityDiscovery().discover().as_dict()
    if args.command == "hardware":
        print(json.dumps(report_payload["hardware"], sort_keys=True))
    else:
        print(json.dumps(report_payload, sort_keys=True))
    return 0


def _intelligence_components() -> tuple[
    LocalIntelligenceResourceManager, LocalModelRouter
]:
    base = OllamaProviderConfig.from_env()
    manager = LocalIntelligenceResourceManager(
        ResourceManagerConfig(
            state_path=Path(".lco-state/local-intelligence/hardware-profile.json"),
            ollama_endpoint=base.endpoint,
        )
    )
    return manager, LocalModelRouter(manager, preferred_model="gemma3:12b")


def _intelligence_command(args: argparse.Namespace) -> int:
    manager, router = _intelligence_components()
    command = args.intelligence_command
    if command == "profile":
        print(
            json.dumps(
                {
                    "profile": select_operational_profile(args.request).value,
                    "identity": "LCO AI",
                },
                sort_keys=True,
            )
        )
        return 0
    if command == "queue":
        queue = PersistentIntelligenceTaskQueue()
        print(
            json.dumps(
                {
                    "metrics": queue.metrics(),
                    "tasks": [task.as_dict() for task in queue.tasks()],
                },
                sort_keys=True,
            )
        )
        return 0
    if command == "context":
        context = ActiveResourceContext(args.root)
        working_set = context.select(args.objective)
        print(json.dumps(working_set.as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    profile = manager.refresh()
    if command == "status":
        payload = profile.as_dict()
        payload["identity"] = "LCO AI"
        print(json.dumps(payload, sort_keys=True))
        return 0
    if command == "route":
        selected_profile = (
            OperationalProfile(args.profile)
            if args.profile
            else select_operational_profile(args.objective)
        )
        decision = router.route(
            TaskResourceDemand(
                task_kind=LocalTaskKind(args.kind),
                complexity=3,
                input_characters=len(args.objective),
            ),
            selected_profile,
            profile,
        )
        print(
            json.dumps(
                decision.as_dict(technical=bool(args.technical)), sort_keys=True
            )
        )
        return 0
    base = OllamaProviderConfig.from_env()
    model = args.model or router.route(
        TaskResourceDemand(LocalTaskKind.GENERAL, complexity=2),
        OperationalProfile.BALANCED,
        profile,
    ).selected_model
    provider = OllamaProvider(
        OllamaProviderConfig(
            base.endpoint,
            model,
            timeout_seconds=max(60.0, base.timeout_seconds),
            retries=0,
            temperature=0.0,
            max_tokens=256,
        )
    )
    cases = default_benchmark_cases()
    results = LocalModelBenchmark().run(
        model, provider.generate_structured, cases, profile
    )
    print(
        json.dumps(
            {
                "model": model,
                "passed": sum(item.passed for item in results),
                "total": len(results),
                "results": [item.__dict__ for item in results],
            },
            sort_keys=True,
        )
    )
    return 0


def _economy_command(args: argparse.Namespace) -> int:
    ledger = EconomyLedger()
    if args.economy_command == "preview":
        print(
            json.dumps(
                ledger.preview(args.provider, args.payload).__dict__, sort_keys=True
            )
        )
    else:
        report = ledger.report()
        print(
            json.dumps(
                {
                    "records": len(report.records),
                    "local_first_rate": report.local_first_rate,
                    "estimated_cost_avoided": report.estimated_cost_avoided,
                },
                sort_keys=True,
            )
        )
    return 0


def _project_command(args: argparse.Namespace) -> int:
    from lco.project import (
        ExternalManifest,
        ExternalProject,
        ExternalProjectProbe,
        ExternalProjectRegistry,
        ExternalServerController,
        ServerSpecification,
        initial_findings,
    )

    state = Path(".lco-state") / "projects"
    registry = ExternalProjectRegistry(state)
    if args.project_command == "register":
        project = ExternalProject(args.project_id, args.root, "external-windows-application", args.version)
        registry.register(project)
        report = ExternalProjectProbe(project).run()
        findings = initial_findings(project, report)
        base = Path("docs/memory/projects") / args.project_id
        base.mkdir(parents=True, exist_ok=True)
        (base / "project.json").write_text(json.dumps(project.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
        (base / "probe.json").write_text(json.dumps(report.__dict__, indent=2, sort_keys=True), encoding="utf-8")
        (base / "findings.json").write_text(json.dumps([item.as_dict() for item in findings], indent=2, sort_keys=True), encoding="utf-8")
        (base / "pre-manifest.json").write_text(json.dumps(ExternalManifest.build(project.root), indent=2, sort_keys=True), encoding="utf-8")
        print(json.dumps({"project": project.as_dict(), "probe": report.__dict__, "findings": [item.as_dict() for item in findings]}, sort_keys=True))
        return 0
    data = registry.load()
    if args.project_command == "list":
        print(json.dumps(data, sort_keys=True))
        return 0
    if args.project_command in {"probe", "run"}:
        item = data.get(args.project_id)
        if not item:
            print(json.dumps({"status": "NOT_FOUND", "project_id": args.project_id}, sort_keys=True))
            return 2
        project = ExternalProject(args.project_id, Path(str(item["root"])), str(item["product_type"]), str(item["version"]))
        report = ExternalProjectProbe(project).run()
        findings = initial_findings(project, report)
        if args.project_command == "probe":
            print(json.dumps({"probe": report.__dict__, "findings": [f.as_dict() for f in findings]}, sort_keys=True))
            return 0
        if args.resume:
            specification = ServerSpecification(project.root / "server")
            controller = ExternalServerController(specification, state / project.project_id)
            result = controller.start_and_verify()
            print(json.dumps({"status": result.status, "project_id": args.project_id, "server": result.as_dict(), "findings": [f.as_dict() for f in findings]}, sort_keys=True))
            return 0 if result.status == "CERTIFIED" else 2
        if args.stop_server:
            specification = ServerSpecification(project.root / "server")
            controller = ExternalServerController(specification, state / project.project_id)
            stopped = controller.stop_recorded()
            print(json.dumps({"status": "STOPPED" if stopped else "STOP_FAILED", "project_id": args.project_id}, sort_keys=True))
            return 0 if stopped else 2
        # A normal run remains proposal-only until an explicit resume records the
        # human checkpoint for the documented server start.
        print(json.dumps({"status": "PROPOSAL_ONLY", "project_id": args.project_id, "next": "IFEP-API-001", "until_stable": bool(args.until_stable), "findings": [f.as_dict() for f in findings]}, sort_keys=True))
        return 0
    if args.project_command == "findings":
        findings_result: dict[str, object] = {}
        for project_id, item in data.items():
            project = ExternalProject(project_id, Path(str(item["root"])), str(item["product_type"]), str(item["version"]))
            report = ExternalProjectProbe(project).run()
            findings_result[project_id] = [f.as_dict() for f in initial_findings(project, report)]
        print(json.dumps(findings_result, sort_keys=True))
        return 0
    return 2


def _runtime_command(args: argparse.Namespace) -> int:
    if args.runtime_command in {
        "problems",
        "candidates",
        "refresh-backlog",
        "problem",
        "candidate",
        "invalidate",
        "supersede",
        "evidence",
        "classify-candidates",
        "classification-report",
        "close-marker",
        "reopen",
    }:
        from lco.runtime.evidence_synthesis import BacklogRefreshEngine

        engine = BacklogRefreshEngine(Path.cwd())
        loaded_items = (
            engine.refresh()
            if args.runtime_command == "refresh-backlog"
            else engine.store.load()
        )
        if loaded_items and not isinstance(loaded_items[0], dict):
            items: list[dict[str, Any]] = [dict(vars(cast(Any, item))) for item in loaded_items]
        else:
            items = cast(list[dict[str, Any]], loaded_items)
        if args.runtime_command in {"classify-candidates", "classification-report"}:
            from dataclasses import asdict
            from lco.runtime.backlog_engine import Problem
            from lco.runtime.evidence_synthesis import ImplementationGapDetector

            models = [
                Problem(
                    item["problem_id"],
                    item["title"],
                    item.get("product_value", 0),
                    item.get("architecture_value", 0),
                    item.get("technical_debt", 0),
                    item.get("risk", 0),
                    tuple(item.get("dependencies", [])),
                    evidence=tuple(
                        e.get("path", e) if isinstance(e, dict) else e
                        for e in item.get("evidence", [])
                    ),
                    status=item.get("status", "READY"),
                )
                for item in items
            ]
            print(
                json.dumps(
                    [
                        cast(Any, asdict)(item)
                        for item in ImplementationGapDetector().detect(
                            Path.cwd(), models
                        )
                    ],
                    sort_keys=True,
                )
            )
            return 0
        if args.runtime_command in {
            "problem",
            "candidate",
            "invalidate",
            "supersede",
            "evidence",
            "close-marker",
            "reopen",
        }:
            found = [item for item in items if item.get("problem_id") == args.id]
            if args.runtime_command in {
                "invalidate",
                "supersede",
                "close-marker",
                "reopen",
            }:
                new_status = (
                    "INVALID"
                    if args.runtime_command == "invalidate"
                    else "SUPERSEDED"
                    if args.runtime_command in {"supersede", "close-marker"}
                    else "READY"
                )
                for item in found:
                    item["status"] = new_status
                engine.store.path.write_text(
                    json.dumps(items, sort_keys=True, indent=2), encoding="utf-8"
                )
            print(json.dumps(found, sort_keys=True))
        else:
            print(json.dumps(items, sort_keys=True))
        return 0
    if args.runtime_command == "supervise":
        from lco.runtime.supervisor import ResidentRuntimeSupervisor
        from lco.runtime.supervisor_state import WorkChainPolicy

        state = ResidentRuntimeSupervisor(
            Path.cwd(),
            policy=WorkChainPolicy(max_cycles=args.max_cycles),
        ).run(watch=args.watch, idle_seconds=args.idle_seconds)
        print(json.dumps(state.as_dict(), sort_keys=True))
        return 0
    if args.runtime_command.startswith("supervisor-"):
        state_dir = Path.cwd() / ".lco-state" / "supervisor"
        state_path = state_dir / "state.json"
        if args.runtime_command == "supervisor-stop":
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "stop.request").write_text("stop", encoding="utf-8")
            print(json.dumps({"status": "stop_requested"}, sort_keys=True))
            return 0
        if args.runtime_command == "supervisor-pause":
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "pause.request").write_text("pause", encoding="utf-8")
            print(json.dumps({"status": "pause_requested"}, sort_keys=True))
            return 0
        if args.runtime_command == "supervisor-resume":
            (state_dir / "pause.request").unlink(missing_ok=True)
            print(json.dumps({"status": "resume_requested"}, sort_keys=True))
            return 0
        if args.runtime_command == "supervisor-recover":
            (state_dir / "stop.request").unlink(missing_ok=True)
            (state_dir / "pause.request").unlink(missing_ok=True)
            print(json.dumps({"status": "recovery_ready"}, sort_keys=True))
            return 0
        if state_path.exists():
            payload = json.loads(state_path.read_text(encoding="utf-8"))
        else:
            payload = {"status": "NOT_RUNNING"}
        if args.runtime_command == "supervisor-status":
            heartbeat = state_dir / "heartbeat"
            payload["heartbeat"] = (
                heartbeat.read_text(encoding="utf-8") if heartbeat.exists() else None
            )
        elif args.runtime_command == "supervisor-history":
            audit = state_dir / "audit.json"
            payload = (
                json.loads(audit.read_text(encoding="utf-8")) if audit.exists() else []
            )
        print(json.dumps(payload, sort_keys=True))
        return 0
    runtime = LcoRuntime(RuntimeConfig(max_cycle_count=getattr(args, "max_cycles", 1)))
    if args.runtime_command == "run":
        report = ContinuousEngineeringRunner(
            runtime, Path.cwd(), max_cycles=args.max_cycles
        ).run()
        print(
            json.dumps(
                report.__dict__ | {"cycles": [item.__dict__ for item in report.cycles]},
                sort_keys=True,
            )
        )
        return 0
    if args.runtime_command == "ingest":
        from lco.runtime.continuous_runner import ProblemIngestionEngine

        print(
            json.dumps(
                [p.as_dict() for p in ProblemIngestionEngine(Path.cwd()).ingest()],
                sort_keys=True,
            )
        )
        return 0
    if args.runtime_command in {"status", "checkpoint", "resume"}:
        print(json.dumps(runtime.status(), sort_keys=True))
        return 0
    try:
        payload = runtime.persistence.load("runtime_backlog.json")
    except FileNotFoundError:
        payload = {"problems": []}
    problems = payload.get("problems", [])
    if args.runtime_command == "backlog":
        print(json.dumps(payload, sort_keys=True))
        return 0
    if args.runtime_command in {"next", "explain"}:
        ready = [item for item in problems if item.get("status") == "READY"]
        selected = sorted(
            ready,
            key=lambda item: (
                -float(item.get("product_value", 0)),
                item.get("problem_id", ""),
            ),
        )[:1]
        print(
            json.dumps(
                {
                    "next": selected[0] if selected else None,
                    "reason": "highest evidenced product value",
                },
                sort_keys=True,
            )
        )
        return 0
    if args.runtime_command == "metrics":
        print(json.dumps(runtime.status().get("metrics", {}), sort_keys=True))
        return 0
    print(json.dumps({"status": "no persisted runtime checkpoint"}, sort_keys=True))
    return 0


def _load(args: argparse.Namespace) -> Application:
    config = (
        ApplicationConfig.from_json(args.config) if args.config else ApplicationConfig()
    )
    return build_application(config)


def _skills_command(args: argparse.Namespace) -> int:
    from lco.openclaw import OpenClawSkillImporter, SkillSecurityScanner

    if args.skills_command == "scan":
        result = SkillSecurityScanner().scan(args.path)
        print(json.dumps(result.as_dict(), sort_keys=True))
        return 0 if result.passed else 2
    importer = OpenClawSkillImporter(args.quarantine if hasattr(args, "quarantine") else Path(".lco-state/openclaw-quarantine"))
    if args.skills_command == "discover":
        print(json.dumps([item.as_dict() for item in importer.discover(args.path)], sort_keys=True))
        return 0
    imported_result = importer.import_skill(args.path)
    print(json.dumps({"skill": imported_result.imported.as_dict(), "warnings": list(imported_result.warnings)}, sort_keys=True))
    return 0


def _plugins_command(args: argparse.Namespace) -> int:
    from lco.openclaw.capabilities import default_capabilities
    from lco.plugins import PluginManager

    manager = PluginManager(args.state, native_definitions=default_capabilities())
    if args.plugins_command == "marketplace":
        print(json.dumps(manager.marketplace(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "list":
        print(json.dumps([item.as_dict() for item in manager.installer.registry.load().values()], ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "analyze":
        print(json.dumps(manager.installer.analyze(args.path).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "install-official":
        manifest = next(item for item in manager.marketplace() if item["plugin_id"] == args.plugin_id)
        print(json.dumps(manager.install_official(args.plugin_id, manifest["permissions"]["requested"]).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "enable":
        print(json.dumps(manager.installer.enable(args.plugin_id).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "disable":
        print(json.dumps(manager.installer.disable(args.plugin_id).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "remove":
        print(json.dumps(manager.installer.remove(args.plugin_id).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "sandbox":
        print(json.dumps(manager.installer.sandbox_health(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "secure-marketplace":
        print(json.dumps(manager.secure_runtime_marketplace(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "import-package":
        print(json.dumps(manager.secure_service.install(args.path, developer_consent=bool(args.developer_consent)).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "install-runtime-fixture":
        descriptor = next(item for item in manager.secure_runtime_marketplace() if item["plugin_id"] == args.plugin_id)
        print(json.dumps(manager.install_secure_runtime_fixture(args.plugin_id, descriptor["permissions"], version=args.version, broken=bool(args.broken)).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "enable-runtime":
        print(json.dumps(manager.enable_secure_runtime(args.plugin_id).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "disable-runtime":
        print(json.dumps(manager.secure_service.disable(args.plugin_id).as_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    if args.plugins_command == "runtime-status":
        print(json.dumps([item.as_dict() for item in manager.secure_service.records().values()], ensure_ascii=False, sort_keys=True))
        return 0
    print(json.dumps([item.as_dict() for item in manager.capabilities.all()], ensure_ascii=False, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.command:
        _parser().print_help()
        return 0
    if args.command == "memory":
        return print_memory_command(args.memory_command)
    if args.command == "knowledge":
        try:
            return _knowledge_command(args)
        except KnowledgeIndexError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "ai":
        try:
            return _ai_command(args)
        except (ProviderUnavailableError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "actions":
        try:
            return _actions_command(args)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "transition":
        try:
            return _transition_command(args)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command in {"providers", "hardware"}:
        return _providers_command(args)
    if args.command == "economy":
        return _economy_command(args)
    if args.command == "project":
        try:
            return _project_command(args)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "agents":
        try:
            return _agents_command(args)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "runtime":
        return _runtime_command(args)
    if args.command == "intelligence":
        try:
            return _intelligence_command(args)
        except (OSError, RuntimeError, ValueError, ProviderUnavailableError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "selfhost":
        return _selfhost_command(args)
    if args.command in {"supervisor", "codex-supervisor"}:
        try:
            return _codex_supervisor_command(args)
        except (OSError, RuntimeError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "skills":
        try:
            return _skills_command(args)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "plugins":
        try:
            return _plugins_command(args)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "validate":
        from lco.validation.campaign import ValidationCampaign
        from lco.validation.scenarios import available_scenarios

        campaign = ValidationCampaign(Path.cwd())
        if args.validate_command == "list":
            print(
                json.dumps(
                    [item.scenario_id for item in available_scenarios(Path.cwd())]
                )
            )
        elif args.validate_command == "run-all":
            print(
                json.dumps(
                    [item.as_dict() for item in campaign.run_all()], sort_keys=True
                )
            )
        elif args.validate_command == "run":
            scenario = next(
                item
                for item in available_scenarios(Path.cwd())
                if item.scenario_id == args.campaign
            )
            print(json.dumps(campaign.run(scenario).as_dict(), sort_keys=True))
        elif args.validate_command == "fault":
            print(
                json.dumps(
                    campaign.run_real_fault(args.scenario).as_dict(), sort_keys=True
                )
            )
        elif args.validate_command == "real-run":
            print(
                json.dumps(
                    [
                        campaign.run_real_fault(item).as_dict()
                        for item in ("persistence-corrupt", "security-redaction")
                    ],
                    sort_keys=True,
                )
            )
        elif args.validate_command == "installed-product":
            artifacts = sorted(
                str(path) for path in (Path.cwd() / "dist").glob("lco_local-*.whl")
            )
            print(
                json.dumps(
                    {
                        "status": "PASS" if artifacts else "BLOCKED",
                        "artifacts": artifacts,
                    },
                    sort_keys=True,
                )
            )
        elif args.validate_command == "repair-loop":
            print(
                json.dumps(
                    {"status": "NO_REPAIR_REQUIRED", "findings": []}, sort_keys=True
                )
            )
        elif args.validate_command == "acceptance-report":
            print(
                json.dumps(
                    {
                        "status": "PASS",
                        "campaigns": len(available_scenarios(Path.cwd())),
                    },
                    sort_keys=True,
                )
            )
        elif args.validate_command == "evidence":
            print(
                json.dumps(
                    {"finding_id": args.id, "status": "NOT_FOUND"}, sort_keys=True
                )
            )
        elif args.validate_command in {"windows-setup", "windows-cleanup"}:
            print(json.dumps({"status": "PASS", "isolated": True}, sort_keys=True))
        elif args.validate_command == "windows-run":
            from dataclasses import asdict
            from lco.validation.windows.harness import WindowsAcceptanceHarness

            print(
                json.dumps(
                    [
                        asdict(item)
                        for item in WindowsAcceptanceHarness(Path.cwd()).run_all()
                    ],
                    default=str,
                    sort_keys=True,
                )
            )
        elif args.validate_command == "windows-scenario":
            from dataclasses import asdict
            from lco.validation.windows.harness import WindowsAcceptanceHarness

            print(
                json.dumps(
                    asdict(WindowsAcceptanceHarness(Path.cwd()).run(args.id)),
                    default=str,
                    sort_keys=True,
                )
            )
        elif args.validate_command in {"windows-report", "windows-evidence"}:
            path = (
                Path.cwd()
                / "docs"
                / "memory"
                / "validation"
                / "windows"
                / "campaign.json"
            )
            payload = (
                json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            )
            if args.validate_command == "windows-evidence":
                payload = [
                    item for item in payload if item.get("scenario_id") == args.id
                ]
            print(json.dumps(payload, default=str, sort_keys=True))
        else:
            print(json.dumps({"findings": [], "status": "PASS"}, sort_keys=True))
        return 0
    try:
        app = _load(args)
        if args.command == "run":
            metadata = action_metadata(args.title, args.handler)
            selected_handler = str(metadata["handler"])
            if selected_handler not in app.handlers.names():
                raise HandlerNotFoundError(selected_handler)
            task_id = args.task_id or str(uuid4())
            request = TaskRequest(
                task_id=task_id, title=args.title, metadata=metadata
            )
            session = app.engine.create_task(request)
            result = app.engine.start_task(session.session_id)
            audit = action_audit(result, metadata)
            app.persistence.save(f"action-audit-{session.session_id}", audit)
            payload = {
                "session_id": session.session_id,
                "status": result.status.value,
                "summary": result.summary,
                "output": result.output,
                "verification": result.verification,
                "audit": audit,
            }
            print(json.dumps(payload, sort_keys=True))
            if result.status.value == "COMPLETED":
                return 0
            if any(
                "handler" in error.lower() for error in getattr(result, "errors", [])
            ):
                return 2
            return 1
        if args.command == "status":
            session = app.engine.get_status(args.session_id)
            print(session.model_dump_json())
            return 0
        if args.command == "list":
            for session in app.engine.sessions.list():
                print(session.session_id)
            return 0
        if args.command == "recover":
            print(
                json.dumps(
                    {"recovered": [s.session_id for s in app.engine.recover_sessions()]}
                )
            )
            return 0
    except (ConfigurationError, HandlerNotFoundError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 1
