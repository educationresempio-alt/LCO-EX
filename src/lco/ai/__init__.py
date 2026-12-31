"""Optional local Ollama integration for Knowledge Base questions."""
from .assistant import AssistantAnswer, KnowledgeAssistant
from .actions import ActionAuditLog, ActionExecutor, create_safe_registry
from .conversation import (
    CompiledIntent,
    ConversationDraft,
    ConversationIntent,
    ConversationMessage,
    ConversationOrchestrator,
    ConversationState,
    ConversationStatus,
    ConversationTaskRequest,
    ResourceResolution,
    SUPPORTED_INTENTS,
    conversation_preview,
)
from .provider import (
    DEFAULT_OLLAMA_ENDPOINT,
    PREFERRED_LOCAL_MODELS,
    OllamaProvider,
    OllamaProviderConfig,
    ProviderHealth,
    ProviderHealthState,
    ProviderUnavailableError,
    OllamaGenerationTelemetry,
)
from .turns import PendingQuestion, TaskRelation, TaskRelationResolver, TurnContext
from .policy import ActionHistoryQuery, ActionPolicy, PersistentActionAuditStore, PolicyDecision, RiskLevel
from .plan import ActionPlan, ActionPlanStore, ActionStep, PlanApproval, PlanAudit, PlanExecutor, PlanState, PlanValidator
from .plan_generation import PlanGenerationRequest, PlanGenerationResult, StructuredPlanGenerator
from .context import ContextEvidence, ContextSelectionPolicy, ContextSufficiencyCheck, MissingEvidenceReport, PlanContextBuilder, PlanGenerationTrace, ProjectStateSnapshot, QueryExpansionPolicy
from .catalog import ActionAliasResolver, ActionCapabilityCatalog, ActionPromptBuilder, ActionSchemaDescriptor
from .repair import PlanErrorKind, PlanValidationReport, SafePlanRepair, StructuredPlanDecoder

__all__ = ["AssistantAnswer", "KnowledgeAssistant", "DEFAULT_OLLAMA_ENDPOINT", "PREFERRED_LOCAL_MODELS", "OllamaProvider", "OllamaProviderConfig", "ProviderHealth", "ProviderHealthState", "ProviderUnavailableError", "OllamaGenerationTelemetry", "ActionAuditLog", "ActionExecutor", "create_safe_registry", "ActionHistoryQuery", "ActionPolicy", "PersistentActionAuditStore", "PolicyDecision", "RiskLevel", "ActionPlan", "ActionPlanStore", "ActionStep", "PlanApproval", "PlanAudit", "PlanExecutor", "PlanState", "PlanValidator", "PlanGenerationRequest", "PlanGenerationResult", "StructuredPlanGenerator", "ContextEvidence", "ContextSelectionPolicy", "ContextSufficiencyCheck", "MissingEvidenceReport", "PlanContextBuilder", "PlanGenerationTrace", "ProjectStateSnapshot", "QueryExpansionPolicy", "ActionAliasResolver", "ActionCapabilityCatalog", "ActionPromptBuilder", "ActionSchemaDescriptor", "PlanErrorKind", "PlanValidationReport", "SafePlanRepair", "StructuredPlanDecoder", "CompiledIntent", "ConversationDraft", "ConversationIntent", "ConversationMessage", "ConversationOrchestrator", "ConversationState", "ConversationStatus", "ConversationTaskRequest", "ResourceResolution", "SUPPORTED_INTENTS", "conversation_preview", "PendingQuestion", "TaskRelation", "TaskRelationResolver", "TurnContext"]
